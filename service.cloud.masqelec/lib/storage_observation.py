"""Small observations remain separate from storage authorization."""
from pathlib import Path
import time

from lib import quiesce, rclone_two_mount_health, rclone_two_mount_plan, storage_retry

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
    # Only the two multimedia roots and their four legacy targets belong
    # to this decision. Slot 3 and unrelated mounts must not trigger repair.
    entries = rclone_two_mount_health.mount_entries(text)
    mounts = {path for path in LEGACY
              if entries.get(path, {}).get("fstype") == "fuse.rclone"}
    if LEGACY <= mounts:
        return "PRESENT"
    media_targets = LEGACY | set(rclone_two_mount_plan.FUSE_ROOTS)
    return "PARTIAL" if media_targets.intersection(entries) else "ABSENT"


def gaming_topology(text):
    """Observe the intended crypt slot only; do not touch FUSE or credentials."""
    from lib import gaming_storage

    state = gaming_storage.observe_mount(text, mode="crypt")
    if state is gaming_storage.MountState.ACTIVE:
        return "PRESENT_READ_ONLY", "UNVERIFIED"
    if state is gaming_storage.MountState.ABSENT:
        return "ABSENT", "NOT_MOUNTED"
    if state is gaming_storage.MountState.DEGRADED:
        return "DEGRADED", "UNVERIFIED"
    return "UNKNOWN", "UNKNOWN"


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
              "onedrive_https": "UNKNOWN", "oauth": "UNKNOWN", "presence": "UNKNOWN", "mount_health": "UNKNOWN",
              "gaming_presence": "UNKNOWN", "gaming_mount_health": "UNKNOWN",
              "gaming_view": "UNKNOWN"}
    try:
        with mountinfo.open() as stream:
            text = stream.read(1024 * 1024 + 1)
        result["presence"] = presence(text)
        result["gaming_presence"], result["gaming_mount_health"] = gaming_topology(text)
        # Internal observation only. Gaming v1 deliberately projects its
        # existing closed storage schema; a view is not resource authority.
        from lib import gaming_mount_view
        result["gaming_view"] = gaming_mount_view.observe(text).state
    except (OSError, UnicodeError):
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
