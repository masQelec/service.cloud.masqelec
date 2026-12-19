"""Opt-in C12 jobs for the existing C05-B scheduler and v2 catalogue."""
from base64 import b64encode
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from . import gaming_catalog as catalog, gaming_github, persistent_scheduler, quiesce
from .gaming_inventory import InventoryJournal
from .gaming_inventory import RemoteProof
from .gaming_inventory_baseline import confirmed_inventory, generation_digest
from .gaming_producer import MAX_MANIFEST
from .gaming_ranges import build_integrity, open_resource
from .gaming_resources import Resource
from .rclone_two_mount_journal import _private_dir, _replace_private

FILE_LIMIT = 32 * 1024 * 1024


def read_file(path, limit=FILE_LIMIT):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("Invalid Gaming handoff file size")
    return raw


def read_handoff(root, name, limit=FILE_LIMIT):
    """Read one bounded regular file below a local staging root, without symlinks."""
    if not isinstance(name, str) or any(
            part in ("", ".", "..") or any(ord(char) < 32 or char in "\\:%?#" for char in part)
            for part in name.split("/")):
        raise ValueError("Invalid Gaming handoff path")
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, directory)
    try:
        *parents, filename = name.split("/")
        for part in parents:
            next_fd = os.open(part, directory, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        with os.fdopen(os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Invalid Gaming handoff file")
            raw = stream.read(limit + 1)
    finally:
        os.close(fd)
    if not 0 < len(raw) <= limit:
        raise ValueError("Invalid Gaming handoff file size")
    return raw


def editorial_snapshot(raw):
    snapshot = catalog.decode(raw)
    if (not isinstance(snapshot, dict)
            or set(snapshot) != {"schema", "inventory_generation", "inventory_revision", "revision",
                                 "updated_at", "key_id", "platforms", "retired_systems"}
            or type(snapshot["schema"]) is not int or snapshot["schema"] != 1
            or type(snapshot["inventory_revision"]) is not int
            or not isinstance(snapshot["platforms"], dict)
            or not isinstance(snapshot["retired_systems"], list)):
        raise ValueError("Invalid Gaming editorial snapshot")
    return snapshot


def schema_validator():
    from . import gaming_dependencies

    gaming_dependencies.enable()
    from jsonschema import Draft202012Validator, FormatChecker, ValidationError

    schemas = Path(__file__).resolve().parents[1] / "docs" / "catalog-v2-draft"
    validators = {name: Draft202012Validator(catalog.decode(read_file(schemas / (name + ".schema.json"))),
                                            format_checker=FormatChecker())
                  for name in ("catalog", "manifest", "signature")}

    def validate(name, value):
        try:
            validators[name].validate(value)
        except ValidationError:
            raise ValueError("Gaming catalogue schema rejected") from None

    return validate


class MasterPublication:
    """Consume only complete editorial snapshots and Ubuntu confirmations."""

    def __init__(self, contract, transport, inbox, spool, baseline, confirmed, *, sign=None, ranges=None):
        self.contract = contract
        self.transport = transport
        self.inbox = inbox
        self.spool = spool
        self.baseline = baseline
        self.confirmed = confirmed
        self.sign, self.ranges = sign, ranges

    def __call__(self):
        try:
            ready = catalog.decode(read_handoff(self.inbox, "ready.json", 4096))
        except FileNotFoundError:
            return persistent_scheduler.Deferred("gaming_waiting_for_scrape")
        if not isinstance(ready, dict):
            raise ValueError("Invalid Gaming scrape completion")
        generation = ready.get("sha256")
        if (set(ready) != {"schema", "sha256"} or type(ready["schema"]) is not int
                or ready["schema"] != 1 or not isinstance(generation, str)
                or not catalog.SHA.fullmatch(generation)):
            raise ValueError("Invalid Gaming scrape completion")
        source = "generations/" + generation
        raw_snapshot = read_handoff(self.inbox, source + "/editorial.json")
        if catalog.digest(raw_snapshot) != generation:
            raise ValueError("Gaming editorial snapshot changed")
        snapshot = editorial_snapshot(raw_snapshot)
        baseline = catalog.decode(read_file(self.baseline))
        if (baseline["generation"] != generation_digest(baseline)
                or snapshot["inventory_generation"] != baseline["generation"]):
            raise ValueError("Gaming inventory baseline mismatch")
        changes = self.confirmed(baseline["journal_revision"])
        effective = confirmed_inventory(baseline, changes)
        if snapshot["inventory_revision"] != effective["journal_revision"]:
            return persistent_scheduler.Deferred("gaming_waiting_for_matching_inventory")

        revision, inventories = snapshot["revision"], snapshot["platforms"]
        verified = effective["entries"]
        for platform in inventories.values():
            if set(platform) != {"games", "resources", "retired_games"} or not isinstance(platform["resources"], dict):
                raise ValueError("Invalid Gaming editorial platform")
            for resource in platform["resources"].values():
                row = verified.get(resource["path"], {})
                if (row.get("state"), row.get("size"), row.get("sha256")) != (
                        "verified", resource["bytes"], resource["sha256"]):
                    return persistent_scheduler.Deferred("gaming_resource_unconfirmed")
                if (self.sign is not None and resource.get("strategy") == "REMOTE_READ"
                        and not self.ranges(resource)):
                    return persistent_scheduler.Deferred("gaming_range_unconfirmed")

        previous, old_catalogs = catalog.read_publication(self.contract, self.transport)
        retired_systems = set(snapshot["retired_systems"])
        if previous is not None and revision == previous["revision"]:
            expected_platforms = {system for system, item in previous["systems"].items()
                                  if item["state"] == "retired"}
            if (inventories.keys() == old_catalogs.keys()
                    and retired_systems <= expected_platforms
                    and all(fields == {name: old_catalogs[system][name] for name in fields}
                            for system, fields in inventories.items())
                    and snapshot["updated_at"] == previous["updated_at"]
                    and snapshot["key_id"] == previous["key_id"]):
                return "UNCHANGED"
            raise ValueError("Gaming editorial revision already used")

        removed = {event["path"] for event in changes["operations"]
                   if event["operation"] == "remove"} - verified.keys()
        for system, old in old_catalogs.items():
            current = inventories.get(system, {})
            for game_id in old["games"].keys() - current.get("games", {}).keys():
                launch = old["games"][game_id]["launch"]
                game_ids = ([launch["primary"]] if "primary" in launch else
                            launch.get("discs", []) + [launch.get("port_script")])
                if not any(old["resources"].get(item, {}).get("path") in removed for item in game_ids):
                    raise ValueError("Gaming retirement has no confirmed removal")

        manifest, objects = catalog.prepare_publication(
            self.contract, inventories, revision=revision, updated_at=snapshot["updated_at"],
            key_id=snapshot["key_id"], previous_manifest=previous, previous_catalogs=old_catalogs,
            retired_systems=retired_systems)
        raw = catalog.encode(manifest)
        old_media = {catalog.media_path(desc) for platform in old_catalogs.values()
                     for game in platform["games"].values() for desc in game["media"].values()}
        for platform in inventories.values():
            for game in platform["games"].values():
                for desc in game["media"].values():
                    path = catalog.media_path(desc)
                    if path not in old_media and path not in objects:
                        objects[path] = catalog.check_media(
                            read_handoff(self.inbox, source + "/" + path, catalog.MEDIA_LIMIT), desc)
        old_ports = {item["path"] for _, _, _, item in catalog.producer_objects(old_catalogs)}
        for game_id, binding, arch, item in catalog.producer_objects(inventories):
            path = item["path"]
            data = (catalog.fetch(self.transport, path, MAX_MANIFEST) if path in old_ports
                    else read_handoff(self.inbox, source + "/" + path, MAX_MANIFEST))
            producer = catalog.bound_manifest(game_id, binding, arch, data)
            allowed = ("blocked", "approved") if self.transport.branch == gaming_github.LAB_BRANCH else ("approved",)
            if producer.get("publication") not in allowed:
                raise ValueError("Gaming producer publication not authorized")
            for resource in producer["gamingcloud"]["files"]:
                row = verified.get(resource["path"], {})
                if (row.get("state"), row.get("size"), row.get("sha256")) != (
                        "verified", resource["bytes"], resource["sha256"]):
                    return persistent_scheduler.Deferred("gaming_port_resource_unconfirmed")
                if (self.sign is not None and resource.get("strategy") == "REMOTE_READ"
                        and not self.ranges(resource)):
                    return persistent_scheduler.Deferred("gaming_range_unconfirmed")
            if path not in old_ports:
                objects[path] = data
        key = catalog.digest(raw)
        _replace_private(self.spool / (key + ".json"), raw)
        def recheck_handoff():
            if (catalog.decode(read_handoff(self.inbox, "ready.json", 4096)) != ready
                    or self.confirmed(baseline["journal_revision"]) != changes):
                raise BlockingIOError("Gaming editorial or inventory head changed")

        if self.sign is None:
            try:
                envelope = read_file(self.spool / (key + ".sig.json"), 1024)
            except FileNotFoundError:
                return persistent_scheduler.Deferred("gaming_waiting_for_signature")
        else:
            recheck_handoff()
            envelope = self.sign(raw, manifest["key_id"])
        return catalog.publish(self.contract, self.transport, raw, envelope, objects,
                               transport_ports=True, before_commit=recheck_handoff)


def local_signer(contract, private_key, spool):
    def sign(raw, key_id):
        from .gaming_storage import read_private

        key = read_private(private_key)
        with NamedTemporaryFile(dir=spool) as message, NamedTemporaryFile(dir=spool) as sealed:
            message.write(catalog.DOMAIN + raw)
            message.flush()
            sealed.write(key)
            sealed.flush()
            try:
                result = subprocess.run(
                    ["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", sealed.name, "-in", message.name],
                    capture_output=True, check=True, timeout=5)
            except subprocess.SubprocessError:
                raise ValueError("Gaming signing failed") from None
        if len(result.stdout) != 64:
            raise ValueError("Invalid Gaming signature length")
        envelope = catalog.encode({"schema": catalog.FORMAT, "key_id": key_id, "algorithm": "Ed25519",
                                   "signature": b64encode(result.stdout).decode("ascii")})
        contract.authenticate(raw, envelope)
        return envelope
    return sign


def range_attestation(spool, guard, mount=None):
    from . import gaming_local_pilot

    view = Path(gaming_local_pilot.view.VIEW) if mount is None else Path(mount)

    def check(descriptor):
        guard()
        resource = Resource(descriptor["path"], descriptor["bytes"], descriptor["sha256"])
        expected = descriptor["range_integrity"]
        width = expected["chunk_bytes"]
        safe = spool / f"range-{resource.sha256}-{width}.json"
        try:
            return catalog.decode(read_file(safe)) == expected
        except FileNotFoundError:
            pass
        receipt = gaming_local_pilot.Pilot.mount_receipts()
        with os.fdopen(open_resource(view, resource), "rb") as stream:
            class GuardedReader:
                def read(self, size):
                    guard()
                    return stream.read(size)

            actual = build_integrity(GuardedReader(), resource, RemoteProof("present", resource.size, resource.sha256),
                                     chunk_bytes=width)
        if receipt != gaming_local_pilot.Pilot.mount_receipts() or actual != expected:
            return False
        _replace_private(safe, catalog.encode(actual))
        return True
    return check


class Runtime:
    def __init__(self, root, profile, local, transport, *, publish=None, interval=300,
                 stopping=lambda: False, transport_ports=True):
        self.root = root
        self.local = local
        self.profile = profile
        self.transport = transport
        self.publish = publish
        self.interval = interval
        self.stopping = stopping
        self.transport_ports = transport_ports

    def guard(self):
        if self.stopping() or quiesce.closed(self.root):
            raise BlockingIOError("Gaming catalogue deferred by admission")

    def tick(self, schedule, *, offline):
        def run(action):
            try:
                if offline:
                    return persistent_scheduler.Deferred("gaming_no_route")
                with quiesce.operation(self.root, worker="gaming_catalog"):
                    self.guard()
                    return action()
            except FileNotFoundError:
                return persistent_scheduler.Deferred("gaming_handoff_missing")
            except (ValueError, KeyError, TypeError, BadZipFile):
                return persistent_scheduler.Deferred("gaming_generation_rejected")

        config = (str(self.profile), self.transport.branch, self.local.contract.library_id)
        if self.publish is not None:
            catalog.scheduled_catalog(schedule, "publish", self.interval, config, lambda: run(self.publish),
                                      independent=True, cooldown=0)
        catalog.scheduled_catalog(schedule, "sync", self.interval, config, lambda: run(
            lambda: self.local.sync(self.transport, transport_ports=self.transport_ports, before_activate=self.guard)),
                                  independent=True, cooldown=0)


def configured(root, profile, path, stopping):
    """Private, explicitly supplied, local config. Only the lab ref can write."""
    info = path.lstat()
    if info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("Gaming runtime requires a private configuration")
    _private_dir(path.parent)
    config = catalog.decode(read_file(path, 16384))
    config_path = lambda name: path.parent / config[name]
    if config["role"] not in ("MASTER", "CLIENT"):
        raise ValueError("Unsupported Gaming catalogue role")

    contract = catalog.Contract(config["library_id"], {
        name: read_file(path.parent / filename, 4096) for name, filename in config["public_keys"].items()
    }, schema_validator())
    local = catalog.LocalCatalog(profile, contract)
    token = config.get("publish_token")
    signing_key = config.get("signing_key")
    if token and (config["role"] != "MASTER" or config["branch"] != gaming_github.LAB_BRANCH):
        raise PermissionError("Gaming publication requires MASTER and the isolated lab channel")
    if signing_key is not None and (
            config["role"] != "MASTER" or config["branch"] != gaming_github.LAB_BRANCH or not token
            or not isinstance(signing_key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}\.pem", signing_key)):
        raise PermissionError("Gaming signing requires the private MASTER configuration")
    request = gaming_github.https_contents_request(read_token=config.get("read_token"), publish_token=token)

    def guarded_request(*args):
        runtime.guard()
        return request(*args)

    transport = gaming_github.GamingGitHub(branch=config["branch"], request=guarded_request,
                                            publish_authorized=bool(token))
    runtime = Runtime(root, profile, local, transport, stopping=stopping)
    if config["role"] == "MASTER":
        inbox, spool = config_path("inbox"), config_path("spool")
        _private_dir(inbox)
        _private_dir(spool)

        def confirmed(cursor):
            if "journal_root" in config:
                return InventoryJournal(config_path("journal_root")).confirmed_since(cursor)
            export = catalog.decode(read_file(config_path("confirmed_export")))
            if (export.get("from_revision") != cursor
                    or export.get("generation") != catalog.decode(read_file(config_path("baseline")))["generation"]):
                raise ValueError("Invalid Ubuntu confirmations export")
            return export["changes"]

        signer = local_signer(contract, config_path("signing_key"), spool) if signing_key is not None else None
        attest = range_attestation(spool, runtime.guard) if signer else None
        runtime.publish = MasterPublication(contract, transport, inbox, spool, config_path("baseline"), confirmed,
                                            sign=signer, ranges=attest)
    return runtime


def export_confirmed(journal_root, baseline_path, destination):
    baseline = catalog.decode(read_file(baseline_path))
    if baseline["generation"] != generation_digest(baseline):
        raise ValueError("Invalid Gaming inventory baseline")
    cursor = baseline["journal_revision"]
    changes = InventoryJournal(journal_root).confirmed_since(cursor)
    confirmed_inventory(baseline, changes)
    _private_dir(destination.parent)
    _replace_private(destination, catalog.encode({
        "generation": baseline["generation"], "from_revision": cursor, "changes": changes,
    }))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Export only confirmed Ubuntu Gaming inventory changes")
    parser.add_argument("--journal-root", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    export_confirmed(args.journal_root, args.baseline, args.output)
