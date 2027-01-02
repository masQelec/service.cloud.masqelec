"""masQelec Gaming Manager: Ubuntu import, incremental editorial and manifest jobs.

No automatic publication or device mutation. Explicit approval for import/sign.
"""
import argparse
from gaming_manager_timing import phase
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_editorial as ed
from gaming_import import fail, plan, safe_destination, canonical_root, staging_path
from gaming_import_transfer import execute, fingerprint, lock, private_dir, record, lease_fds
from gaming_remote_qualification import (STATE, MOUNT, DirectRead, Probe, discover,
                                         cache_observation, visible, JOB)
from gaming_producer import reconcile
from gaming_ubuntu_stage import (GitBaseline, validate_baseline, StageMedia, write_file,
                                 native_rows, ordinary_index, preview_resolver, carried_native)
from lib.gaming_catalog_runtime import read_handoff
from gaming_ubuntu_download import pinned_public, timestamp


def safe_output(path, roots):
    path = Path(path).absolute()
    if path.exists() or path.is_symlink() or canonical_root(path.parent) != path.parent:
        fail("OUTPUT_NOT_NEW")
    for root in roots:
        if path.is_relative_to(Path(root).resolve()):
            fail("OUTPUT_INSIDE_SOURCE")
    return path


def require_stable_mount(binding):
    """Mode-independent integrity gate; no forced remount.

    Dirty/unverifiable VFS metadata is not evidence of stable resources.
    Direct backend reads and operation-specific revision fences still apply.
    """
    binding.check()
    from dataclasses import replace
    metadata = binding.cache_dir / "vfsMeta"
    if binding.cache_mode != "off" or metadata.exists() or metadata.is_symlink():
        observed, dirty = cache_observation(binding if binding.cache_mode != "off" else replace(binding, cache_mode="full"))
        if observed != "NO_DIRTY_METADATA_OBSERVED" or dirty != 0:
            fail("VFS_WRITES_PENDING_OR_UNVERIFIED")
    binding.check()


def qualified(binding, job):
    require_stable_mount(binding)
    if not JOB.fullmatch(job or ""):
        fail("PROBE_ID_REQUIRED")
    directory = private_dir(STATE / job)
    info = (directory / "receipt.json").lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        fail("PROBE_RECEIPT_UNSAFE")
    receipt = json.loads((directory / "receipt.json").read_bytes())
    if receipt != {"schema": 1, "id": job, "account": binding.account, "status": "PASS"}:
        fail("PROBE_RECEIPT_NOT_BOUND")
    if Probe(DirectRead(binding), job).namespace() is not None:
        fail("PROBE_NAMESPACE_REAPPEARED")


class ImportRemote(DirectRead):
    """Fixed-account adapter; cooperative lease is held by execute().

    External writers MUST separately be excluded by the operator. Rclone's
    skip/immutable flags are not distributed conditional writes.
    """
    def __init__(self, binding, job, approved, exclusive):
        super().__init__(binding)
        self.job = job
        self.approved = approved
        if exclusive is not True:
            fail("EXTERNAL_WRITER_EXCLUSION_REQUIRED")
        self.allowed = {}
        for dest in approved:
            stage = staging_path(dest,approved[dest][0])
            self.allowed[stage] = dest

    def verify_binding(self, mount):
        if mount != self.binding.mount:
            fail("PLAN_MOUNT_MISMATCH")
        qualified(self.binding, self.job)

    def digest(self, relative):
        if relative not in self.approved and relative not in self.allowed:
            fail("IMPORT_PATH_DENIED")
        import hashlib
        h, size = hashlib.sha256(), 0
        # The staging namespace is private and can be read only by this
        # adapter for a plan-derived path; regular reader rejects dot paths.
        self.binding.check()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LC_ALL": "C", "TZ": "UTC"}
        child = subprocess.Popen(self.args("cat", self.path(relative)),
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, pass_fds=lease_fds())
        try:
            for chunk in iter(lambda: child.stdout.read(1024*1024), b""):
                size += len(chunk)
                h.update(chunk)
            if child.wait(timeout=90):
                raise OSError("DIRECT_CAT_FAILED")
            self.binding.check()
            return size, h.hexdigest()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()

    def upload(self, snapshot, staging):
        if staging not in self.allowed:
            fail("IMPORT_PATH_DENIED")
        require_stable_mount(self.binding)
        self.command("copyto", snapshot, self.path(staging), "--ignore-existing", "--immutable")

    def promote(self, staging, destination):
        if self.allowed.get(staging) != destination:
            fail("IMPORT_PATH_DENIED")
        require_stable_mount(self.binding)
        self.command("moveto", self.path(staging), self.path(destination),
                     "--ignore-existing", "--immutable")


def direct_scan(remote):
    with phase("direct_inventory"):
        return _direct_scan(remote)

def _direct_scan(remote):
    paths, metadata, seen = [], {}, set()
    for root in sorted(nav.ROOTS):
        entries = json.loads(remote.run("lsjson", remote.path(root), "-R", "--files-only",
                                        "--no-mimetype", "--max-depth", "24"))
        if not isinstance(entries, list):
            fail("REMOTE_LIST_INVALID")
        for entry in entries:
            if (not isinstance(entry, dict) or type(entry.get("Size")) is not int
                    or entry.get("IsDir") is not False or not isinstance(entry.get("Path"), str)):
                fail("REMOTE_LIST_INVALID")
            path = root + "/" + entry["Path"]
            size = entry["Size"]
            if not visible(path, size):
                continue
            if path.casefold() in seen:
                fail("REMOTE_CASE_COLLISION")
            seen.add(path.casefold())
            paths.append(path)
            metadata[path] = (size, entry.get("ModTime"))
            if len(paths) > nav.MAX_ENTRIES * 2:
                fail("REMOTE_LIST_BUDGET")
    # Only ordinary launch resources contribute to the resolver revisions.
    # Native content and BIOS are not ROM identities; their timestamps must
    # not block a catalogue-only seal. Keep the existing path/collision budget.
    versions = {}
    for path, _, _, _ in nav.choices(paths):
        size, modified = metadata[path]
        if not isinstance(modified, str):
            fail("DIRECT_TIMESTAMP_UNVERIFIED")
        versions[path] = c.digest(c.encode([path, size, timestamp(modified)]))
    return nav.index(paths, versions=versions, resolver=True)


def direct_revision(remote, path, *, with_identity=False):
    """Reuse the direct source's strict name, size and timestamp binding."""
    from gaming_ubuntu_download import Source
    with phase("selected_remote_revision"):
        identity=Source(remote).identity(path)
    rev=c.digest(c.encode([path,identity[2],identity[4]]))
    return (rev,identity) if with_identity else rev


def editorial_mapping(lib):
    if lib.stage:
        return c.decode(read_handoff(lib.stage,"mapping.json",32*1024**2))
    return {"library":nav.LIBRARY,"generation":lib.manifest["generation"],"games":{
        p:{"gc_id":g,"resource_revision":lib.games[g]["resource_revision"]} for g,p in lib.resolver.items()}}


def editorial_snapshot(lib):
    # A local, verified view: never infer a new inventory from editorial edits.
    return {"schema":nav.VERSION,"library":nav.LIBRARY,"games":{
        gid:{**lib.games[gid],"relative_path":path,"images":dict(lib.games[gid]["images"])}
        for gid,path in lib.resolver.items()}}


def build_editorial_candidate(lib, public, output, batches):
    """No global network scan for editorial-only changes. Callers fence targets.
    Catalogue preparation/seal/publication still audit the full live inventory.
    """
    if not batches:
        fail("EDITORIAL_CANDIDATE_REQUIRED")
    with phase("editorial_candidate"):
        return build_candidate(lib.baseline,public,lambda:editorial_snapshot(lib),output,batches,
                               previous_stage=lib.stage,editorial_only=True)


def identities(data):
    return {gid: (row["relative_path"], row["resource_revision"])
            for gid, row in data["games"].items()}


def build_candidate(baseline, public, scanner, output, batches=(), *, key_directory=None, previous_stage=None, editorial_only=False):
    if editorial_only and (key_directory is not None or not batches):
        fail("EDITORIAL_ONLY_INVALID")
    old, previous, resolver = validate_baseline(baseline, public)
    live = scanner()
    before = identities(live)
    # Keep presentation data of unchanged resources. A new inventory must never
    # reset already published metadata (or a reviewed local candidate).
    prior_view = None
    if previous_stage is not None:
        from gaming_manager_desktop_model import Library
        prior_view = Library.load_verified(baseline, public, previous_stage)
    delta = reconcile(ordinary_index(previous), resolver, live)
    if delta["missing"]:
        fail("MISSING_GAMES_REQUIRE_REVIEW")
    if prior_view and not prior_view.resolver.keys() <= live["games"].keys():
        fail("PREVIOUS_CANDIDATE_MISSING_GAMES")
    if prior_view and before == {gid:(path,prior_view.games[gid]["resource_revision"]) for gid,path in prior_view.resolver.items()}:
        mapping_raw=read_handoff(prior_view.stage,"mapping.json",32*1024**2)
        mapping_generation=c.decode(mapping_raw)["generation"]
    else:
        raw_inventory, _ = nav.split_index(live)
        mapping_generation=c.digest(c.encode(raw_inventory))
        mapping_raw=c.encode({"library":nav.LIBRARY,"generation":mapping_generation,
                     "games":{p:{"gc_id":gid,"resource_revision":rev} for gid,(p,rev) in before.items()}})
    prior_games = prior_view.games if prior_view else previous["games"]
    for gid, row in live["games"].items():
        prior = prior_games.get(gid)
        if prior and prior.get("resource_revision") == row.get("resource_revision"):
            for key in nav.EDITORIAL | {"title","description","images"}:
                if key in prior:
                    row[key] = prior[key]
                elif key in nav.EDITORIAL:
                    row.pop(key,None)
    indexed, _ = nav.split_index(live)
    output.mkdir(mode=0o700, exist_ok=False)
    write_file(output, "mapping.json", mapping_raw)
    media = StageMedia(baseline, output)
    counts, seen = Counter(), set()
    with tempfile.TemporaryDirectory(dir=output) as temp:
        inbox = Path(temp) / "inbox"
        inbox.mkdir(mode=0o700)
        (inbox / "generations").mkdir(mode=0o700)
        for directory in batches:
            directory = Path(directory)
            sha = directory.name
            if not c.SHA.fullmatch(sha) or not directory.is_dir() or directory.is_symlink():
                fail("BATCH_PATH_INVALID")
            # No symlink following; Batch.load/read_local rejects such data.
            for path in directory.rglob("*"):
                if path.is_symlink() or not (path.is_dir() or path.is_file()):
                    fail("BATCH_UNSAFE_ENTRY")
            dest = inbox / "generations" / sha
            if dest.exists():
                fail("BATCH_DUPLICATE")
            shutil.copytree(directory, dest, symlinks=True)
            marker = inbox / ed.READY
            write_file(inbox, ed.READY, c.encode({"schema": 2, "sha256": sha}))
            marker.chmod(0o600)
            batch = ed.Batch.load(inbox)
            if batch is None or batch.digest != sha or seen.intersection(batch.document["games"]):
                fail("BATCH_IDENTITY_CONFLICT")
            result = batch.merge(live, {old["generation"], mapping_generation}, media)
            if set(result.values()) - {"APPLIED", "UNCHANGED"}:
                fail("BATCH_STALE_OR_INVALID")
            seen.update(result)
            counts.update(result.values())
            marker.unlink()
            shutil.rmtree(dest)
    if identities(live) != before or identities(scanner()) != before:
        fail("RESOURCE_CHANGED")
    indexed, paths = nav.split_index(live)
    indexed["games"].update(native_rows({"games":prior_view.games} if prior_view else previous))
    raw = c.encode(indexed)
    generation = c.digest(raw)
    candidate = dict(old, generation=generation, bytes=len(raw),
                     revision=old["revision"] + int(generation != old["generation"]))
    nav.validate_index(raw)
    resolved = preview_resolver(candidate, indexed, nav.resolver_object(candidate, paths), previous)
    if prior_view:
        from lib import gaming_media_store
        wanted = gaming_media_store.descriptors(indexed)
        missing = {digest: image for digest,image in wanted.items()
                   if digest not in media.objects and c.media_path(image) not in baseline.paths}
        media.put_media_grouped(missing,
            lambda image: c.check_media(read_handoff(prior_view.stage,c.media_path(image),c.MEDIA_LIMIT),image),
            lambda: None)
    with phase("catalog_media"):
        media.verify_all(indexed, inherited=previous if editorial_only else None)
    write_file(output, nav.object_path(candidate), raw)
    write_file(output, nav.resolver_path(candidate), c.encode(resolved))
    write_file(output, "candidate.json", c.encode(candidate))
    if key_directory is not None and candidate != old:
        # Navigation signing uses exactly the existing pinned authority.
        binding = nav.sign_binding(candidate, resolved, key_directory, public_key=public)
        nav.authenticate_binding(candidate, resolved, binding, public_key=public)
        if identities(scanner()) != before:
            fail("RESOURCE_CHANGED")
        for path, payload in carried_native(baseline, old, previous, candidate, indexed, resolved,
                                            binding, key_directory, public).items():
            write_file(output, path, payload)
        write_file(output, nav.binding_path(candidate), c.encode(binding))
        write_file(output, nav.MANIFEST, c.encode(candidate))
    result = {"baseline": old, "candidate": candidate, "counts": {k: len(v) for k,v in delta.items()},
              "editorial": dict(counts), "new_media": len(media.objects)-len(media.reused),
              "signed": key_directory is not None and candidate != old, "published": False}
    write_file(output, "report.json", c.encode(result))
    return result


def scraper_preview(planner, database, mapping, output):
    """Actual Skyscraper planner, on a consistent SQLite copy; never scrape."""
    output.mkdir(mode=0o700, exist_ok=False)
    copy = output / "editorial.sqlite3"
    with closing(sqlite3.connect(database.resolve(strict=True).as_uri()+"?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(copy)) as dst, dst:
            src.backup(dst)
    result = subprocess.run([sys.executable, str(planner), "--mapping", str(mapping),
                             "--database", str(copy)], capture_output=True, check=True, timeout=120)
    with closing(sqlite3.connect(copy)) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            fail("SQLITE_INTEGRITY")
        counts = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
    return {"counts": counts, "database_copy": str(copy), "scraper_requests": 0}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--platform")
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("import")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--probe", required=True)
    p.add_argument("--authorize-import", action="store_true")
    p.add_argument("--confirm-exclusive-account-writer", action="store_true")
    for name in ("catalog", "manifest"):
        p = sub.add_parser(name)
        for key in ("dist", "public-key", "output"):
            p.add_argument("--"+key, type=Path, required=True)
        p.add_argument("--ref", required=True)
        if name == "catalog":
            p.add_argument("--batch", action="append", type=Path, default=[])
            p.add_argument("--previous-stage", type=Path)
            p.add_argument("--preview-rw", action="store_true", help="Unsigned read-only preview; never authorizes imports")
            p.add_argument("--key-directory", type=Path)
            p.add_argument("--authorize-sign", action="store_true")
        else:
            p.add_argument("--game", action="append", required=True)
            p.add_argument("--policy", type=Path, required=True)
            p.add_argument("--policy-sha256", required=True)
            p.add_argument("--signing-key", type=Path)
            p.add_argument("--authorize-sign", action="store_true")
    p = sub.add_parser("scraper-preview")
    for key in ("planner", "database", "mapping", "output"):
        p.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "scraper-preview":
            safe_output(args.output, (MOUNT,))
            result = scraper_preview(args.planner, args.database, args.mapping, args.output)
        elif args.action == "manifest":
            from gaming_ubuntu_download import run
            result = run(args)
        else:
            binding = discover()
            private_dir(STATE)
            if args.action == "import":
                from gaming_import_transfer import validate, SHA
                if not SHA.fullmatch(args.sha256):
                    fail("PLAN_SHA_INVALID")
                if args.plan.stat().st_size > 64*1024**2:
                    fail("PLAN_TOO_LARGE")
                doc = c.decode(args.plan.read_bytes())
                validate(doc)
                if not args.authorize_import:
                    fail("EXACT_PLAN_APPROVAL_REQUIRED")
                remote = ImportRemote(binding, args.probe,
                    {row["destination"]: (args.sha256,) for row in doc["files"]},
                    args.confirm_exclusive_account_writer)
                result = execute(doc, args.sha256, STATE, remote, authorized=True)
            else:
                safe_output(args.output, (binding.mount, args.source) if args.action == "plan"
                            else (binding.mount, args.dist, *([args.previous_stage] if args.previous_stage else [])))
                with lock(STATE):
                    if args.action == "plan":
                        from gaming_import_archives import prepare
                        result = prepare(args.source, binding.mount, args.platform, args.output)
                        binding.check()
                        record(args.output, result, "plan.json")
                        result = {"sha256": fingerprint(result), "counts": dict(Counter(
                            r["state"] for r in result["files"]))}
                    else:
                        require_stable_mount(binding)
                        if args.preview_rw:
                            if args.authorize_sign or args.key_directory:
                                fail("RW_PREVIEW_CANNOT_SIGN")
                            from gaming_remote_qualification import preflight
                            pre = preflight(binding)
                            if not pre["inventory_match"] or pre["cache_observation"] not in (
                                    "NO_DIRTY_METADATA_OBSERVED", "OFF_NO_DISK_CACHE"):
                                fail("RW_PREVIEW_PREFLIGHT_BLOCKED")
                        if bool(args.key_directory) != args.authorize_sign:
                            fail("SIGNING_APPROVAL_REQUIRED")
                        if args.key_directory:
                            keydir = canonical_root(args.key_directory)
                            private_dir(keydir)
                            for root in (binding.mount, args.dist, args.output, Path(__file__).parents[1]):
                                if keydir.is_relative_to(Path(root).resolve()):
                                    fail("KEY_OUTSIDE_ARTIFACT_AND_REPOSITORY")
                        result = build_candidate(GitBaseline(args.dist, args.ref),
                            pinned_public(args.public_key),
                            lambda: direct_scan(DirectRead(binding)), args.output, args.batch,
                            key_directory=args.key_directory, previous_stage=args.previous_stage)
                        require_stable_mount(binding)
        print(json.dumps(result, indent=2))
    except Exception as exc:
        from gaming_manager_diagnostics import report
        report(args.action, exc)
        raise SystemExit(2) from None
    finally:
        print("PUBLICATION=NO; MASTER_MODIFIED=NO; EMUELEC_MODIFIED=NO")


if __name__ == "__main__":
    main()
