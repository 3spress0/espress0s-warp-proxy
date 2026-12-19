# Uninstall EWP

1. Save work in apps launched through EWP. From the main menu or system tray, select **Quit** and let cleanup finish. Quit may close launched apps; if EWP reports an app could not be stopped, close it directly and retry. **Hide to system tray** does not quit.
2. EWP is portable. Delete `Espress0-WARP-Proxy.exe` (or the extracted source directory if you ran from source) and any shortcuts you created. If you pasted EWP's proxy environment commands into a PowerShell session, close that session; undo any manual proxy settings added to other applications.
3. To remove local data, delete only EWP's `config.json` and `app-profiles.json` from the directory in use, or remove `%APPDATA%\Espress0-WARP-Proxy` if you used the default location. Portable settings can be in the working directory or beside the executable. If you set `ESPRESS0_WARP_PROXY_CONFIG`, check the specified file and its containing directory rather than deleting that whole directory. Delete `%LOCALAPPDATA%\Espress0-WARP-Proxy\logs` if you also want to remove diagnostic and crash logs.

## Optional dependency removal

EWP does not uninstall or disconnect Cloudflare WARP or restore a previously selected WARP mode on exit. Use the official WARP client to disconnect or restore your preferred mode after quitting EWP. Keep WARP if you use it independently. If you also want to remove WARP or ProxyBridge, uninstall each separately from **Windows Settings > Apps > Installed apps** using its own uninstaller. Removing ProxyBridge may affect other tools using its service or driver; follow the [ProxyBridge project instructions](https://github.com/InterceptSuite/ProxyBridge) for any separately installed components. On a managed device, ask the administrator before removing either dependency.
