"""Bounded OAuth probe shared by Kodi and the autonomous backend."""
import re
import subprocess
from . import rclone_token_policy as policy

def probe(name, config_path, binary_provider):
    """Resultado: ok, auth, unavailable. No registra stderr (puede tener secretos)."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name):
        return "unavailable"
    try:
        binary = binary_provider()
        cmd = [
            binary, "lsf", name + ":", "--max-depth=1",
            "--config", config_path,
            "--retries=1", "--low-level-retries=1",
            "--contimeout=10s", "--timeout=20s",
        ]
        proc = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=45, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"
    if proc.returncode == 0:
        return "ok"
    stderr = proc.stderr[-8192:].lower()
    if policy.auth_failure(stderr):
        return "auth"
    if any(marker in stderr for marker in (
        b"rate limit", b"ratelimit", b"429", b"quota exceeded",
        b"throttl",
    )):
        return "rate_limited"
    return "unavailable"

