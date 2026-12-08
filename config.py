import json
from pathlib import Path

from socks5 import parse_url


def load(path="config.json"):
    result = {"port": 8080, "poll_seconds": 2, "command": "", "upstream_socks5": "", "warp_proxy_port": 40000}
    p = Path(path)
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict): raise ValueError("config must be a JSON object")
        result.update(data)
    if type(result["port"]) is not int or not 1 <= result["port"] <= 65535: raise ValueError("port must be 1\u201365535")
    if type(result["poll_seconds"]) not in (int, float) or not 1 <= result["poll_seconds"] <= 60: raise ValueError("poll_seconds must be 1\u201360")
    if not isinstance(result["command"], str): raise ValueError("command must be a string")
    if not isinstance(result["upstream_socks5"], str): raise ValueError("upstream_socks5 must be a string")
    if type(result["warp_proxy_port"]) is not int or not 1 <= result["warp_proxy_port"] <= 65535: raise ValueError("warp_proxy_port must be 1\u201365535")
    result["upstream_socks5"] = result["upstream_socks5"].strip()
    parse_url(result["upstream_socks5"])  # raises ValueError for invalid upstream settings
    return result
