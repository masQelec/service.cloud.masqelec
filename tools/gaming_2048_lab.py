"""Joint 2048 lab run using the producer's pinned, unpublished preview."""
import argparse
import json
import shutil
from pathlib import Path
import subprocess

from gaming_projection_lab import digest, target
from lib import backend_owner, gaming, quiesce
from lib.gaming_cache import GamingCache
from lib.gaming_resources import Resource

PORT = "masqelec-2048"
PRODUCER = "8e2aba2dc8d3083e80d9ec13be1eda3350df8526"


def resolve(preview, evidence, arch):
    index = preview / "SHA256SUMS"
    generation = digest(index)
    if generation != evidence["preview_sha256sums"]:
        raise ValueError("Producer generation changed")
    contents = {path.removeprefix("./"): sha for sha, path in (line.split(maxsplit=1)
                for line in index.read_text().splitlines())}
    path = "GitHub/gaming/ports/catalog.json"
    catalogue = preview / path
    if digest(catalogue) != contents[path]:
        raise ValueError("Producer catalogue changed")
    endpoint = evidence["manifests"][f"port-{arch}"]
    manifest = preview / "GitHub" / endpoint["path"]
    if manifest.stat().st_size != endpoint["bytes"] or digest(manifest) != endpoint["sha256"]:
        raise ValueError("Producer manifest changed")
    port = json.loads(manifest.read_bytes())
    selection = json.loads(catalogue.read_bytes())["games"][PORT]["launch"]
    entry, = port["gamingcloud"]["files"]
    payload = port["payload_files"][port["core"]]
    if (port["schema_version"] != 1 or port["architecture"] != arch or port["id"] != PORT
            or port["engine"] != "libretro" or port["gamingcloud"]["original_assets_required"] is not False
            or selection["port_script"] != PORT + "-script" or port["gamingcloud"]["runtimes"]
            or entry["strategy"] != "LOCAL_TECHNICAL" or entry["scope"] != arch
            or port["storage"]["persistent_paths"] != ["saves/"]
            or payload != {"bytes": entry["bytes"], "sha256": entry["sha256"]}
            or entry["sha256"] != port["core_sha256"]
            or entry["path"] != f'ports/{PORT}/{port["version"]}/{arch}/{port["core"]}'):
        raise ValueError("Unexpected 2048 selection")
    return generation, Resource(entry["path"], entry["bytes"], entry["sha256"])


def run(preview, evidence, stage, qemu_dir, work):
    work.mkdir(mode=0o700, exist_ok=False)
    report = {}
    root = work / "run"
    policy = backend_owner.schedule_path(work)
    backend_owner.select(policy, backend_owner.DAEMON, root)
    for arch in ("ng", "ne"):
        generation, resource = resolve(preview, evidence, arch)
        personal = work / arch / "personal"
        shelf = work / arch / "cache"
        shelf.mkdir(mode=0o700, parents=True)
        cache = GamingCache(shelf, personal, max_bytes=1024**2, reserve_bytes=4096)
        profile = cache.port_workspace(personal / PORT)
        prefix, env, retroarch, _ = target(stage, arch, profile, qemu_dir)
        # QEMU rewrites the guest root. Provision a real, private ext4 save
        # directory in it, reachable by openat from "/" without symlinks.
        guest = cache.port_workspace(profile / "guest")
        loader = "ld-linux-armhf.so.3" if arch == "ng" else "ld-linux-aarch64.so.1"
        (guest / "lib").mkdir(mode=0o700)
        shutil.copyfile(Path(prefix[2]) / "lib" / loader, guest / "lib" / loader)
        prefix[2] = str(guest)
        save_path = f"/storage/{PORT}/saves"
        saves = cache.port_workspace(guest / save_path.lstrip("/"))
        cfg = profile / "profile.cfg"
        cfg.write_text(f'video_driver = "null"\naudio_enable = "false"\naudio_driver = "null"\n'
                       f'input_driver = "null"\ninput_joypad_driver = "null"\nconfig_save_on_exit = "false"\n'
                       f'network_cmd_enable = "false"\nsort_savefiles_enable = "false"\n'
                       f'sort_savefiles_by_content_enable = "false"\nsavefile_directory = "{save_path}"\n')
        fetches = []
        saved = saves / "masqelec-2048.v1"

        def fetch(path):
            if path != resource.path:
                raise ValueError("Unselected port resource")
            fetches.append(path)
            yield (preview / "OneDrive" / path).read_bytes()

        with backend_owner.daemon(policy, root) as owner:
            for launch in ("first", "cached"):
                assert owner.owned()
                quiesce.write_state(root, gaming.SESSION, {"boot_id": "boot-lab", "mode": "NORMAL"})
                tree = cache.prepare("boot-lab", launch, (resource,), fetch)
                library = tree / resource.path
                readelf = subprocess.check_output(["readelf", "-hW", library], text=True)
                abi = ("ELF32", "hard-float ABI") if arch == "ng" else ("ELF64", "AArch64")
                assert all(item in readelf for item in abi)
                assert cache.clean() == []
                quiesce.write_state(root, gaming.SESSION, {"boot_id": "boot-lab", "mode": "GAMING"})
                result = subprocess.run([*prefix, str(retroarch), "--config", str(cfg), "--verbose",
                                         "--max-frames=12", "-L", str(library)], env=env, cwd=profile,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
                (profile / f"{launch}.log").write_bytes(result.stdout)
                if result.returncode or not saved.is_file() or saved.stat().st_size == 0:
                    raise RuntimeError(f"{arch} {launch} 2048 status={result.returncode}: "
                                       + result.stdout.decode(errors="replace")[-2000:])
                assert cache.release("boot-lab", launch)
            assert not list(cache.sessions.iterdir()) and len(fetches) == 1
        report[arch] = {"generation": generation, "core_bytes": resource.size, "technical_fetches": len(fetches),
                        "local_save_bytes": saved.stat().st_size, "sessions_released": True}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("producer", "preview", "stage", "work", "qemu-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    evidence = json.loads(subprocess.check_output(
        ["git", "-C", str(args.producer), "show", f"{PRODUCER}:evidence/r00-g1/results.json"]))
    print(json.dumps(run(args.preview.resolve(), evidence, args.stage.resolve(), args.qemu_dir.resolve(),
                         args.work.resolve()), indent=2))
