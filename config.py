import json
import os
import sys
from pathlib import Path

from socks5 import parse_url

DEFAULTS = {"port": 8080, "poll_seconds": 2, "command": "", "upstream_socks5": "", "warp_proxy_port": 40000, "routing_mode": "proxy", "auto_rotate_enabled": False, "auto_rotate_interval": 300, "auto_rotate_connection_mode": "wait", "auto_rotate_verify_ip": True}
APP_DIR = "Espress0-WARP-Proxy"


def user_config_dir():
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / APP_DIR
    return Path.home() / ".espress0-warp-proxy"


def resolve_config_path():
    # Explicit override for tests and portable setups.
    override = os.environ.get("ESPRESS0_WARP_PROXY_CONFIG")
    if override:
        return Path(override).expanduser()
    cwd = Path.cwd() / "config.json"
    if cwd.is_file():
        return cwd
    if getattr(sys, "frozen", False):
        # Portable mode: a config.json next to the executable wins, otherwise
        # use per-user settings so shortcuts and autostart always find it.
        beside = Path(sys.executable).resolve().parent / "config.json"
        if beside.is_file():
            return beside
        return user_config_dir() / "config.json"
    return cwd


def load(path=None):
    result = dict(DEFAULTS)
    p = Path(path) if path is not None else resolve_config_path()
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict): raise ValueError("config must be a JSON object")
        result.update(data)
    if type(result["port"]) is not int or not 1 <= result["port"] <= 65535: raise ValueError("port must be 1\u201365535")
    if type(result["poll_seconds"]) not in (int, float) or not 1 <= result["poll_seconds"] <= 60: raise ValueError("poll_seconds must be 1\u201360")
    if not isinstance(result["command"], str): raise ValueError("command must be a string")
    if not isinstance(result["upstream_socks5"], str): raise ValueError("upstream_socks5 must be a string")
    if type(result["warp_proxy_port"]) is not int or not 1 <= result["warp_proxy_port"] <= 65535: raise ValueError("warp_proxy_port must be 1\u201365535")
    if result["routing_mode"] not in ("proxy", "full", "bridge"): raise ValueError("routing_mode must be proxy, full or bridge")
    if type(result["auto_rotate_enabled"]) is not bool: raise ValueError("auto_rotate_enabled must be a boolean")
    if type(result["auto_rotate_interval"]) is not int or not 60 <= result["auto_rotate_interval"] <= 86400: raise ValueError("auto_rotate_interval must be 60–86400 seconds")
    if result["auto_rotate_connection_mode"] not in ("wait", "close", "immediate"): raise ValueError("auto_rotate_connection_mode must be wait, close or immediate")
    if type(result["auto_rotate_verify_ip"]) is not bool: raise ValueError("auto_rotate_verify_ip must be a boolean")
    result["upstream_socks5"] = result["upstream_socks5"].strip()
    parse_url(result["upstream_socks5"])  # raises ValueError for invalid upstream settings
    return result


def save(config, path=None):
    p = Path(path) if path is not None else resolve_config_path()
    data = {key: config[key] for key in DEFAULTS}
    p.parent.mkdir(parents=True, exist_ok=True)
    temp = p.with_name(p.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, p)  # atomic, so a crash cannot leave a half-written config
    return p
