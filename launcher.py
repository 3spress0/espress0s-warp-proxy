import os
import re
import shlex
import subprocess


def _with_standalone(command):
    try:
        args = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return command
    if not args:
        return command
    executable = os.path.basename(args[0].strip("\"'").replace("\\", "/")).casefold()
    if executable not in ("opencode", "opencode.exe", "opencode.cmd", "opencode.bat",
                          "opencode-cli", "opencode-cli.exe", "opencode-cli.cmd", "opencode-cli.bat"):
        return command
    if any(arg.casefold() == "--standalone" or arg.casefold() == "--server"
           or arg.casefold().startswith("--server=") for arg in args[1:]):
        return command
    subcommand = args[1].casefold() if len(args) > 1 else None
    if subcommand in ("serve", "service"):
        return command
    if subcommand in ("run", "mini"):
        match = re.match(r'^(\s*(?:"[^"]+"|\'[^\']+\'|\S+)\s+' + re.escape(args[1]) + r'\b)', command, re.IGNORECASE)
        if match:
            return command[:match.end()] + " --standalone" + command[match.end():]
    match = re.match(r'^(\s*(?:"[^"]+"|\'[^\']+\'|\S+))', command)
    if not match:
        return command
    return command[:match.end()] + " --standalone" + command[match.end():]


def launch(command, port):
    if not command.strip(): raise ValueError("Enter a launch command")
    env = os.environ.copy()
    url = f'http://127.0.0.1:{port}'
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[name] = url
    # NO_PROXY can bypass the proxy in many programs; clear it for this child only.
    env.pop("NO_PROXY", None); env.pop("no_proxy", None)
    command = _with_standalone(command)
    return subprocess.Popen(command if os.name == "nt" else shlex.split(command), env=env, shell=False)
