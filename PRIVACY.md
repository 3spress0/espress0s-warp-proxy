# Privacy policy

Espress0's WARP Proxy (EWP) does not send telemetry, analytics, crash reports, or saved profiles to the maintainer. There is no EWP account or backend. This policy applies to EWP; third-party clients, installers, and launched applications have their own policies.

## Network access

- **Proxy traffic.** When started, EWP listens on `127.0.0.1` and forwards requested traffic to the destination or configured SOCKS5 upstream. Any local process able to reach the port can use the listener; it has no authentication. EWP sees HTTP requests and HTTPS CONNECT destinations but does not decrypt the TLS traffic inside CONNECT. Windows or the upstream may resolve DNS depending on the path. Full WARP changes device-wide routing; it is not per-app isolation. The separate [Cloudflare WARP client](https://developers.cloudflare.com/warp-client/privacy/) and [ProxyBridge](https://github.com/InterceptSuite/ProxyBridge) handle traffic in their respective modes. ProxyBridge matches TCP by executable name; UDP and DNS may go direct. EWP is not a kill switch and does not guarantee that any application or endpoint uses WARP.
- **Public IP diagnostics.** External IP checks are off by default. If you opt in through **Enable external IP checks**, both automatic and on-demand checks make HTTPS requests to [ipify](https://www.ipify.org/) (`api.ipify.org`, `api6.ipify.org` or `api64.ipify.org`, depending on the selected path). The service sees the request's public source IP and ordinary connection metadata. The test demonstrates only the probe's path, not a launched app's traffic. Windows DNS for the adapter check is not bound to the tunnel. See [Third-party IP diagnostics](README.md#public-ip-diagnostics) for the controls.
- **Updates.** **Check for updates** requests public release information from the [GitHub API](https://api.github.com/repos/3spress0/espress0s-warp-proxy/releases/latest) and can open the release page if you choose. It does not install EWP updates.
- **Optional ProxyBridge installation.** If you accept the in-app prompt, EWP downloads a particular [ProxyBridge release installer](https://github.com/InterceptSuite/ProxyBridge/releases) from GitHub and checks its SHA-256 digest. The installer runs only after Windows administrator approval; it can install a service and network driver. The download is temporary. See [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

## Local data

Settings and the last launch command are stored in `config.json`; saved profile names, commands, and arguments are stored in `app-profiles.json` next to it. The packaged app falls back to `%APPDATA%\Espress0-WARP-Proxy` when no portable config or explicit override is selected. These are plain files: do not put passwords or secrets in command-line arguments. Egress IP results and active process information are held in memory. Diagnostic and crash logs are written to `%LOCALAPPDATA%\Espress0-WARP-Proxy\logs` on Windows and may contain paths, CLI output, and network error details. They are not uploaded automatically. Review them before sharing.

See [uninstall and data removal](UNINSTALL.md).
