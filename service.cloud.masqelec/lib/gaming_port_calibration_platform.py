"""Common E6 platform selection and passive trace capability discovery."""
import hashlib
from pathlib import Path
import re

from . import gaming_native_fuse as fuse
from . import native_port_manifest as native

TARGETS = {"NG": "Amlogic-ng.arm", "NE": "Amlogic-ne.aarch64"}
# Existing runtime lane only. NE can be audited, not implicitly admitted
# by an older unscoped NG marker or by the presence of tracepoints.
EXISTING_RUNTIME_TARGETS = frozenset((TARGETS["NG"],))

PIN_FIELDS = ("generation", "manifest_digest", "descriptor_sha256")
PIN_SCHEMA = "squashfs-authorization/2"

EVENTS = (
    "block/block_bio_queue",
    "syscalls/sys_enter_read", "syscalls/sys_exit_read",
    "syscalls/sys_enter_pread64", "syscalls/sys_exit_pread64",
    "syscalls/sys_enter_readv", "syscalls/sys_exit_readv",
    "syscalls/sys_enter_preadv", "syscalls/sys_exit_preadv",
    "syscalls/sys_enter_mmap", "syscalls/sys_exit_mmap",
    "syscalls/sys_enter_mmap2", "syscalls/sys_exit_mmap2",
    "filemap/mm_filemap_add_to_page_cache",
    "filemap/mm_filemap_delete_from_page_cache",
    "fuse/fuse_request_send", "fuse/fuse_request_end",
)
ROOTS = (Path("/sys/kernel/tracing"), Path("/sys/kernel/debug/tracing"))
MAX_FORMAT = 32768
FIELD = re.compile(r"^\s*field:.*?\b([A-Za-z_][A-Za-z_0-9]*)\s*(?:\[[^]]*\])?;\s*offset:", re.M)


def target():
    """Only the existing proven ABI mapping, never uname or a client claim."""
    return TARGETS.get(fuse.target())


def require_target():
    result = target()
    native.require(result in TARGETS.values(), "SQUASHFS_TARGET")
    return result


def runtime_target():
    result = require_target()
    native.require(result in EXISTING_RUNTIME_TARGETS, "SQUASHFS_TARGET_UNQUALIFIED")
    return result


def authorization_target(row, *, boot=False, expected=None):
    """Legacy authorization was NG-only; new pins explicitly bind a target."""
    fields = set(PIN_FIELDS) | ({"boot"} if boot else set())
    native.require(type(row) is dict and fields <= set(row)
                   and all(native.valid_hash(row[k]) for k in PIN_FIELDS), "SQUASHFS_PILOT")
    if set(row) == fields:
        result = TARGETS["NG"]
    else:
        native.require(set(row) == fields | {"schema", "target"}
                       and row["schema"] == PIN_SCHEMA
                       and row["target"] in TARGETS.values(), "SQUASHFS_PILOT")
        result = row["target"]
    native.require(expected is None or expected == result, "SQUASHFS_TARGET")
    return result


def profile(body, target_id):
    """Select only the exact authenticated target, without cross-target fallback."""
    native.require(target_id in TARGETS.values() and target_id in body["profiles"],
                   "SQUASHFS_TARGET")
    return body["profiles"][target_id]


def trace_inventory(roots=ROOTS):
    """Bounded, read-only format inspection. Never create/enable an instance."""
    root = next((p for p in roots if (p/"instances").is_dir() and (p/"events").is_dir()), None)
    result = dict(instances_present=root is not None, events={})
    for name in EVENTS:
        row = dict(status="UNKNOWN", sha256=None, fields=[])
        if root is not None:
            try:
                with (root/"events"/name/"format").open("rb") as stream:
                    raw = stream.read(MAX_FORMAT+1)
                if 0 < len(raw) <= MAX_FORMAT:
                    fields = sorted(set(FIELD.findall(raw.decode("ascii"))))
                    if fields and "common_pid" in fields:
                        row.update(status="PRESENT",sha256=hashlib.sha256(raw).hexdigest(),fields=fields)
            except (OSError, UnicodeError):
                pass
        result["events"][name] = row
    return result
