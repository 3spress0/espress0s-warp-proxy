import os
import subprocess


def launch(command, port):
    if not command.strip(): raise ValueError("Enter a launch command")
    env = os.environ.copy()
    url = f'http://127.0.0.1:{port}'
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[name] = url
    # NO_PROXY can bypass the proxy in many programs; clear it for this child only.
    env.pop("NO_PROXY", None); env.pop("no_proxy", None)
    return subprocess.Popen(command if os.name == "nt" else __import__("shlex").split(command), env=env, shell=False)
