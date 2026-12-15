"""Attest the real R00-G2 draft in a signed and offline Cloud lab catalogue."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import shutil

from gaming_doom_vfs_lab import PORTS_COMMIT, mount_backend, producer_inputs, run_doom, sandbox, sha
from lib import backend_owner, gaming, quiesce
from lib import gaming_catalog as catalog
from lib.gaming_cache import GamingCache
from lib.gaming_projection import Projection
from lib.gaming_range_backend import DaemonRangeAdapter, read_only_gaming
from lib.gaming_ranges import RangeSessions, VERSION
from lib.gaming_producer import VerifiedPortSelection, resolve_port
from test_gaming_catalog_v2 import CatalogV2Tests


def rejected(function, errors=ValueError):
    try:
        function()
    except errors:
        return
    raise AssertionError("Invalid producer input was accepted")


def exercise(repo, lab, target_args=None):
    _, _, source, wad, artifacts = producer_inputs(repo, lab)
    steps = {}

    def record(name):
        steps[name] = "PASS"

    def producer_file(name):
        return json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{PORTS_COMMIT}:evidence/r01-p2/{name}.json"]))
    evidence = producer_file("results")
    preview = lab / evidence["preview"]
    runtime = lab / evidence["shared_sdl2_preview"]
    binding = producer_file("catalog-binding.draft")["games"]["chocolate-doom"]["producer"]
    platform = json.loads((preview / "GitHub/gaming/ports/catalog.json").read_bytes())
    original = {key: platform[key] for key in ("games", "resources", "retired_games")}
    original["games"]["chocolate-doom"]["producer"] = binding
    original["resources"]["freedoom-phase2"].update(
        strategy=wad["strategy"], range_integrity=wad["range_integrity"])

    class Fixture(CatalogV2Tests):
        pass
    fixture = Fixture("test_resource_selection_requires_intact_signed_local_generation")
    Fixture.setUpClass()
    fixture.setUp()
    contract = fixture.contract
    client, transport = fixture.client, fixture.remote

    def commit(inventory, number, previous=None):
        manifest, objects = catalog.prepare_publication(
            contract, {"ports": inventory}, revision=number, updated_at=f"2026-12-{14 + number}T12:00:00Z",
            key_id="synthetic-publisher", previous_manifest=previous,
            previous_catalogs=client.local_view() if previous else None)
        cover = catalog.media_path(inventory["games"]["chocolate-doom"]["media"]["cover"])
        objects[cover] = (preview / "GitHub" / cover).read_bytes()
        raw = catalog.encode(manifest)
        assert catalog.publish(contract, transport, raw, fixture.sign(raw), objects) == "PUBLISHED"
        assert client.sync(transport) == "ACTIVATED"
        return manifest, catalog.digest(raw)

    def metadata(path, limit):
        with (preview / "GitHub" / path).open("rb") as stream:
            return stream.read(limit + 1)

    def technical(path, limit):
        tree = runtime if path.startswith("ports/runtimes/") else preview
        with (tree / "OneDrive" / path).open("rb") as stream:
            return stream.read(limit + 1)

    def resolve(generation, arch="ng", *, read_manifest=metadata, read_technical=technical, laboratory=True):
        return resolve_port(client, "chocolate-doom", arch, generation, read_manifest, read_technical,
                            laboratory=laboratory)

    try:
        first, generation = commit(original, 1)
        transport.reads.clear()
        plans = [resolve(generation, arch) for arch in ("ng", "ne")]
        assert plans[0].remote == plans[1].remote and len(plans[0].remote) == 1
        assert plans[0].entrypoint != plans[1].entrypoint and transport.reads == []
        record("binding_and_shared_wad")
        targets = target_launch(target_args, client, source, wad, plans, technical) if target_args else {}
        for arch in targets:
            record("signed_target_" + arch)
        rejected(lambda: resolve(generation, laboratory=False))
        record("publication_block")
        rejected(lambda: resolve(generation, read_manifest=lambda p, n: metadata(p, n)[:-1] + b" "))
        record("altered_manifest")

        def altered(p, n):
            value = technical(p, n)
            return b"X" + value[1:]

        rejected(lambda: resolve(generation, read_technical=altered))
        record("substituted_technical_payload")
        rejected(lambda: resolve(generation, read_technical=lambda p, n: b"" if "/runtimes/" in p else technical(p, n)))
        record("missing_runtime")

        wrong = deepcopy(original)
        entry = first["systems"]["ports"]["package"]
        active_zip = client.path("zip", entry["sha256"])
        image = active_zip.read_bytes()
        try:
            wrong["games"]["chocolate-doom"]["producer"]["manifests"]["ng"]["sha256"] = "0"*64
            changed = {"schema": catalog.FORMAT, "revision": 1, "library_id": contract.library_id,
                       "system": "ports", **wrong}
            active_zip.write_bytes(catalog.build_zip(changed))
            rejected(lambda: resolve(generation))
        finally:
            active_zip.write_bytes(image)
        assert resolve(generation).generation == generation
        record("tampered_catalog_package")

        # A newly signed generation may still reference an artifact of the wrong ABI.
        # Sign those wrong manifest bytes under the canonical NG route and reject them.
        wrong = deepcopy(original)
        wrong_bytes = metadata(binding["manifests"]["ne"]["path"], 262144)
        wrong["games"]["chocolate-doom"]["producer"]["manifests"]["ng"].update(
            bytes=len(wrong_bytes), sha256=catalog.digest(wrong_bytes))
        second, obsolete = commit(wrong, 2, first)
        rejected(lambda: resolve(obsolete, read_manifest=lambda p, n: wrong_bytes))
        record("wrong_architecture")

        wrong = deepcopy(original)
        wrong["resources"]["freedoom-phase2"]["sha256"] = "1" * 64
        _, wrong_generation = commit(wrong, 3, second)
        rejected(lambda: resolve(wrong_generation))
        record("unsigned_wad_substitute")
        rejected(lambda: resolve(generation))
        record("stale_selection")
        signature = client.path("signature", obsolete)
        saved_signature = signature.read_bytes()
        signature.unlink()
        rejected(client.rollback, FileNotFoundError)
        assert client.state()["active"] == wrong_generation
        signature.write_bytes(saved_signature)
        assert client.rollback() and client.state()["active"] == obsolete
        assert client.state()["accepted"] == wrong_generation
        record("transactional_activation_and_authorized_rollback")
        return {"cases": steps, "artifacts": artifacts, "generation": generation, "remote_resources": 1,
                "technical_bytes": {plan.architecture: sum(item.size for item in plan.technical) for plan in plans},
                "targets": targets}
    finally:
        fixture.doCleanups()
        fixture.doClassCleanups()


def target_launch(args, client, source, descriptor, plans, read_technical):
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {}
    evidence = json.loads((args.stage / "abi-evidence.json").read_bytes())
    policy = backend_owner.schedule_path(output)
    root = output / "run"
    backend_owner.select(policy, backend_owner.DAEMON, root)
    with sandbox(output, args.rclone.resolve(), source, descriptor, 0) as (prefix, env, _):
        for plan in plans:
            arch = plan.architecture
            directory = output / arch
            shelf = directory / "cache"
            shelf.mkdir(mode=0o700, parents=True)
            saved = directory / "personal"
            cache = GamingCache(shelf, saved, max_bytes=8*1024**2, reserve_bytes=4096)
            executable = directory / "engine"
            executable.mkdir(mode=0o700)
            view = directory / "view"
            view.mkdir(mode=0o700)
            with mount_backend(directory, prefix, env, "C") as backend, backend_owner.daemon(policy, root) as owner:
                provider, _, _ = backend
                session = dict(boot="doom-target", session=f"doom-{arch}", generation=plan.generation)
                quiesce.write_state(root, gaming.SESSION, {"boot_id": "doom-target", "mode": "NORMAL"})
                resources = {resource.path: resource for resource in plan.technical}

                def fetch(path):
                    yield read_technical(path, resources[path].size)

                tree = cache.prepare(session["boot"], session["session"], plan.technical, fetch)
                # The launch directory belongs solely to this consumer session.
                # Preserve the read-only verified cache and make a local executable copy.
                for item in plan.technical:
                    binary = executable / Path(item.path).name
                    shutil.copyfile(tree / item.path, binary)
                    if sha(binary) != item.sha256:
                        raise ValueError("Technical component changed during staging")
                    binary.chmod(0o500)
                trusted_engine = executable / Path(plan.entrypoint).name
                target = evidence[arch]
                target_tree = args.stage / arch
                guest, = target_tree.glob("guest.*")
                firmware = Path(target["firmware_libraries"])
                libraries = ":".join(map(str, (executable, guest / "mali", firmware, firmware / "pulseaudio")))
                emulator = args.qemu_dir / ("qemu-arm" if arch == "ng" else "qemu-aarch64")
                sessions = RangeSessions(provider, read_only_mount=read_only_gaming,
                                         has_reserve=lambda: shutil.disk_usage(provider.parent).free >= 64*1024**2,
                                         max_resources=1)
                adapter = DaemonRangeAdapter(sessions, owner=owner, boot=session["boot"])
                verified = VerifiedPortSelection(client, "chocolate-doom", plan)
                adapter.prepare(VERSION, verified, **session, system="ports", game_id="chocolate-doom")
                projection = Projection(adapter, session)
                quiesce.write_state(root, gaming.SESSION, {"boot_id": "doom-target", "mode": "GAMING"})
                try:
                    result = run_doom(saved, trusted_engine, None, view / projection.entrypoint,
                                      projection=projection, mount=view, timeout=45,
                                      engine_prefix=(str(emulator), "-L", str(guest), "-E", "LD_LIBRARY_PATH=" + libraries))
                    if not result["ok"] or projection.served == 0:
                        raise ValueError(f"{arch} signed target execution failed: {result}")
                finally:
                    assert not view.is_mount()
                    assert adapter.release(VERSION, **session, consumer_exited=True)
                    assert cache.release(session["boot"], session["session"])
                report[arch] = {"tics": result["tics"], "verified_bytes": projection.served,
                                "engine_status": result["exit"], "session_released": True}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ports", type=Path, required=True)
    parser.add_argument("--lab", type=Path, required=True)
    for name in ("output", "stage", "qemu-dir", "rclone"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    options = (args.output, args.stage, args.qemu_dir, args.rclone)
    if any(options) and not all(options):
        parser.error("Pass all four target-run arguments together")
    print(json.dumps(exercise(args.ports, args.lab, args if args.output else None), indent=2))
