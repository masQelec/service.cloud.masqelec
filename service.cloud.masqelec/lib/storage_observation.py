"""Small observations remain separate from storage authorization."""
from pathlib import Path
import time

from lib import quiesce, rclone_two_mount_health, storage_retry

LEGACY = {f"/storage/.mnt/{kind}/{account}" for kind in ("tvshows", "videos") for account in (1, 2)}
MAX_AGE = 3600


def physical_link(net=Path("/sys/class/net")):
    states = []
    for interface in net.glob("*"):
        if (interface / "device").exists():
            try:
                states.append((interface / "carrier").read_text().strip())
            except OSError:
                continue
    return "UP" if "1" in states else ("DOWN" if states and all(s == "0" for s in states) else "UNKNOWN")


def presence(text):
    if not text or len(text) > 1024 * 1024:
        return "UNKNOWN"
    try:
        topology = rclone_two_mount_health.check_two_fuse_four_bind(text)
    except ValueError:
        return "UNKNOWN"
    if topology:
        return "PRESENT"
    mounts = set()
    for line in text.splitlines():
        fields, _, kind = line.partition(" - ")
        row = fields.split()
        if kind.startswith("fuse.rclone ") and len(row) >= 5 and row[4].startswith("/storage/.mnt/"):
            mounts.add(row[4])
    if LEGACY <= mounts:
        return "PRESENT"
    return "PARTIAL" if mounts else "ABSENT"


def report(root, name, fields, now=time.monotonic, max_age=1200):
    before = quiesce.read_state(root, name)
    stamp = now()
    if before is None or before.get("fields") != fields or stamp - before["time"] >= max_age:
        quiesce.write_state(root, name, {"fields": fields, "time": stamp})


def transport(result):
    code = result.code
    if code == "FETCHED" or code in ("HTTP_429", "HTTP_503", "HTTPS_REJECTED", "INVALID_REMOTE_DATA"):
        return {"internet": "REACHABLE_TO_CONFIG_ORIGIN", "dns": "RESOLVED",
                "config_https": "OK" if code == "FETCHED" else code}
    if code == "DNS_UNAVAILABLE":
        return {"internet": "UNKNOWN", "dns": "UNAVAILABLE", "config_https": "UNAVAILABLE"}
    return {"internet": "UNKNOWN", "dns": "UNKNOWN",
            "config_https": "UNAVAILABLE" if code in ("HTTPS_UNAVAILABLE", "HTTPS_DEADLINE") else "UNKNOWN"}


def oauth(result):
    if result == "OAUTH_AUTH_FAILURE":
        return {"onedrive_https": "OBSERVED", "oauth": "AUTH_FAILURE"}
    if result == "OAUTH_HEALTHY":
        return {"onedrive_https": "OBSERVED", "oauth": "HEALTHY"}
    if result == "OAUTH_RATE_LIMITED":
        return {"onedrive_https": "RATE_LIMITED", "oauth": "UNKNOWN"}
    if result in ("OAUTH_MIXED_UNAVAILABLE", "OAUTH_UNAVAILABLE"):
        return {"onedrive_https": "DEGRADED", "oauth": "UNKNOWN"}
    return None


def read(root, clock=time.monotonic, mountinfo=Path("/proc/self/mountinfo")):
    result = {"link": physical_link(), "route": "AVAILABLE" if storage_retry.link_available() else "UNAVAILABLE",
              "internet": "UNKNOWN", "dns": "UNKNOWN", "config_https": "UNKNOWN",
              "onedrive_https": "UNKNOWN", "oauth": "UNKNOWN", "presence": "UNKNOWN", "mount_health": "UNKNOWN"}
    try:
        with mountinfo.open() as stream:
            result["presence"] = presence(stream.read(1024 * 1024 + 1))
    except OSError:
        pass
    if result["presence"] == "ABSENT":
        result["mount_health"] = "NOT_MOUNTED"
    elif result["presence"] in ("PRESENT", "PARTIAL"):
        result["mount_health"] = "UNVERIFIED"
    now = clock()
    if result["route"] == "AVAILABLE":
        for name in ("config-network-v1", "oauth-network-v1"):
            record = quiesce.read_state(root, name)
            if record and 0 <= now - record["time"] <= MAX_AGE:
                result.update(record["fields"])
        if result["presence"] == "PRESENT":
            health = quiesce.read_state(root, "mount-health-v1")
            if health and 0 <= now - health["time"] <= 120:
                result.update(health["fields"])
    return result
