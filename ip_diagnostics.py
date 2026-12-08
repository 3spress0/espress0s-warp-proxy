#imports
import base64
import http.client
import ipaddress
import html
import json
import os
import re
import socket
import ssl
import struct
import subprocess
import sys


#Windows uses different byte order for these two Winsock options.
IP_UNICAST_IF = 31
IPV6_UNICAST_IF = 31


def clean_error(text):
    #PowerShell reports errors as CLIXML when run non-interactively; pull out the readable message
    text = text or ""
    if "#< CLIXML" in text:
        messages = re.findall(r'<S S="Error">(.*?)</S>', text, re.S)
        if messages:
            first = html.unescape(messages[0]).replace("_x000D__x000A_", "\n").replace("_x000D_", "").replace("_x000A_", "\n")
            return first.strip()
        return "PowerShell returned an unreadable error"
    return text.strip()[:600]


def powershell(script):
    if sys.platform != "win32":
        raise RuntimeError("WARP adapter diagnostics require Windows")
    systemroot = os.environ.get("SystemRoot")
    if not systemroot:
        raise RuntimeError("SystemRoot is not set; cannot locate Windows PowerShell")
    exe = os.path.join(systemroot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    script = "$ProgressPreference = 'SilentlyContinue'\n" + script #no progress records in stderr
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                capture_output=True, text=True, errors="replace", timeout=15,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError("PowerShell network query failed: " + str(error)) from error
    if result.returncode:
        raise RuntimeError(clean_error(result.stderr) or "PowerShell network query failed")
    return result.stdout.strip()


def warp_adapter():
    # Never guess when more than one adapter matches.
    script = r'''
$ErrorActionPreference = 'Stop'
$all = @(Get-NetAdapter -IncludeHidden)
$items = @($all | Where-Object { $_.Status -eq 'Up' -and ($_.Name -like '*WARP*' -or $_.InterfaceDescription -like '*WARP*' -or $_.InterfaceDescription -like '*Cloudflare*') })
if ($items.Count -ne 1) {
    $seen = (@($all | Where-Object { $_.Name -like '*WARP*' -or $_.InterfaceDescription -like '*WARP*' -or $_.InterfaceDescription -like '*Cloudflare*' } | ForEach-Object { "$($_.Name) [$($_.InterfaceDescription)] $($_.Status)" }) -join '; ')
    if (-not $seen) { $seen = 'no adapter with WARP or Cloudflare in its name' }
    throw "Expected exactly one active Cloudflare WARP adapter, found $($items.Count). Windows reports: $seen"
}
$a = $items[0]
$ips = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue |
    Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notlike 'fe80:*' } |
    Select-Object -ExpandProperty IPAddress)
@{index = [int]$a.ifIndex; name = $a.Name; ipv6 = $ips } | ConvertTo-Json -Compress
'''
    try:
        data = json.loads(powershell(script))
        if not isinstance(data, dict) or not isinstance(data.get("index"), int) or data["index"] <= 0:
            raise ValueError("Invalid adapter response")
        addresses = []
        for value in data.get("ipv6", []):
            try:
                ip = ipaddress.IPv6Address(value)
                if not ip.is_link_local and not ip.is_loopback and not ip.is_unspecified:
                    addresses.append(str(ip))
            except ValueError:
                continue
        data["ipv6"] = addresses
        return data
    except (ValueError, TypeError) as error:
        raise RuntimeError("Could not parse WARP adapter details: " + str(error)) from error


def route_is_warp(address, interface_index):
    address = str(ipaddress.ip_address(address)) #not shell input
    script = """
$ErrorActionPreference = 'Stop'
$route = @(Find-NetRoute -RemoteIPAddress '%s' | Where-Object { $_.DestinationPrefix })
if ($route.Count -ne 1) { throw 'Cannot identify a single best route' }
[Console]::Write([string]$route[0].InterfaceIndex)
""" % address
    try:
        return int(powershell(script)) == interface_index
    except ValueError as error:
        raise RuntimeError("Cannot parse Windows route result") from error


def ipv6_prefix(address):
    return str(ipaddress.IPv6Network(str(ipaddress.IPv6Address(address)) + "/64", strict=False))


def compare_addresses(before, after):
    if not before or not after:
        return "Not comparable (missing a successful check)"
    if before == after:
        return "Unchanged"
    return "Changed: " + before + " → " + after


def fetch_ip_via_proxy(host, port, family):
    # Egress check for proxy-only WARP: CONNECT through the local proxy, then TLS to ipify.
    if family == socket.AF_INET:
        target = "api.ipify.org"
    elif family == socket.AF_INET6:
        target = "api6.ipify.org"
    else:
        raise ValueError("Unsupported address family")
    if not host or not 0 < port < 65536:
        raise ValueError("Invalid local proxy address")
    connection = http.client.HTTPSConnection(host, port, timeout=15, context=ssl.create_default_context())
    try:
        connection.set_tunnel(target, 443)
        connection.request("GET", "/", headers={"Accept": "text/plain", "Connection": "close"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("IP service returned HTTP " + str(response.status))
        text = response.read(128).decode("ascii", "replace").strip()
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise RuntimeError("Proxy IP check failed: " + str(error)) from error
    finally:
        connection.close()
    ip = ipaddress.ip_address(text)
    expected = 4 if family == socket.AF_INET else 6
    if ip.version != expected or not ip.is_global:
        raise ValueError("Service did not return a global IPv" + str(expected) + " address")
    return str(ip)


def fetch_ip(family, interface_index):
    if sys.platform != "win32":
        raise RuntimeError("Interface-bound IP checks require Windows")
    if not 0 < interface_index < 2**24:
        raise ValueError("Invalid WARP interface index")
    host = "api.ipify.org" if family == socket.AF_INET else "api64.ipify.org"
    if family not in (socket.AF_INET, socket.AF_INET6):
        raise ValueError("Unsupported address family")
    # DNS is resolved by Windows. HTTPS never uses environment/system proxy settings.
    addresses = socket.getaddrinfo(host, 443, family, socket.SOCK_STREAM)
    errors = []
    for _, _, _, _, target in addresses:
        try:
            if not route_is_warp(target[0], interface_index):
                errors.append("Windows route for " + target[0] + " is not the WARP adapter")
                continue
            with socket.socket(family, socket.SOCK_STREAM) as raw:
                raw.settimeout(10)
                if family == socket.AF_INET:
                    raw.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack("!I", interface_index))
                else:
                    raw.setsockopt(socket.IPPROTO_IPV6, IPV6_UNICAST_IF, struct.pack("=I", interface_index))
                raw.connect(target)
                with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as secure:
                    secure.sendall(("GET / HTTP/1.1\r\nHost: " + host + "\r\nConnection: close\r\nAccept: text/plain\r\n\r\n").encode("ascii"))
                    response = http.client.HTTPResponse(secure)
                    response.begin()
                    if response.status != 200:
                        raise RuntimeError("IP service returned HTTP " + str(response.status))
                    text = response.read(128).decode("ascii").strip()
            ip = ipaddress.ip_address(text)
            expected = 4 if family == socket.AF_INET else 6
            if ip.version != expected or not ip.is_global:
                raise ValueError("Service did not return a global IPv" + str(expected) + " address")
            if not route_is_warp(target[0], interface_index):
                raise RuntimeError("Windows route changed during the IP check")
            return str(ip)
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
            errors.append(str(error))
    raise RuntimeError("; ".join(errors) or "No addresses found for " + host)
