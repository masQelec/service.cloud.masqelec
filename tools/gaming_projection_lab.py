"""Loopback-only C08-D/E: real NG/NE consumers over a verified POSIX view."""
import argparse
from contextlib import contextmanager
import hashlib
from io import BytesIO
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
from threading import Thread
import time
import zipfile

import trio

from gaming_vfs_range_lab import Origin, metrics
from lib import backend_owner, gaming, gaming_catalog as catalog, quiesce
from lib.gaming_inventory import RemoteProof
from lib.gaming_projection import Projection, ProjectionIOError, run_projected
from lib.gaming_range_backend import CacheProfile, DaemonRangeAdapter, read_only_gaming
from lib.gaming_ranges import VERSION, RangeSessions, build_integrity
from lib.gaming_resources import Resource

# Reuse fixture/signing helpers. No C07 test cases are executed.
from test_gaming_catalog_v2 import CatalogV2Tests


PAD_SECTORS = 4200


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_source(root, stage, chdman):
    sources = root / "sources"
    folder = sources / "roms/psx/probe"
    folder.mkdir(parents=True)
    reference, = (stage.glob("discs.*"))
    for name in ("disc-a.cue", "disc-b.cue"):
        (folder / name).write_bytes((reference / name).read_bytes())
    # Append synthetic sectors so partial reads can be measured against a much larger BIN.
    with (folder / "disc.bin").open("wb") as stream:
        stream.write((reference / "disc.bin").read_bytes())
        rng = random.Random(801)
        for _ in range(PAD_SECTORS):
            stream.write(rng.randbytes(2352))
    (folder / "fault.cue").write_text((folder / "disc-a.cue").read_text().replace("disc.bin", "fault.bin"))
    (folder / "fault.bin").hardlink_to(folder / "disc.bin")
    (folder / "small.exe").write_bytes((reference / "iso/SYNTH.EXE").read_bytes())
    if chdman is not None:
        subprocess.run(["env", f"LD_LIBRARY_PATH={chdman.parent.parent / 'lib/x86_64-linux-gnu'}",
                        str(chdman), "createcd", "-i", str(folder / "disc-a.cue"), "-o", str(folder / "disc.chd")],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return sources


def signed_fixture(source):
    class Fixture(CatalogV2Tests):
        pass

    fixture = Fixture("test_resource_selection_requires_intact_signed_local_generation")
    Fixture.setUpClass()
    fixture.setUp()
    manifest, objects = fixture.artifacts[1]
    package = manifest["systems"]["psx"]["package"]
    with zipfile.ZipFile(BytesIO(objects[package["path"]])) as archive:
        platform = catalog.decode(archive.read("catalog.json"))
    launch = platform["games"]["two-disc"]["launch"]
    launch.update(bios=[], disc_files={"disc-a": ["track"], "disc-b": ["track"]})
    platform["resources"] = {}
    files = {"disc-a": ("disc-a.cue", "disc"), "disc-b": ("disc-b.cue", "disc"),
             "track": ("disc.bin", "disc_file"), "fault-disc": ("fault.cue", "disc"),
             "fault-track": ("fault.bin", "disc_file"), "small": ("small.exe", "rom")}
    platform["games"]["fault"] = {"title": "Synthetic fault",
        "launch": {"discs": ["disc-a", "fault-disc"], "bios": [],
                   "disc_files": {"disc-a": ["track"], "fault-disc": ["fault-track"]}}, "media": {}}
    platform["games"]["small"] = {"title": "Synthetic executable",
                                   "launch": {"primary": "small", "bios": []}, "media": {}}
    if (source / "roms/psx/probe/disc.chd").exists():
        files["chd"] = ("disc.chd", "disc")
        platform["games"]["chd"] = {"title": "Synthetic CHD", "launch": {"primary": "chd", "bios": []},
                                   "media": {}}
    for key, (name, kind) in files.items():
        relative = f"roms/psx/probe/{name}"
        path = source / relative
        resource = Resource(relative, path.stat().st_size, digest(path))
        proof = RemoteProof("present", resource.size, resource.sha256)
        with path.open("rb") as stream:
            blocks = build_integrity(stream, resource, proof, chunk_bytes=64 * 1024)
        platform["resources"][key] = dict(kind=kind,
                                          path=relative, bytes=resource.size, sha256=resource.sha256,
                                          strategy="REMOTE_READ", range_integrity=blocks)
    compressed = catalog.build_zip(platform)
    package.update(bytes=len(compressed), sha256=catalog.digest(compressed))
    objects[package["path"]] = compressed
    assert fixture.push(1) == "PUBLISHED" and fixture.client.sync(fixture.remote) == "ACTIVATED"
    fixture.remote.reads.clear()
    return fixture


@contextmanager
def isolated_vfs(root, source, rclone):
    cipher, mount, cache = (root / name for name in ("cipher", "provider", "cache"))
    for path in (cipher, mount, cache):
        path.mkdir(mode=0o700)
    config = root / "fixture.conf"
    config.touch(mode=0o600)
    env = {"HOME": str(root), "PATH": "/usr/bin:/bin", "LANG": "C"}
    base = [str(rclone), "--config", str(config), "--log-level", "ERROR"]
    key = subprocess.check_output([*base, "obscure", "-"], input=b"only-local-c08-projection\n", env=env).decode().strip()

    def crypt(remote):
        return (f"[gaming_crypt]\ntype=crypt\nremote={remote}\nfilename_encryption=off\n"
                f"directory_name_encryption=false\npassword={key}\n")

    config.write_text(crypt(cipher))
    files = [str(item.relative_to(source)) for item in source.rglob("*") if item.is_file()]
    subprocess.run([*base, "copy", str(source), "gaming_crypt:"], env=env, check=True)
    origin = Origin(cipher, files)
    with ThreadingHTTPServer(("127.0.0.1", 0), origin.handler()) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        config.write_text(crypt("origin:") + f"[origin]\ntype=http\nurl=http://127.0.0.1:{server.server_port}/\n")
        command = [*base, "mount", "gaming_crypt:", str(mount), "--read-only", "--vfs-cache-mode", "full",
                   "--cache-dir", str(cache), "--direct-io", "--buffer-size", "32Ki", "--vfs-read-ahead", "32Ki",
                   "--vfs-read-chunk-size", "64Ki", "--vfs-read-chunk-size-limit", "64Ki",
                   "--vfs-cache-max-size", "32Mi", "--vfs-cache-min-free-space", "16Mi",
                   "--poll-interval", "0", "--timeout", "2s", "--low-level-retries", "1", "--retries", "1"]
        try:
            with (root / "rclone.log").open("wb") as stream, subprocess.Popen(command, env=env, stderr=stream) as proc:
                try:
                    deadline = time.monotonic() + 8
                    while not read_only_gaming(mount) and proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    assert read_only_gaming(mount), (root / "rclone.log").read_text()
                    yield origin, mount, cache, proc
                finally:
                    if mount.is_mount():
                        subprocess.run(["fusermount3", "-u", str(mount)], check=True, timeout=5)
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=5)
        finally:
            server.shutdown()


def target(stage, arch, workspace, qemu_dir):
    evidence = json.loads((stage / "abi-evidence.json").read_bytes())[arch]
    tree = stage / arch
    retroarch = tree / "bin/retroarch"
    core = tree / "cores/pcsx_rearmed_libretro.so"
    if digest(retroarch) != evidence["binaries"]["bin/retroarch"] or digest(core) != evidence["pcsx_sha256"]:
        raise ValueError("C07 target components changed")
    guest, = tree.glob("guest.*")
    env = {"HOME": str(workspace), "XDG_CONFIG_HOME": str(workspace), "PATH": "/usr/bin:/bin", "LANG": "C"}
    firmware = Path(evidence["firmware_libraries"])
    guest_libs = ":".join(map(str, (tree / "lib", guest / "mali", firmware, firmware / "pulseaudio",
                                   Path(evidence["sysroot"]) / "lib")))
    qemu = "qemu-arm" if arch == "ng" else "qemu-aarch64"
    prefix = [str(qemu_dir / qemu), "-L", str(guest), "-E", "LD_LIBRARY_PATH=" + guest_libs]
    return prefix, env, retroarch, core


def consumer(root, stage, arch, fixture, owner, mount, cache, proc, origin, qemu_dir):
    report = {}
    projection = root / "view"
    profile = root / arch
    projection.mkdir(mode=0o700, exist_ok=True)
    profile.mkdir(mode=0o700)
    prefix, env, retroarch, core = target(stage, arch, profile, qemu_dir)
    cfg = profile / "profile.cfg"
    cfg.write_text(f'video_driver = "null"\naudio_enable = "false"\naudio_driver = "null"\n'
                   f'input_driver = "null"\ninput_joypad_driver = "null"\nconfig_save_on_exit = "false"\n'
                   f'network_cmd_enable = "false"\nsort_savefiles_enable = "false"\n'
                   f'savefile_directory = "{profile}"\nsavestate_directory = "{profile}"\n')
    reserve = CacheProfile(cache, 32 * 1024**2, 16 * 1024**2, chunk_bytes=64 * 1024,
                           buffer_bytes=32 * 1024, ahead_bytes=32 * 1024)
    sessions = RangeSessions(mount, read_only_mount=read_only_gaming, has_reserve=reserve.available, max_resources=8)
    adapter = DaemonRangeAdapter(sessions, owner=owner, boot="boot-lab")
    generation = fixture.client.state()["active"]

    def launch(label, args, expected, *, game_id="two-disc", cut=False):
        before = origin.summary()
        identity = dict(boot="boot-lab", session=f"{arch}-{label}", generation=generation)
        quiesce.write_state(owner.root, gaming.SESSION, {"boot_id": "boot-lab", "mode": "NORMAL"})
        adapter.prepare(VERSION, fixture.client, **identity, system="psx", game_id=game_id)

        class FaultProjection(Projection):
            async def read(self, inode, offset, count):
                if self._node(inode).resource == "fault-track":
                    origin.offline = True
                return await super().read(inode, offset, count)

        view = (FaultProjection if cut else Projection)(adapter, identity)
        assert not adapter.release(VERSION, **identity, consumer_exited=False)
        quiesce.write_state(owner.root, gaming.SESSION, {"boot_id": "boot-lab", "mode": "GAMING"})
        content = str(projection / view.entrypoint)
        argv = [*prefix, *args(content)]
        exit_code = None
        try:
            try:
                result = trio.run(lambda: run_projected(view, projection, argv, env=env, cwd=profile, timeout=40))
            except ProjectionIOError as exc:
                if not cut:
                    raise
                (profile / f"{label}.log").write_text(str(exc) + "\n")
            else:
                exit_code = result.returncode
                output = (result.stdout + result.stderr).decode(errors="replace")
                (profile / f"{label}.log").write_text(output)
                if cut or exit_code or expected not in output:
                    raise RuntimeError(
                        f"{arch} {label} status={exit_code} reads={view.reads} failures={view.failures}: {output[-1800:]}")
        finally:
            origin.offline = False
            assert not projection.is_mount()
            assert adapter.release(VERSION, **identity, consumer_exited=True)
        measured = metrics(proc, cache, origin)
        report[label] = {**{key: measured[key] - value for key, value in before.items()},
                         "verified_reads": view.reads - view.failures, "io_failures": view.failures,
                         "exit_code": exit_code, "guard_aborted": cut, "bytes_to_engine": view.served,
                         "read_latency_mean_ms": round(view.elapsed_ns / max(1, view.reads) / 1e6, 3),
                         "read_latency_max_ms": round(view.max_ns / 1e6, 3),
                         "physical_cache_bytes": measured["physical_cache_bytes"], "rclone_rss_kib": measured["rss_kib"]}
        assert view.reads > 0

    def frontend(path):
        return [str(retroarch), "--config", str(cfg), "--verbose", "--max-frames=12", "-L", str(core), path]

    launch("retroarch", frontend, "PCSX-ReARMed")
    assert (profile / "launch.srm").stat().st_size == 131072
    probe = stage / arch / "pcsx-probe"

    def probe_args(path):
        return [str(probe), str(core), path, str(profile), str(profile / "probe.srm")]

    launch("disc-switch", probe_args, "PASS real PCSX CUE/M3U disk indexes 0->1->0")
    launch("relaunch", probe_args, "PASS restored actual core SRAM bytes=131072")
    launch("small-exe", frontend, "PCSX-ReARMed", game_id="small")
    if "chd" in fixture.client.local_view()["psx"]["games"]:
        launch("chd", frontend, "PCSX-ReARMed", game_id="chd")
        assert (profile / "disc.srm").stat().st_size == 131072
    saved = profile / "probe.srm"
    prior = digest(saved)
    scratch = profile / "fault.srm"
    shutil.copyfile(saved, scratch)

    def cut_args(path):
        return [str(probe), str(core), path, str(profile), str(scratch)]

    launch("cut-during-switch", cut_args, "", game_id="fault", cut=True)
    assert digest(saved) == prior
    launch("after-cut", probe_args, "PASS restored actual core SRAM bytes=131072", game_id="fault")
    assert not fixture.remote.reads
    return report


def run(rclone, stage, root, qemu_dir, chdman):
    root.mkdir(mode=0o700, exist_ok=False)
    sources = make_source(root, stage, chdman)
    fixture = signed_fixture(sources)
    try:
        state = root / "state"
        policy = backend_owner.schedule_path(root)
        backend_owner.select(policy, backend_owner.DAEMON, state)
        result = {}
        for arch in ("ng", "ne"):
            isolated = root / f"backend-{arch}"
            isolated.mkdir(mode=0o700)
            with isolated_vfs(isolated, sources, rclone) as (origin, mount, cache, proc):
                with backend_owner.daemon(policy, state) as owner:
                    result[arch] = consumer(root, stage, arch, fixture, owner, mount, cache, proc, origin, qemu_dir)
                assert result[arch]["retroarch"]["payload_bytes"] < (sources / "roms/psx/probe/disc.bin").stat().st_size
        return result
    finally:
        fixture.doCleanups()
        fixture.doClassCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rclone", "stage", "work", "qemu-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--chdman", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.rclone.resolve(), args.stage.resolve(), args.work.resolve(), args.qemu_dir.resolve(),
                         args.chdman.resolve() if args.chdman else None), indent=2))
