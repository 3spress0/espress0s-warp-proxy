import os
import re
import shutil
import subprocess
from pathlib import Path


def parse_status(text):
    # Only accept an explicit status field, not unrelated occurrences of 'connected'.
    match = re.search(r"^[ \t]*status(?:[ \t]+update)?[ \t]*:[ \t]*([^\r\n]+)", text, re.I | re.M)
    if not match:
        return "unknown"
    value = match.group(1).strip().lower()
    if value == "connected":
        return "connected"
    if value in ("disconnected", "connecting", "disconnecting", "error"):
        return value
    return "unknown"


# Service modes as printed by `warp-cli settings`, per Cloudflare's WARP mode docs.
# Current CLI names are lowercase; older builds used the CamelCase names.
MODE_LABELS = {
    "warp": "Traffic and DNS",
    "warp+doh": "Traffic and DoH",
    "warp+dot": "Traffic and DoT",
    "tunnel_only": "Traffic only",
    "warpwithdnsoverhttps": "Traffic and DNS",
    "tunnelonly": "Traffic only",
    "doh": "DNS only (DoH)",
    "dot": "DNS only (DoT)",
    "dnsoverhttps": "DNS only",
    "proxy": "Local proxy",
    "warpproxy": "Local proxy",
    "postureonly": "Posture only",
}
ROUTING_MODES = {"warp", "warp+doh", "warp+dot", "tunnel_only", "warpwithdnsoverhttps", "tunnelonly"}
NON_ROUTING_MODES = {"doh", "dot", "dnsoverhttps", "proxy", "warpproxy", "postureonly"}
LOCAL_PROXY_MODES = {"proxy", "warpproxy"}
# `settings list` may print CamelCase names, but `mode`/`set-mode` take the
# lowercase CLI values (for example `warp+doh`, not `WarpWithDnsOverHttps`).
CLI_MODE_ALIASES = {
    "warpproxy": "proxy",
    "warpwithdnsoverhttps": "warp+doh",
    "warpwithdnsovertls": "warp+dot",
    "tunnelonly": "tunnel_only",
    "dnsoverhttps": "doh",
    "dnsovertls": "dot",
}


def parse_mode(text):
    # e.g. "(network policy) Mode: WarpWithDnsOverHttps"; None when the field is absent.
    match = re.search(r"^[ \t]*(?:\([^)\r\n]*\)[ \t]*)?Mode[ \t]*:[ \t]*([A-Za-z0-9_+-]+)", text, re.I | re.M)
    return match.group(1) if match else None


def mode_is_local_proxy(mode):
    return bool(mode) and mode.lower() in LOCAL_PROXY_MODES


def describe_mode(mode):
    return MODE_LABELS.get(mode.lower(), mode)


def mode_routes_traffic(mode):
    # True / False for known modes, None when the mode is unrecognised.
    key = mode.lower()
    if key in ROUTING_MODES:
        return True
    if key in NON_ROUTING_MODES:
        return False
    return None


def cli_mode(mode):
    key = mode.lower()
    return CLI_MODE_ALIASES.get(key, key)


def find_cli():
    candidates = [shutil.which("warp-cli.exe")]
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(var):
            candidates.append(str(Path(os.environ[var]) / "Cloudflare" / "Cloudflare WARP" / "warp-cli.exe"))
    return next((p for p in candidates if p and Path(p).is_file()), None)


class Warp:
    def __init__(self, path=None):
        self.path = path or find_cli()
        self.commands = set()
        self.discovery = ""

    def run(self, *args):
        if not self.path:
            raise RuntimeError("warp-cli.exe not found. Install Cloudflare WARP or check your PATH.")
        try:
            p = subprocess.run([self.path, *args], capture_output=True, text=True, errors="replace", timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError(f'WARP CLI failed: {e}') from e
        text = (p.stdout + "\n" + p.stderr).strip()
        if p.returncode:
            raise RuntimeError(f'WARP CLI exited {p.returncode}: {text}')
        return text

    def discover(self):
        self.discovery = self.run("--help")
        # Match command names at the start of a help-list line, not prose.
        self.commands = {m.group(1).lower() for m in re.finditer(r'^\s{0,12}([a-z][a-z0-9-]*)\s{2,}\S', self.discovery, re.M | re.I)}
        return self.commands

    def invoke(self, command):
        if command not in ("status", "connect", "disconnect") or command not in self.commands:
            raise RuntimeError(f"CLI help did not advertise '{command}'; check Diagnostics and your WARP version.")
        return self.run(command)

    def set_mode(self, mode):
        # Current builds use `warp-cli mode <mode>`; older builds use `set-mode`.
        if not isinstance(mode, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+-]*", mode):
            raise ValueError("Invalid WARP mode")
        value = cli_mode(mode)
        if "mode" in self.commands:
            return self.run("mode", value)
        if "set-mode" in self.commands:
            return self.run("set-mode", value)
        raise RuntimeError("CLI help did not advertise 'mode' or 'set-mode'; cannot change the WARP mode.")

    def status(self):
        output = self.invoke("status")
        return parse_status(output), output

    def service_mode(self):
        if "settings" not in self.commands:
            raise RuntimeError("CLI help did not advertise 'settings'; cannot read the WARP mode.")
        try:
            output = self.run("settings", "list")
        except RuntimeError:
            output = self.run("settings")  # older builds print settings without the list subcommand
        return parse_mode(output)
