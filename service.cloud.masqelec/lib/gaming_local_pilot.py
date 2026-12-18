"""Privileged preparation and bind handoff for the single R48 NG lab title."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

from . import gaming_catalog, gaming_mount_view as view, gaming_slot3_runtime as slot, quiesce
from . import rclone_runtime_update as runtime, rclone_two_mount_writer_fence as fence
from .gaming_cache import GamingCache
from .gaming_catalog_runtime import schema_validator
from .gaming_ranges import open_resource
from .gaming_resources import Resource
from .gaming_verifier import LaunchBudget, prepare_catalog_launch
from .rclone_two_mount_journal import _private_dir

PROFILE = Path("/storage/.config/masqelec/gaming-r48")
PERSONAL = Path("/storage/.masqelec-retro/data")
GENERATION = "d65160bcefd8f4d0c5c45ffc8181ed5734c2b8608548146f1d64209e790f3c64"
KEY_SHA256 = "4c1566b8a16ffe5c29ae258b90fd45da579ef313340b726194529d8546f7d504"
SYSTEM = "gba"
GAME = "advance-wars-2-e"
RESOURCE_ID = "advance-wars-2-e-gba"
ROM = Resource("roms/gba/Advance Wars 2 [E].gba", 8388608,
               "47f63f36e4a4d33fc19c3b534984f0975736591d99c05904c8d4b1aa8993ecd3")
TARGET = "/run/masqelec-r22/advance-wars-2.gba"


class Pilot:
    generation = GENERATION

    def __init__(self, profile, boot):
        self.profile, self.boot = profile, boot
        self.catalog_root = profile / "gaming-catalog-v2"
        self.cache_root = profile / "gaming-resources-v1"
        self.source = self.cache_root / "objects" / ROM.sha256

    def catalog_current(self):
        _private_dir(self.catalog_root)
        state = quiesce.read_state(self.catalog_root, "state.json")
        return state is not None and state.get("active") == GENERATION

    def trusted_key(self):
        key = slot.gaming_storage.read_private(self.profile / "public.pem")
        if hashlib.sha256(key).hexdigest() != KEY_SHA256:
            raise ValueError("Gaming pilot key changed")
        return key

    def cache(self):
        return GamingCache(self.profile, PERSONAL, max_bytes=ROM.size,
                           reserve_bytes=32 * 1024 * 1024)

    def lease_folder(self, session):
        from .gaming import uuid_text

        if not uuid_text(session):
            raise ValueError("Invalid Gaming pilot session")
        return self.cache_root / "sessions" / session

    def snapshot(self):
        _private_dir(self.cache_root)
        _private_dir(self.source.parent)
        info = self.source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or stat.S_IMODE(info.st_mode) != 0o444 or info.st_size != ROM.size):
            raise ValueError("Untrusted Gaming bind source")
        return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    def ready(self, session, resources):
        if resources != [RESOURCE_ID]:
            return False
        try:
            if not self.catalog_current():
                return False
            folder = self.lease_folder(session)
            _private_dir(folder.parent)
            _private_dir(folder)
            return quiesce.read_state(folder, "r48.json") == {
                "boot": self.boot, "session": session, "generation": GENERATION,
                "resource": RESOURCE_ID, "source": self.snapshot(),
            }
        except (OSError, ValueError):
            return False

    def retire(self, session):
        # The controller calls this only under admission with a fresh process/cgroup proof.
        self.cache().release(self.boot, session)

    def prepare(self, session):
        from .gaming import SESSION

        folder = self.lease_folder(session)
        with fence.hold():
            if (quiesce.closed(quiesce.ROOT)
                    or quiesce.read_state(quiesce.ROOT, "retired-" + session) is not None
                    or not self.catalog_current()):
                raise ValueError("Gaming pilot preparation unavailable")
            if self.ready(session, [RESOURCE_ID]):
                return
            # Single bounded preparation. A failed or unused lease is left for reconciliation.
            if folder.exists() or (folder.parent.exists() and any(
                    not item.name.startswith(".stage-") for item in folder.parent.iterdir())):
                raise ValueError("Previous Gaming preparation requires reconciliation")
            contract = gaming_catalog.Contract("11111111-2222-4333-8444-555555555555",
                                               {"r47-master-ng-lab": self.trusted_key()}, schema_validator())
            catalog = gaming_catalog.LocalCatalog(self.profile, contract)
            topology = self.mount_receipts()
            launch, resources = catalog.verified_selection(SYSTEM, GAME, expected_generation=GENERATION)
            rom = resources.get(RESOURCE_ID, {})
            if (launch != {"primary": RESOURCE_ID, "bios": []}
                    or rom.get("path") != ROM.path or rom.get("bytes") != ROM.size
                    or rom.get("sha256") != ROM.sha256):
                raise ValueError("Unexpected Gaming pilot descriptor")

            def fetch(path):
                if path != ROM.path:
                    raise ValueError("Unexpected Gaming pilot path")
                with os.fdopen(open_resource(Path(view.VIEW), ROM), "rb") as stream:
                    for part in iter(lambda: stream.read(256 * 1024), b""):
                        if quiesce.closed(quiesce.ROOT):
                            raise BlockingIOError("Gaming preparation interrupted")
                        yield part

            prepare_catalog_launch(
                catalog, self.cache(), fetch,
                budget=LaunchBudget(max_files=1, max_bytes=ROM.size, max_concurrent=1),
                boot=self.boot, session=session, generation=GENERATION,
                system=SYSTEM, game_id=GAME, resource_ids=[RESOURCE_ID], local_preparation=True)
            if topology != self.mount_receipts() or not self.catalog_current():
                raise ValueError("Gaming origin or generation changed")
            # File mode grants read access only inside the single-file systemd bind.
            # The cache and all host ancestors that lead to it remain private.
            fd = os.open(self.source, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                        or stat.S_IMODE(info.st_mode) not in (0o400, 0o444)):
                    raise ValueError("Unsafe Gaming cache object")
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            with quiesce._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, quiesce.ROOT):
                state = quiesce.read_state(quiesce.ROOT, SESSION)
                if (quiesce.closed(quiesce.ROOT) or (state and state["mode"] != "NORMAL")
                        or quiesce.read_state(quiesce.ROOT, "retired-" + session) is not None):
                    raise ValueError("Gaming preparation lost admission")
                quiesce.write_state(folder, "r48.json", {
                    "boot": self.boot, "session": session, "generation": GENERATION,
                    "resource": RESOURCE_ID, "source": self.snapshot(),
                })

    @staticmethod
    def mount_receipts():
        if slot.topology() != "VIEW_PRESENT_RO_UNVERIFIED":
            raise ValueError("Gaming slot is unavailable")
        paths = (slot.plan.GAMING_ROOT, view.VIEW)
        records = tuple(slot.mount_receipt(path) for path in paths)
        if not all(slot.owns_mount(path, record) for path, record in zip(paths, records)):
            raise ValueError("Gaming slot ownership unverified")
        return records


def configured(boot, profile=PROFILE):
    try:
        _private_dir(profile)
        permit = quiesce.read_state(profile, "enable.json")
        if permit != {"boot": boot, "generation": GENERATION} or not runtime.qualified_ng():
            return None
        candidate = Pilot(profile, boot)
        candidate.trusted_key()
        return candidate if candidate.catalog_current() else None
    except (OSError, ValueError):
        return None


def main():
    from . import gaming

    try:
        if os.geteuid() != 0 or len(sys.argv) != 3 or not gaming.uuid_text(sys.argv[2]):
            raise ValueError("Invalid Gaming pilot request")
        operation, session = sys.argv[1:]
        pilot = configured(gaming.BOOT.read_text().strip())
        if pilot is None:
            raise ValueError("Gaming pilot disabled")
        if operation == "prepare":
            pilot.prepare(session)
        elif operation == "discard":
            checked_at = time.monotonic()
            if not gaming.recovery_safe():
                raise ValueError("Gaming consumer exit unverified")
            with fence.hold(), quiesce._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, quiesce.ROOT):
                if quiesce.closed(quiesce.ROOT):
                    raise ValueError("Gaming session still active")
                state = quiesce.read_state(quiesce.ROOT, gaming.SESSION)
                if state and state.get("confirmed_at", 0) >= checked_at:
                    raise ValueError("Gaming recovery proof superseded")
                pilot.retire(session)
        elif operation == "bind-source":
            with quiesce._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, quiesce.ROOT):
                state = quiesce.read_state(quiesce.ROOT, gaming.SESSION)
                if (not state or state["mode"] != "GAMING" or state["source"] != "CLOUD"
                        or state["id"] != session or state["boot_id"] != pilot.boot
                        or state.get("local_pilot") is not True
                        or quiesce.read_state(quiesce.ROOT, "retired-" + session) is not None
                        or state.get("generation") != GENERATION or not pilot.ready(session, state["resources"])):
                    raise ValueError("Gaming pilot admission unverified")
                print(json.dumps({"boot": pilot.boot, "session": session, "generation": GENERATION,
                                  "resource": RESOURCE_ID, "source": str(pilot.source), "target": TARGET,
                                  "bytes": ROM.size, "sha256": ROM.sha256}))
        else:
            raise ValueError("Invalid Gaming pilot operation")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
