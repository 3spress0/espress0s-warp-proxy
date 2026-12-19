"""Display only what the existing egress diagnostic actually established."""
from dataclasses import dataclass

MAX_PROBE_AGE = 300


@dataclass(frozen=True)
class Probe:
    key: tuple
    checked_at: float
    ipv4: bool
    ipv6: bool


def describe_health(status, configured, key, probe, checking, now):
    if status != "connected":
        return ("WARP " + status, "warning")
    if not configured:
        return ("Routing not ready", "warning")
    if checking:
        return ("Checking egress...", "muted")
    if probe is None or probe.key != key:
        return ("Configured; egress not checked", "muted")
    if now - probe.checked_at > MAX_PROBE_AGE:
        return ("Egress check expired; recheck", "warning")
    if not (probe.ipv4 or probe.ipv6):
        return ("Egress check failed", "warning")
    if probe.ipv4 and probe.ipv6:
        return ("Egress responded: IPv4 + IPv6", "ok")
    family = "IPv4" if probe.ipv4 else "IPv6"
    return ("Egress responded: " + family + " only", "warning")
