# Espress0's WARP Proxy

```text                           
                         ░░░             
 ▒▒░░▀▀████  ▒▒░░  ████  ████  ▒▒░░▀▀    
 ▒▒▒▒  ░░██  ▒▒▒▒  ░░██  ░░██  ▒▒▒▒  ░░  
 ▒▒▒▒▄▄▓▒░░  ▒▒▒▒  ░░░░  ░░░░  ▒▒▒▒  ░░░░
 ▓▓▒▒        ▓▓▒▒  ▒▒░░  ▒▒░░  ▓▓▒▒  ▒▒░░
 ▓▓▓▓  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒
 ▓▓▓▓  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒
 ▓▓▓▓▄▄▓▓▒▒  ▓▓▓▓▄▄▓▓▒▒▄▄▓▓▒▒  ▓▓▓▓▄▄▓▓▒▒
                               ▓▓▓▓      
                               ▓▓█▓                                  
```

A small Python/Tkinter desktop launcher for an **existing** Cloudflare WARP installation. EWP launches the selected executable as a child process and offers three routing modes: **Proxy**, **Full WARP**, and **ProxyBridge**. The local HTTP proxy forwards HTTP and HTTPS CONNECT traffic without TLS interception. WARP and ProxyBridge are separate installations; EWP never installs WARP; it can offer to download and launch ProxyBridge's official installer after confirmation.

[Code signing policy](CODE_SIGNING.md) | [Privacy policy](PRIVACY.md) | [Uninstall](UNINSTALL.md)

## Important security and routing limits

**This is not a fail-closed network kill switch.** The proxy checks CLI status at startup and before/after outbound connection establishment, and polls it while running. On an observed disconnection or status error it stops listening and closes active connections. However, WARP can disconnect between checks; a DNS query, TCP connection or traffic on an existing tunnel can then escape through normal routing before detection. CLI polling, scheduling and command execution can add delay. Use an independently configured OS-level, fail-closed network policy if avoiding all fallback is mandatory. This program does not configure such a policy.

**Optional SOCKS5 upstream.** When `upstream_socks5` is set, every proxied connection is sent through that SOCKS5 server instead of using normal Windows routing. The app does not verify that the upstream is WARP, does not support SOCKS5 authentication, and returns an error rather than falling back to a direct connection if the upstream fails. In WARP Local proxy mode, WARP itself does not tunnel other applications; only apps configured to use this proxy (or WARP's SOCKS5 endpoint directly) go through WARP.

A `Connected` WARP status does **not** prove any given destination, DNS lookup, or IPv4/IPv6 flow is using WARP: split tunnels, proxy-only mode, local routes, DNS configuration, and policy may change the path. This application does not bind to an interface, verify the actual route, or guarantee routing. Confirm WARP is in an appropriate tunnel mode and verify the routes and real traffic yourself. On Windows PowerShell, `Find-NetRoute -RemoteIPAddress 1.1.1.1 | Format-List *` can help inspect the route for that example IPv4 destination; repeat with actual destination IPs and IPv6 addresses and compare with `Get-NetAdapter`. Routes can change and this alone does not prove end-to-end tunneling or DNS protection. Consult your WARP administrator and Cloudflare documentation for your configuration.

**Proxy mode** sets proxy environment variables for the child process. Applications can ignore them or use other network paths. **Full WARP mode** uses WARP's full-tunnel mode and therefore routes all device traffic, not only EWP-launched apps. **ProxyBridge mode** uses the separately installed ProxyBridge service and WinDivert to intercept TCP connections for the selected executable name and send them through EWP's local proxy. Matching is by executable name, not PID: other processes with the same executable name are also matched. UDP traffic is not sent through an HTTP proxy and may go direct; DNS resolution may also use the normal system resolver. ProxyBridge does not make this a fail-closed kill switch. Local users and programs can connect to the unauthenticated localhost proxy; it is not an access-control boundary.

## Requirements and installation

* Windows 10/11 x64; Python 3.12+ with Tkinter (included in the standard Windows Python installer).
* An installed, registered and working Cloudflare WARP client and service. Complete any enrollment, terms acceptance or sign-in using the official client. This tool does not handle credentials.
* ProxyBridge mode requires the official ProxyBridge Windows service and WinDivert driver. If they are missing, EWP offers to download and install the official ProxyBridge 4.4.0 Windows release. EWP verifies the installer SHA-256 before launching it with a Windows administrator approval (UAC) prompt. EWP itself does not run elevated. Close the ProxyBridge GUI before using Bridge mode because the service accepts one controlling client at a time.
* Standard library only: no third-party Python packages, no C++ compiler or Visual Studio required. Tkinter ships with the standard Windows Python installer.

Unzip the project. From PowerShell in the project directory:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 -m unittest discover -s tests -v
py -3.12 app.py
```

Use another Python version (`py -3.13`, for example) if necessary. Optionally copy `config.example.json` to `config.json` in the working directory and edit it. `port` defaults to 8080; `poll_seconds` defaults to 2 (allowed 1–60); `command` defaults to empty; `upstream_socks5` defaults to empty (disabled); `warp_proxy_port` defaults to 40000 (allowed 1–65535); `routing_mode` defaults to `proxy` and accepts `proxy`, `full` or `bridge`. Set `upstream_socks5` to `socks5://127.0.0.1:40000` to chain proxied connections through WARP Local proxy mode; only unauthenticated `socks5://` or `socks5h://` URLs with a host and optional port are accepted (the port defaults to 1080). Change `warp_proxy_port` only if WARP's local proxy port was customized with `warp-cli proxy port`. Port can also be changed under Port settings in the top-right menu before starting. The selected port and the last launched command are saved automatically; settings changed by hand in `config.json` are not rewritten. Selecting Proxy or ProxyBridge sets the WARP local SOCKS5 upstream in memory for the current run. When running from source, `config.json` stays in the working directory. The built executable looks for `config.json` in the working directory or next to the executable first, then falls back to `%APPDATA%\Espress0-WARP-Proxy\config.json` so shortcuts and autostart find it; `ESPRESS0_WARP_PROXY_CONFIG` overrides the path.

## Windows executable

Install PyInstaller and build from the project folder. The theme and icons must be bundled:

```powershell
py -3.12 -m pip install pyinstaller
py -3.12 -m PyInstaller --clean --noconfirm --onefile --windowed --name "Espress0-WARP-Proxy" --icon "assets\icon.ico" --version-file "assets\version_info.txt" --add-data "assets;assets" --add-data "vendor\azure;vendor\azure" app.py
```

The executable is created in `dist`. Remove `--windowed` if terminal logging is needed. Build with Python 3.12: its Tk 8.6 runtime matches the bundled Azure theme. Python builds that load Tk 9 fail at startup with a `version conflict for package "Tk"` error. Release builds also embed the version resource from `assets\version_info.txt`; keep it in sync with `APP_VERSION`.

## Usage

The supplied block banner at the top of this README is used for the application icon and printed when launched from a terminal. Terminal colours use a simplified green palette; `NO_COLOR` disables ANSI colour, and redirected output is plain text.


1. Start the official WARP client/service, complete setup, and run EWP. The diagnostics show the discovered executable, its help output, and commands it advertises.
2. Open **Routing mode** in the top-right menu and choose **Proxy**, **Full WARP**, or **ProxyBridge**. Proxy and ProxyBridge use WARP Local proxy mode; Full WARP routes all device traffic through a WARP tunnel. **Reconnect WARP** disconnects WARP, waits, reconnects, and restores the local proxy if it was running. If external IP checks are enabled, the action is labeled **Reconnect & check IP** and also checks egress. **Reconnect apps** determines whether EWP-launched applications follow **Close apps with proxy**, are always restarted, or remain running. Cloudflare does not guarantee a different IP after reconnecting.
3. In Proxy or ProxyBridge mode, choose a port under **Port settings**, then start the **Local proxy**. Only `127.0.0.1` is allowed. Open **Launch app** from the menu, enter an executable command or browse to its .exe, and click **Launch**. Example: `"C:\Program Files\Example\example.exe" --option`. EWP starts the selected executable as a child process and tracks it for cleanup and reconnect.
   The top-right menu can copy the proxy URL or PowerShell proxy environment commands. Pasting those commands changes only the current PowerShell process and its children, not system-wide settings. The launcher dialog supports browsing for an executable and keeps up to ten recently launched commands in memory. Active-connection counts are approximate and updated on each status poll. Keyboard: **F10** opens the menu (Up/Down/Enter to navigate), **Space** toggles the focused switch, **Ctrl+D** opens Diagnostics, and **Ctrl+Q** quits.

4. In **Proxy** mode, compatible programs inherit `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, and their lowercase variants pointing to the local proxy; `NO_PROXY` is removed from that child environment. **Full WARP** uses the normal inherited environment and relies on the system WARP tunnel. **ProxyBridge** clears inherited proxy variables and relies on the executable-based TCP interception rule. No system-wide environment changes are made. For normal OpenCode CLI commands, the launcher adds `--standalone` unless `--standalone` or `--server` is already specified. OpenCode `serve` and `service` commands are left unchanged. This starts a private OpenCode server in Proxy mode so it inherits the launcher's proxy environment; it does not change the shared OpenCode service.
5. On a detected WARP disconnect, EWP stops its local proxy and closes active proxy connections. Proxy and ProxyBridge require WARP Local proxy mode; Full WARP requires a full-tunnel WARP mode. Disconnecting WARP through EWP first stops the local proxy. Closing EWP does not disconnect WARP. Manually stopping the local proxy or quitting closes launched applications and child processes by default; **Close apps with proxy** can be disabled in Proxy mode. Bridge-routed apps are still forcibly closed when stopping the local proxy or quitting so their routing rule cannot be removed while they continue running. An automatic WARP status change leaves apps running: Proxy and Full WARP apps may then go direct, while Bridge TCP connections remain intercepted but cannot reach the stopped local proxy. **Reconnect apps** controls applications during a WARP reconnect: **Follow toggle** uses **Close apps with proxy**, **Always** restarts them, and **Never** leaves them running. In Full WARP mode the setting also applies to EWP-launched apps even though EWP's local proxy is off. Reconnect is best effort: a launcher stub that starts the real program and exits cannot be tracked, and EWP is not a firewall or kill switch.

### Application Manager

Click **My apps** in the main window to save launch commands with a friendly name. Profiles are stored in `app-profiles.json` next to the selected configuration file. Profiles store commands and arguments as plain text; do not put secrets in them. Saved apps launch only when explicitly selected and use the currently selected routing mode. Edit or delete profiles without changing running processes.

**Active apps** shows EWP-tracked child processes, their PID, launch mode and duration. Select a row to stop that process tree after confirming; unsaved work may be lost. Other tracked applications remain running. Apps which start another process and exit may no longer be tracked. A listed mode is not proof of actual traffic routing.

**Connection health** distinguishes configuration readiness from the existing IPv4/IPv6 egress test. It reports incomplete/failed checks and expires results after five minutes. Click **Connection details** for readiness and the optional external check. This does not verify each app's network path or provide leak protection.

On Windows, **Hide to system tray** in the menu keeps the process and local proxy running. Click the tray icon or select Show to restore the window; Quit uses normal confirmation and cleanup. The main window remains open if the tray icon cannot be created. EWP does not start automatically with Windows.

### Per-app routing and ProxyBridge

The **Routing mode** selector switches between Proxy, Full WARP and ProxyBridge. Proxy and ProxyBridge put WARP in Local proxy mode and chain EWP's local HTTP proxy to WARP's SOCKS5 listener at 127.0.0.1:<warp_proxy_port>. Full WARP restores the full-tunnel WARP mode that was active before EWP switched to Local proxy mode, when that mode is known; otherwise it selects the standard `warp` mode.

ProxyBridge mode works as follows:

1. If ProxyBridge is missing, EWP asks whether to download and install the official ProxyBridge 4.4.0 Windows release. Accepting downloads the installer from GitHub, verifies its SHA-256 digest, and opens it with a Windows administrator approval (UAC) prompt. EWP itself stays unelevated.
2. When installation finishes, exit ProxyBridge completely, including from the system tray, before continuing. Its service permits one control client at a time.
3. Select **ProxyBridge** in EWP's **Routing mode** menu. When you launch an executable, EWP connects to ProxyBridgeSvc, configures an HTTP proxy pointing to EWP's local listener, adds a TCP rule for that executable name, starts the ProxyBridge engine, and then starts the executable as a child process.
4. When the launched process exits, EWP removes its routing rule. Stopping the local proxy, changing modes, or quitting EWP closes Bridge-routed child processes before removing rules.

ProxyBridge rules match by executable name, not PID or full path. Another process with the same executable name can therefore match the same rule. Bridge mode accepts direct .exe commands only; do not launch shells or scripts through it. With EWP's HTTP proxy upstream, TCP can be proxied, but UDP is not carried by HTTP and can go direct; DNS resolution may also use the normal system resolver. This mode is not a system-wide kill switch. If Bitdefender or Windows security blocks the WinDivert driver, review the exact detection and ProxyBridge diagnostics before adding a narrowly scoped exception.

Proxy mode still uses environment variables and can be ignored by the target application. Full WARP routes all device traffic when WARP is in a full-tunnel mode. The EWP launch dialog starts each selected executable as a child process and tracks it for lifecycle management.

The app does not verify that its upstream is WARP and never falls back to a direct connection when the upstream fails. If WARP is still in Traffic and DNS or Traffic only mode, the local proxy's SOCKS5 upstream may not be listening; Diagnostics warns about that combination. If an administrator locks the WARP mode, switching modes fails and logs the CLI error.

The Diagnostics window supports severity filters, clear, copy, open the log file, and auto-scroll. The app also writes `%LOCALAPPDATA%\Espress0-WARP-Proxy\logs\app.log` (rotated, 1 MB × 2) plus `crash.log` for hard crashes, so a windowed build still leaves evidence. Diagnostic messages also print to the terminal with timestamps when launched with `py` or `python`. A `pythonw` launch has no terminal output. Logs may contain CLI output and error details; review them before sharing. **Check for updates** in the menu contacts GitHub only when clicked.

The themed Tk controls use [Azure ttk theme](https://github.com/rdbende/Azure-ttk-theme) by rdbende (MIT license, bundled in `vendor/azure`); its dark accent assets were recoloured green. The dashboard takes visual inspiration from [this dark VPN interface](https://www.bypeople.com/vpn-graphic-ui/) and [Microsoft’s Fluent colour guidance](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/color).

## Public IP diagnostics

Public IP checks are disabled by default. Open **Connection details** or **WARP IP details**, then choose **Enable external IP checks** and confirm the disclosure to opt in. While enabled, checks can run automatically when the connection changes or when you reconnect; **Check IPs** runs one on demand. **Disable external IP checks** stops future checks and clears the displayed results. The preference is saved as `external_ip_checks` in the active configuration. See the [privacy policy](PRIVACY.md#network-access). The diagnostic identifies exactly one active adapter whose name or description contains `WARP` or `Cloudflare` using Windows PowerShell network cmdlets; if it finds zero or several it reports which adapters Windows lists. The app also reads the WARP service mode from `warp-cli settings list` and shows it under **WARP mode**. Only modes that establish the tunnel (`warp`, `warp+doh`, `warp+dot`, `tunnel_only`; older builds use `WarpWithDnsOverHttps` and `TunnelOnly`) route normal traffic through WARP. In Local proxy, DNS only and Posture only modes there is no tunnel adapter to inspect, so the adapter check cannot succeed. In Local proxy mode with `upstream_socks5` configured and the local proxy running, the check instead goes through the local proxy (shown under **Check path**), so it measures the egress IP used by proxied traffic; if the proxy is stopped, start it to run that check. The adapter check resolves `api.ipify.org` for IPv4 and `api64.ipify.org` for IPv6 separately. For each candidate it checks that Windows' best route points to that adapter, selects the adapter using Windows `IP_UNICAST_IF` or `IPV6_UNICAST_IF`, performs a certificate-verified HTTPS request without using proxy environment variables, and rechecks the route and WARP status. If identification, binding, validation, or the check fails, it reports unavailable instead of falling back to an unbound HTTPS connection. The proxy-based check uses `api.ipify.org` and `api6.ipify.org`. IPv4 and IPv6 failures are independent. Windows DNS resolution happens normally and is **not** explicitly bound to the adapter; DNS requests may use another path. Checks send your egress IP to ipify. They don't modify routing, firewall rules, or system proxy settings.

The adapter IPv6 is the local address assigned to the WARP interface. It is **not** the public egress IPv6. The `/64` is calculated from the returned public IPv6, not the adapter address. The comparison uses the most recent successful checks in the preceding connection session and reports missing data as not comparable. Values are kept only in memory. Reconnecting does not guarantee a different IP.

A best-route lookup and interface-bound socket reduce accidental direct HTTPS checks; they **cannot prove** Cloudflare carried the traffic. The route or WARP state can change between checks; policies, split tunnels, DNS, client modes, or OS behavior can affect the result. The IP check is not a kill switch and does not verify the proxy's destination routes. Validate actual behavior on your Windows installation and network before relying on it.

The diagnostics rely on the built-in `Get-NetAdapter`, `Get-NetIPAddress`, and `Find-NetRoute` PowerShell cmdlets, and may be unavailable under restricted policies, different adapter names, missing IPv6, or unsupported socket options. Open **Diagnostics** from the top-right menu for the failure reason. No admin rights are deliberately requested.

## CLI compatibility and troubleshooting

This project was originally developed in a Linux workspace without a local Windows WARP installation. The GUI, WARP mode switching, ProxyBridge service protocol and WinDivert routing have **not** been tested end-to-end on a Windows machine with WARP and ProxyBridge installed. At startup the app locates `warp-cli.exe` on PATH or under the standard Cloudflare WARP Program Files directory, runs `--help`, and only uses `status`, `connect`, and `disconnect` if their names appear in the command list. The Proxy and ProxyBridge modes additionally use `mode` (current builds) or `set-mode` (older builds) only when the CLI advertises one of them. It accepts an explicit `Status: Connected` or `Status update: Connected` line as connected; different help formats, localized output, interactive prompts, or status formats will fail closed as unknown. Inspect the displayed help and status output and adapt `warp.py` for the actual installed version if necessary. Commands time out after 15 seconds; initial service setup should be done in the official client. The program does not automatically discover a CLI after startup; restart it after installing WARP.

* **CLI not found / command not advertised:** verify the installation and run `warp-cli.exe --help` manually; check service and enrollment using the official client.
* **Status unknown:** inspect Diagnostics and compare the CLI output with the conservative parser. Do not treat unknown as connected.
* **Port unavailable:** stop the other process using it or choose a different port. Only one proxy can be started per launcher instance; separate instances cannot bind the same port.
* **Application does not use proxy:** check its own settings and proxy-environment support. HTTPS_PROXY should still point to an `http://` proxy, as the application establishes the HTTPS tunnel via CONNECT.
* **Proxy errors / timeouts:** inspect Diagnostics, name resolution, destination reachability and WARP policy. Request-header timeout is 30 seconds and idle tunnel/response timeout is 120 seconds. No proxy authentication is supported.
* **SOCKS5 upstream fails:** a 502 means this app could not use the configured upstream and did not fall back to a direct connection. Confirm WARP is connected in Local proxy mode and its SOCKS5 listener is reachable. Check the port with `warp-cli settings list`, then test it with `curl --socks5-hostname 127.0.0.1:40000 https://api.ipify.org`.
* **Routing-mode switch fails:** the installed CLI may not advertise `mode` or `set-mode`, the WARP mode may be locked by administrator policy, or the reconnect timed out. Check Diagnostics for the CLI error and set the WARP mode manually if needed.

## Protocol scope

HTTP/1.0 and HTTP/1.1 absolute-form `http://` requests and CONNECT tunnels are supported. One HTTP request is served per client connection; the proxy requests origin closure. Fixed-length request bodies are streamed. Chunked / other Transfer-Encoding request bodies are rejected (501), as are malformed headers and conflicting content lengths. The optional upstream is unauthenticated SOCKS5 over TCP only; SOCKS5 authentication, UDP associate, HTTP/2 proxy protocol, WebSocket upgrade, SOCKS server mode, TLS interception, and upstream HTTP proxy chaining are not implemented. Responses are relayed as bytes. This is a small local utility, not a hardened multi-user proxy server.

## Project layout and testing

`warp.py`: CLI discovery, status, and mode switching; `proxybridge.py`: ProxyBridge service protocol and process rules; `ip_diagnostics.py`: interface-bound IP checks and adapter discovery; `connection_monitor.py`: disconnection response; `proxy.py`: asyncio networking; `socks5.py`: optional SOCKS5 upstream client and URL validation; `launcher.py`: child processes and proxy environment; `config.py`: configuration; `app.py`: Tkinter UI; `tests/`: standard-library unit and loopback integration tests. The tests simulate WARP status and use loopback HTTP/CONNECT and SOCKS5 servers; they do not test real WARP, Windows routes, GUI behavior or leak prevention.

## License

Copyright (c) 2026 3spress0.

EWP's original source code is licensed under the [GNU General Public License, version 3 only (GPL-3.0-only)](LICENSE). You may redistribute and modify it under those terms. The software is provided without warranty. The corresponding source and build instructions are available in this repository; for release binaries, use the matching Git tag.

The bundled Azure ttk theme retains its separate [MIT license and copyright notice](vendor/azure/LICENSE). Cloudflare WARP and ProxyBridge are separate projects distributed under their own respective terms.
