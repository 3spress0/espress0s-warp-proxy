# Espress0's WARP Proxy

A small Python/Tkinter desktop launcher for an **existing** Cloudflare WARP installation. WARP creates the tunnel; the local proxy accepts application connections and opens outbound connections using normal Windows networking. HTTP requests are forwarded, and HTTPS is carried through CONNECT without TLS interception.

The program does not install WARP, set a system-wide proxy, change firewall rules, store credentials, or install an operating-system kill switch.

## Windows test results

A manual integration test was completed on one Windows 11 PC on December 7, 2026. This is a result for that machine and its WARP configuration, not a guarantee for other Windows installations or network policies.

The test confirmed that:

* The launcher found `C:\Program Files\Cloudflare\Cloudflare WARP\warp-cli.exe` and read its help output.
* The installed CLI advertised `status`, `connect`, and `disconnect`.
* The status parser recognized the installed client's `Status update: Connected` output.
* The launcher connected WARP successfully. The client reported `Connected` and `Network: healthy`.
* The local proxy started at `http://127.0.0.1:8080`.
* A request made through the proxy to Cloudflare's trace endpoint returned `warp=on`, `colo=AMS`, and `loc=NL`.
* OpenCode was launched from the Tkinter **Application command** field using `opencode`. During a successful model request, Windows showed established connections from `opencode-cli` to `127.0.0.1:8080`.

Together, these checks verified the tested OpenCode launch and proxy path on that PC. They do not prove that every application connection, destination, DNS query, or future network state will use WARP. The routing and fail-closed limitations below still apply.

## Important security and routing limits

**This is not a fail-closed network kill switch.** The proxy checks CLI status at startup and before and after outbound connection establishment, and polls it while running. On an observed disconnection or status error it stops listening and closes active connections. However, WARP can disconnect between checks. A DNS query, TCP connection, or traffic on an existing tunnel can then escape through normal routing before detection. CLI polling, scheduling, and command execution can add delay. Use an independently configured OS-level, fail-closed network policy if avoiding all fallback is mandatory. This program does not configure such a policy.

A `Connected` WARP status does **not** prove that any given destination, DNS lookup, or IPv4/IPv6 flow is using WARP. Split tunnels, proxy-only mode, local routes, DNS configuration, and policy may change the path. This application does not bind to a network interface, verify the actual route, or guarantee routing. Confirm WARP is in an appropriate tunnel mode and verify actual traffic yourself. On Windows PowerShell, `Find-NetRoute -RemoteIPAddress 1.1.1.1 | Format-List *` can help inspect the route for that example IPv4 destination. Repeat with actual destination IPs and IPv6 addresses and compare with `Get-NetAdapter`. Routes can change, and this alone does not prove end-to-end tunneling or DNS protection. Consult your WARP administrator and Cloudflare documentation for your configuration.

The Cloudflare trace test in the Windows test results is stronger evidence for that specific HTTPS request: `warp=on` indicates that Cloudflare observed the request arriving through WARP. It is still only a test of that request at that time, not a general routing guarantee.

Applications can ignore proxy environment variables, use their own proxy settings, use UDP, or otherwise connect directly. In particular, the launcher cannot force child processes through the proxy. Local users and programs can connect to the unauthenticated localhost proxy; it is not an access-control boundary. Do not use it on a shared machine if that is unacceptable.

## Requirements and installation

* Windows 10/11 x64; Python 3.12+ with Tkinter (included in the standard Windows Python installer).
* An installed, registered, and working Cloudflare WARP client and service. Complete any enrollment, terms acceptance, or sign-in using the official client. This tool does not handle credentials.
* No third-party packages, C++ compiler, or Visual Studio required. `requirements.txt` is intentionally empty.

Unzip the project. From PowerShell in the project directory:

```powershell
py -3.12 -m unittest discover -s tests -v
py -3.12 app.py
```

Use another installed Python version (`py -3.13`, for example) if necessary. Optionally copy `config.example.json` to `config.json` in the working directory and edit it. `port` defaults to 8080; `poll_seconds` defaults to 2 (allowed range: 1 to 60); `command` defaults to empty. The port can also be changed in the UI before starting. Settings edited in the UI are not saved automatically.

## Usage

1. Start the official WARP client/service, complete setup, and run this launcher. Diagnostics show the discovered executable, its help output, and the commands it advertises.
2. Click **Connect WARP**, then wait for the status to show `connected`. Errors and status changes appear in Diagnostics. WARP connect may be asynchronous.
3. Choose a port and click **Start proxy**. Only `127.0.0.1` is allowed. Configure an application to use `http://127.0.0.1:8080` (substitute your port) as its HTTP and HTTPS proxy, or enter an executable command and click **Launch**. For OpenCode, the tested command was `opencode`. Another example is `"C:\Program Files\Example\example.exe" --option`.
4. For compatible programs, the launched process inherits `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`, and `https_proxy` pointing to the local proxy. `NO_PROXY` and `no_proxy` are removed only from that child environment. No system-wide environment changes are made. Test whether the application actually honors the variables.
5. On a detected disconnect, the proxy is stopped and active connections are closed. Reconnect manually, wait for Connected, and start the proxy again. Stop the proxy or close the window to clean up. Disconnecting WARP via the UI first stops the proxy. Closing this launcher does not disconnect WARP or terminate launched applications.

## Verifying traffic through the proxy

With WARP connected and the proxy running, open a separate PowerShell window and run:

```powershell
curl.exe --proxy http://127.0.0.1:8080 https://www.cloudflare.com/cdn-cgi/trace
```

Look for `warp=on` in the response. This confirms that this particular request reached Cloudflare through WARP. `colo` identifies the Cloudflare location that handled the request; it is not a routing guarantee for other traffic.

To check whether an application is connected to the local proxy while it is making a request, run:

```powershell
Get-NetTCPConnection -RemoteAddress 127.0.0.1 -RemotePort 8080 -State Established -ErrorAction SilentlyContinue |
ForEach-Object {
    $process = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue
    [PSCustomObject]@{
        Process = $process.ProcessName
        PID = $_.OwningProcess
        LocalPort = $_.LocalPort
        Proxy = "$($_.RemoteAddress):$($_.RemotePort)"
        State = $_.State
    }
} | Format-Table -AutoSize
```

Run this while the application is actively making a request. Idle connections may close, and some applications may use additional processes. An established connection proves that the listed process has a TCP connection to the local proxy; it does not, by itself, prove that all of the application's traffic uses the proxy.

## CLI compatibility and troubleshooting

The launcher was manually tested against a real Windows Cloudflare WARP installation on one PC. The installed CLI was found at `C:\Program Files\Cloudflare\Cloudflare WARP\warp-cli.exe`. Its help output advertised `status`, `connect`, and `disconnect`, and its status response included `Status update: Connected` followed by `Network: healthy` after connecting. The status parser accepts both `Status: Connected` and `Status update: Connected`.

At startup the app locates `warp-cli.exe` on PATH or under the standard Cloudflare WARP Program Files directory, runs `--help`, and only uses `status`, `connect`, and `disconnect` if their names appear in the command list. Different help formats, localized output, interactive prompts, or status formats will fail closed as unknown. Inspect the displayed help and status output if your installed version behaves differently. Commands time out after 15 seconds; initial service setup should be done in the official client. The program does not automatically discover a CLI after startup; restart it after installing or updating WARP.

* **CLI not found / command not advertised:** verify the installation and run `warp-cli.exe --help` manually; check the service and enrollment using the official client.
* **Status unknown:** inspect Diagnostics and compare the CLI output with the conservative parser. Do not treat unknown as connected.
* **Proxy will not start:** make sure WARP reports `connected`, and check whether another process is already using the selected port.
* **Port unavailable:** stop the other process using it or choose a different port. Only one proxy can be started per launcher instance; separate instances cannot bind the same port.
* **Application does not use proxy:** check its own settings and proxy-environment support. `HTTPS_PROXY` should still point to an `http://` proxy, because the application establishes the HTTPS tunnel via CONNECT.
* **Proxy errors / timeouts:** inspect Diagnostics, name resolution, destination reachability, and WARP policy. Request-header timeout is 30 seconds and idle tunnel/response timeout is 120 seconds. No proxy authentication is supported.
* **Traffic does not show `warp=on`:** inspect the WARP mode, split-tunnel configuration, system routes, and DNS behavior. Do not assume the Connected status is sufficient.

## Protocol scope

HTTP/1.0 and HTTP/1.1 absolute-form `http://` requests and CONNECT tunnels are supported. One HTTP request is served per client connection; the proxy requests origin closure. Fixed-length request bodies are streamed. Chunked or other `Transfer-Encoding` request bodies are rejected (501), as are malformed headers and conflicting content lengths. No HTTP/2 proxy protocol, WebSocket upgrade, SOCKS, UDP, TLS interception, or upstream proxy chaining is implemented. Responses are relayed as bytes. This is a small local utility, not a hardened multi-user proxy server.

## Project layout and testing

`warp.py`: CLI discovery and status; `proxy.py`: asyncio networking; `launcher.py`: child environment; `config.py`: configuration; `app.py`: Tkinter UI; `tests/`: standard-library unit and loopback integration tests.

The automated tests simulate WARP status and use loopback HTTP/CONNECT servers. They do not test real WARP, Windows routes, GUI behavior, or leak prevention. The Windows test results above came from a separate manual test on one PC and are not an automated cross-machine compatibility test.

The dashboard takes visual inspiration from [this dark VPN interface](https://www.bypeople.com/vpn-graphic-ui/) and [Microsoft's Fluent colour guidance](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/color).
