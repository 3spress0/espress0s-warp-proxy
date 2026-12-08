import json
import re
import urllib.request

API_URL = "https://api.github.com/repos/3spress0/espress0s-warp-proxy/releases/latest"
USER_AGENT = "Espress0-WARP-Proxy-update-check"


def version_tuple(value):
    # "v2.6.0" -> (2, 6, 0); trailing non-numeric suffixes stop the comparison.
    parts = []
    for piece in str(value).strip().lstrip("vV").split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        parts.append(int(match.group()))
    return tuple(parts)


def is_newer(latest, current):
    new, old = version_tuple(latest), version_tuple(current)
    if not new or not old:
        return False
    length = max(len(new), len(old))
    return new + (0,) * (length - len(new)) > old + (0,) * (length - len(old))


def fetch_latest(timeout=10):
    request = urllib.request.Request(API_URL, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("Unexpected update response")
    return {"tag": str(data.get("tag_name") or ""), "url": str(data.get("html_url") or "")}
