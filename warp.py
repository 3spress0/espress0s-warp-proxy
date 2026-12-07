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

    def status(self):
        output = self.invoke("status")
        return parse_status(output), output
