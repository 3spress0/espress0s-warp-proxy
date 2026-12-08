import asyncio
import ipaddress
import struct
from urllib.parse import urlsplit


DEFAULT_PORT = 1080
REPLY_MESSAGES = {
    1: "general failure",
    2: "connection not allowed",
    3: "network unreachable",
    4: "host unreachable",
    5: "connection refused",
    6: "TTL expired",
    7: "command not supported",
    8: "address type not supported",
}


class Socks5Error(Exception):
    pass


def parse_url(value):
    # Blank disables the upstream. Only unauthenticated SOCKS5 URLs are accepted.
    if not isinstance(value, str):
        raise ValueError("upstream_socks5 must be a string")
    value = value.strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError as error:
        raise ValueError("upstream_socks5 is not a valid URL") from error
    if parsed.scheme.lower() not in ("socks5", "socks5h"):
        raise ValueError("upstream_socks5 must use socks5:// or socks5h://")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("upstream_socks5 does not support credentials")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("upstream_socks5 must contain only a host and port")
    host = parsed.hostname
    if not host or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in host):
        raise ValueError("upstream_socks5 must include a valid host")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("upstream_socks5 port must be 1-65535") from error
    if port is None:
        port = DEFAULT_PORT
    if not 1 <= port <= 65535:
        raise ValueError("upstream_socks5 port must be 1-65535")
    return host, port


def address(host):
    # Send domain names to the upstream so it can resolve them (socks5h behavior).
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            name = host.encode("idna")
        except UnicodeError as error:
            raise Socks5Error("Invalid destination host") from error
        if not name or len(name) > 255:
            raise Socks5Error("Destination host is too long for SOCKS5")
        return b"\x03" + bytes([len(name)]) + name
    if ip.version not in (4, 6):
        raise Socks5Error("Unsupported destination address")
    return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed


async def _close(writer):
    writer.close()
    try:
        await writer.wait_closed()
    except (OSError, asyncio.CancelledError):
        pass


async def connect(upstream, host, port):
    # upstream is the (host, port) tuple returned by parse_url.
    proxy_host, proxy_port = upstream
    try:
        reader, writer = await asyncio.open_connection(proxy_host, proxy_port)
    except (OSError, ValueError) as error:
        raise Socks5Error(f"Could not connect to SOCKS5 upstream {proxy_host}:{proxy_port}: {error}") from error
    try:
        writer.write(b"\x05\x01\x00")
        await writer.drain()
        greeting = await reader.readexactly(2)
        if greeting[0] != 5:
            raise Socks5Error("SOCKS5 upstream returned an invalid version")
        if greeting[1] != 0:
            raise Socks5Error("SOCKS5 upstream requires an unsupported authentication method")
        writer.write(b"\x05\x01\x00" + address(host) + struct.pack("!H", port))
        await writer.drain()
        reply = await reader.readexactly(4)
        if reply[0] != 5:
            raise Socks5Error("SOCKS5 upstream returned an invalid version")
        if reply[1] != 0:
            message = REPLY_MESSAGES.get(reply[1], "error " + str(reply[1]))
            raise Socks5Error("SOCKS5 upstream refused the connection: " + message)
        if reply[3] == 1:
            await reader.readexactly(4 + 2)
        elif reply[3] == 4:
            await reader.readexactly(16 + 2)
        elif reply[3] == 3:
            length = (await reader.readexactly(1))[0]
            await reader.readexactly(length + 2)
        else:
            raise Socks5Error("SOCKS5 upstream returned an invalid address type")
        return reader, writer
    except (Socks5Error, asyncio.CancelledError):
        await _close(writer)
        raise
    except Exception as error:
        await _close(writer)
        raise Socks5Error("SOCKS5 handshake failed: " + str(error)) from error
