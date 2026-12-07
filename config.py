import json
from pathlib import Path


def load(path="config.json"):
    result = {"port": 8080, "poll_seconds": 2, "command": ""}
    p = Path(path)
    if p.exists(): result.update(json.loads(p.read_text(encoding="utf-8")))
    if type(result["port"]) is not int or not 1 <= result["port"] <= 65535: raise ValueError("port must be 1\u201365535")
    if type(result["poll_seconds"]) not in (int, float) or not 1 <= result["poll_seconds"] <= 60: raise ValueError("poll_seconds must be 1\u201360")
    if not isinstance(result["command"], str): raise ValueError("command must be a string")
    return result
