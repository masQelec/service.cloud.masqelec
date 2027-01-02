"""R26 first Ubuntu producer cut: prepare/verify the pinned revision 16 locally.

No push, token, key transfer, ROM payload read or write to OneDrive.
Signing is a separate explicitly authorized local action.
This command admits only the previously audited R26 migration cut.
Future producer cycles need separately confirmed inventory transitions.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_editorial as ed
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import gaming_github as github, gaming_media_store
from lib.gaming_catalog_runtime import read_handoff
from lib.rclone_two_mount_journal import _private_dir
from r26n14a2_import_lab import BATCHES, SUMMARY_SHA, GENERATION, require

REF = "a03f8048529df7ecb44c88a23c1fc22c50222ae0"
CANDIDATE = "9eb1c5382ab5166160bfa21807a5a86f772afaa011c055fc5453aa5470daf3b5"
CANDIDATE_BYTES = 4791635
BASE_GAMES = 3489
EDITORIAL_GAMES = 3435
MEDIA_OBJECTS = 9722
MEDIA_BYTES = 449373203


class GitBaseline:
    """Pinned Git objects, no checkout and no ref mutation."""
    def __init__(self, repo, ref):
        require(len(ref) == 40 and all(x in "0123456789abcdef" for x in ref),
                "BASELINE_REF")
        self.repo, self.ref = repo, ref
        require(self.git("rev-parse", ref + "^{commit}").decode().strip() == ref, "BASELINE_COMMIT")
        self.paths = {}
        for record in self.git("ls-tree", "-r", "-z", ref, "--", "gaming").split(b"\0"):
            if not record:
                continue
            meta, path = record.split(b"\t", 1)
            mode, kind, oid = meta.decode().split()
            self.paths[path.decode()] = (mode, kind, oid)


    def git(self, *args, **kwargs):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL, timeout=120, **kwargs)

    def read(self, path, maximum):
        require(github.CONTENT_PATH.fullmatch(path), "BASELINE_PATH")
        if path not in self.paths:
            return None
        mode, kind, oid = self.paths[path]
        require(mode == "100644" and kind == "blob", "BASELINE_FILE_MODE")
        size = int(self.git("cat-file", "-s", oid))
        require(0 < size <= maximum, "BASELINE_SIZE")
        raw = self.git("cat-file", "blob", oid)
        require(len(raw) == size, "BASELINE_READ")
        return raw

    def verify_media(self, descriptors):
        """Check immutable blobs with bounded Git batches, not 2 processes/image.
        Object IDs come only from the pinned tree. Size check precedes payload.
        """
        from gaming_manager_timing import phase
        def chunk(items):
            query=b"".join(oid.encode()+b"\n" for oid,image in items)
            head=self.git("cat-file","--batch-check",input=query).splitlines()
            expected=[f'{oid} blob {image["bytes"]}'.encode() for oid,image in items]
            require(head==expected,"BASELINE_MEDIA_SIZE_OR_TYPE")
            payload=self.git("cat-file","--batch",input=query)
            offset=0
            for line,(_,image) in zip(expected,items):
                prefix=line+b"\n"
                require(payload[offset:offset+len(prefix)]==prefix,"BASELINE_MEDIA_HEADER")
                offset+=len(prefix)
                end=offset+image["bytes"]
                require(payload[end:end+1]==b"\n","BASELINE_MEDIA_READ")
                c.check_media(payload[offset:end],image)
                offset=end+1
            require(offset==len(payload),"BASELINE_MEDIA_TRAILING")
        with phase("git_media_verify"):
            items=[]; total=0
            for image in descriptors:
                path=c.media_path(image)
                require(path in self.paths,"BASELINE_MEDIA_MISSING")
                mode,kind,oid=self.paths[path]
                require(mode=="100644" and kind=="blob" and 0<image["bytes"]<=c.MEDIA_LIMIT,"BASELINE_MEDIA_MODE")
                if items and (len(items)>=256 or total+image["bytes"]>32*1024**2):
                    chunk(items);items=[];total=0
                items.append((oid,image));total+=image["bytes"]
            if items: chunk(items)


def verify_media(transport, descriptors):
    if isinstance(transport,GitBaseline):
        transport.verify_media(descriptors)
    else:
        for image in descriptors:
            c.check_media(c.fetch(transport,c.media_path(image),c.MEDIA_LIMIT),image)


def validate_baseline(transport, public):
    m = nav.manifest(c.fetch(transport, nav.MANIFEST, 4096))
    indexed = nav.complete(transport, m)
    resolver = c.decode(c.fetch(transport, nav.resolver_path(m), nav.LIMIT))
    binding = c.decode(c.fetch(transport, nav.binding_path(m), 4096))
    if nav.has_native(indexed):
        nn.verify_parts(m, indexed, resolver, binding,
                        c.fetch(transport, nc.object_path(m), nc.LIMIT), public=public)
    else:
        nav.validate_resolver(m, indexed, resolver)
        nav.authenticate_binding(m, resolver, binding, public_key=public)
    return m, indexed, resolver


def native_rows(indexed):
    return {gid: row for gid, row in indexed["games"].items() if nn.is_native(row)}


def ordinary_index(indexed):
    return dict(indexed, games={gid: row for gid, row in indexed["games"].items()
                                if not nn.is_native(row)})


def preview_resolver(manifest, indexed, resolver, previous):
    """Unsigned candidate: inherit the authenticated native technical selection unchanged."""
    require(nn.technical_rows(indexed) == nn.technical_rows(previous), "NATIVE_SELECTION_CHANGED")
    return nav.validate_resolver(manifest, ordinary_index(indexed), resolver)


def native_port(transport, manifest, public):
    """An optional legacy sidecar is also generation-bound; never silently drop it."""
    raw = transport.read(nc.object_path(manifest), nc.LIMIT)
    return None if raw is None else nc.authenticate(raw, manifest, public)["port"]


def carried_native(baseline, old, previous, manifest, indexed, resolver, binding, keys, public):
    """Re-sign the same authenticated port for the new generation, not its payload."""
    preview_resolver(manifest, indexed, resolver, previous)
    port = native_port(baseline, old, public)
    if port is None:
        require(not nav.has_native(indexed), "NATIVE_CATALOG_MISSING")
        return {}
    raw = nc.sign(manifest, port, Path(keys) / "navigation-signing.pem", public)
    if nav.has_native(indexed):
        nn.verify_parts(manifest, indexed, resolver, binding, raw, public=public)
    return {nc.object_path(manifest): raw}


class StageMedia:
    """Deduplicate by validated media descriptor; never overwrite a Git object."""
    def __init__(self, baseline, root):
        self.baseline, self.root = baseline, root
        self.objects, self.reused = {}, set()

    def put_media_grouped(self, descriptors, loader, guard):
        for digest, image in sorted(descriptors.items()):
            guard()
            raw = c.check_media(loader(image), image)
            require(digest == image["sha256"], "MEDIA_ID")
            if digest in self.objects:
                require(self.objects[digest] == image, "MEDIA_CONFLICT")
                continue
            path = c.media_path(image)
            existing = self.baseline.read(path, c.MEDIA_LIMIT)
            if existing is not None:
                require(c.check_media(existing, image) == raw, "IMMUTABLE_MEDIA_CONFLICT")
                self.reused.add(digest)
            else:
                target = self.root / path
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with target.open("xb") as file:
                    file.write(raw)
            self.objects[digest] = dict(image)

    def verify_all(self, indexed, *, inherited=None):
        wanted = gaming_media_store.descriptors(indexed)
        trusted=gaming_media_store.descriptors(inherited) if inherited is not None else {}
        remaining=[]
        for digest, image in wanted.items():
            path = c.media_path(image)
            if digest in self.objects and digest not in self.reused:
                c.check_media(read_handoff(self.root,path,c.MEDIA_LIMIT),image)
            else:
                if trusted.get(digest)==image and self.baseline.paths.get(path,())[:2]==("100644","blob"):
                    continue
                remaining.append(image)
        verify_media(self.baseline,remaining)
        require(self.objects.keys() <= wanted.keys(), "UNREFERENCED_STAGE_MEDIA")


def write_file(root, name, raw):
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with target.open("xb") as stream:
        stream.write(raw)


def prepare(baseline, public, mount, base, output):
    old, prior, resolver = validate_baseline(baseline, public)
    require(old["generation"] == GENERATION and old["revision"] == 15, "BASELINE_GENERATION")
    require(mount.is_mount(), "MOUNT_REQUIRED")
    versions = {}
    data = nav.index(nav.walk_slot(mount, versions=versions), versions=versions, resolver=True)
    require(len(prior["games"]) == BASE_GAMES and prior["games"].keys() == data["games"].keys(), "INVENTORY")
    for gid, row in data["games"].items():
        previous = prior["games"][gid]
        require(row["resource_revision"] == previous["resource_revision"]
                and row["relative_path"] == resolver["paths"][gid], "RESOURCE_CHANGED")
        for key in ("title", "description", "images"):
            row[key] = previous[key]
        row.update(nav.editorial_fields(previous))
    raw = (base / "reports/r26n13e-consolidation.json").read_bytes()
    require(c.digest(raw) == SUMMARY_SHA, "SUMMARY")
    summary = c.decode(raw)
    require(summary["generation"] == GENERATION and
            tuple((x["sha256"], x["games"]) for x in summary["batches"]) == BATCHES, "BATCH_SET")
    source = Path(summary["output"])
    stage = StageMedia(baseline, output)
    counts, seen = Counter(), set()
    with tempfile.TemporaryDirectory(prefix="r26-stage-", dir=output) as tmp:
        inbox = Path(tmp) / "inbox"
        inbox.mkdir(mode=0o700)
        (inbox / "generations").mkdir(mode=0o700)
        for sha, count in BATCHES:
            src, target = source / sha, inbox / "generations" / sha
            require(src.is_dir() and not src.is_symlink(), "BATCH_DIRECTORY")
            shutil.copytree(src, target, symlinks=True)
            marker = inbox / ed.READY
            marker.write_bytes(c.encode({"schema": 2, "sha256": sha}))
            marker.chmod(0o600)
            batch = ed.Batch.load(inbox)
            require(batch is not None and batch.digest == sha
                    and batch.document["inventory_generation"] == GENERATION, "BATCH")
            ids = set(batch.document["games"])
            require(len(ids) == count and not seen.intersection(ids), "BATCH_IDS")
            states = batch.merge(data, {GENERATION}, stage)
            require(states.keys() == ids and set(states.values()) <= {"APPLIED", "UNCHANGED"}, "BATCH_STATES")
            counts.update(states.values())
            seen.update(ids)
            marker.unlink()
            shutil.rmtree(target)
            print("BATCH=" + sha + " PASS", flush=True)
    require(len(seen) == EDITORIAL_GAMES and len(stage.objects) == MEDIA_OBJECTS, "TOTALS")
    require(sum(x["bytes"] for x in stage.objects.values()) == MEDIA_BYTES, "MEDIA_BYTES")
    # Re-observe mount and inventory before freezing the proposed revision.
    versions2 = {}
    require(mount.is_mount(), "MOUNT_LOST")
    live = nav.index(nav.walk_slot(mount, versions=versions2), versions=versions2, resolver=True)
    require(live["games"].keys() == data["games"].keys()
            and all(row["relative_path"] == data["games"][gid]["relative_path"]
                    and row["resource_revision"] == data["games"][gid]["resource_revision"]
                    for gid, row in live["games"].items()), "INVENTORY_CHANGED_DURING_PREPARATION")
    indexed, paths = nav.split_index(data)
    raw = c.encode(indexed)
    candidate = dict(old, revision=16, generation=c.digest(raw), bytes=len(raw))
    require(candidate["generation"] == CANDIDATE and candidate["bytes"] == CANDIDATE_BYTES,
            "PREVIEW_CANDIDATE_CHANGED")
    nav.validate_index(raw)
    resolved = nav.validate_resolver(candidate, indexed, nav.resolver_object(candidate, paths))
    require(resolved["paths"] == resolver["paths"], "RESOLVER_CHANGED")
    stage.verify_all(indexed)
    write_file(output, nav.object_path(candidate), raw)
    write_file(output, nav.resolver_path(candidate), c.encode(resolved))
    # Do NOT create a publishable manifest or binding before the key cutover.
    write_file(output, "candidate.json", c.encode(candidate))
    report = {"schema": "r26-ubuntu-stage/1", "baseline_commit": baseline.ref,
              "candidate": candidate, "games": len(indexed["games"]),
              "editorial_games": len(seen), "states": dict(counts),
              "new_media": len(stage.objects) - len(stage.reused),
              "new_media_bytes": sum(x["bytes"] for digest, x in stage.objects.items()
                                     if digest not in stage.reused),
              "reused_media": len(stage.reused),
              "signed": False, "published": False}
    write_file(output, "stage-report.json", c.encode(report))
    return report


def verify(baseline, public, root):
    _private_dir(root)
    old, prior, resolver = validate_baseline(baseline, public)
    candidate = nav.manifest(read_handoff(root, "candidate.json", 4096))
    require(old["revision"] == 15 and old["generation"] == GENERATION and
            candidate == dict(old, revision=16, generation=CANDIDATE, bytes=CANDIDATE_BYTES), "CANDIDATE")
    raw = read_handoff(root, nav.object_path(candidate), nav.LIMIT)
    indexed = nav.validate_index(c.checked_bytes(raw, candidate["bytes"], candidate["generation"], nav.LIMIT))
    resolved = nav.validate_resolver(candidate, indexed, c.decode(read_handoff(root, nav.resolver_path(candidate), nav.LIMIT)))
    require(resolved["paths"] == resolver["paths"], "RESOLVER_CHANGED")
    require(indexed["games"].keys() == prior["games"].keys() and
            all(row["resource_revision"] == prior["games"][gid]["resource_revision"]
                for gid, row in indexed["games"].items()), "RESOURCE_CHANGED")
    allowed = {"candidate.json", "stage-report.json", nav.object_path(candidate), nav.resolver_path(candidate)}
    new, reused, size = 0, 0, 0
    for digest, image in gaming_media_store.descriptors(indexed).items():
        path = c.media_path(image)
        if path in baseline.paths:
            c.check_media(c.fetch(baseline, path, c.MEDIA_LIMIT), image)
            reused += 1
        else:
            c.check_media(read_handoff(root, path, c.MEDIA_LIMIT), image)
            allowed.add(path)
            new += 1
            size += image["bytes"]
    actual = set()
    for path in root.rglob("*"):
        info = path.lstat()
        require(not path.is_symlink() and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)), "STAGE_FILE_TYPE")
        if stat.S_ISREG(info.st_mode):
            require(info.st_nlink == 1, "STAGE_HARDLINK")
            actual.add(path.relative_to(root).as_posix())
    require(actual == allowed, "STAGE_UNEXPECTED_FILES")
    report = c.decode(read_handoff(root, "stage-report.json", 4096))
    require(report["baseline_commit"] == baseline.ref and report["candidate"] == candidate
            and report["new_media"] == new and report["new_media_bytes"] == size
            and report["schema"] == "r26-ubuntu-stage/1"
            and report["games"] == BASE_GAMES and report["editorial_games"] == EDITORIAL_GAMES
            and set(report["states"]) <= {"APPLIED", "UNCHANGED"}
            and sum(report["states"].values()) == EDITORIAL_GAMES
            and report["reused_media"] + new == MEDIA_OBJECTS
            and report["signed"] is False and report["published"] is False, "STAGE_REPORT")
    return {"candidate": candidate, "new_media": new, "new_media_bytes": size,
            "existing_references": reused, "files_verified": len(actual), "signed": False, "published": False}


def seal(baseline, public, stage_root, key_directory, output):
    """Prepare a separate signed manifest/binding; no keys enter the stage."""
    stats = verify(baseline, public, stage_root)
    _private_dir(key_directory)
    require(not key_directory.resolve().is_relative_to(stage_root.resolve())
            and not key_directory.resolve().is_relative_to(baseline.repo.resolve()),
            "KEY_OUTSIDE_ARTIFACT_AND_REPOSITORY")
    m = stats["candidate"]
    resolver = c.decode(read_handoff(stage_root, nav.resolver_path(m), nav.LIMIT))
    binding = nav.sign_binding(m, resolver, key_directory, public_key=public)
    output.mkdir(mode=0o700)
    write_file(output, nav.binding_path(m), c.encode(binding))
    write_file(output, nav.MANIFEST, c.encode(m))
    return {"candidate": m, "signature": "PASS", "published": False}


def local_commit(baseline, public, stage_root, sealed_root):
    """Create one local Git commit with a temporary index, without ref updates.

    The old tree is inherited verbatim. Only new immutable objects and the
    signed navigation manifest are added; historic objects are not deleted.
    """
    stats = verify(baseline, public, stage_root)
    m = stats["candidate"]
    _private_dir(sealed_root)
    expected = {nav.MANIFEST, nav.binding_path(m)}
    files = set()
    for path in sealed_root.rglob("*"):
        info = path.lstat()
        require(not path.is_symlink() and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)), "SEALED_FILE_TYPE")
        if stat.S_ISREG(info.st_mode):
            require(info.st_nlink == 1, "SEALED_HARDLINK")
            files.add(path.relative_to(sealed_root).as_posix())
    require(files == expected, "SEALED_FILES")
    require(nav.manifest(read_handoff(sealed_root, nav.MANIFEST, 4096)) == m, "SEALED_MANIFEST")
    resolver = c.decode(read_handoff(stage_root, nav.resolver_path(m), nav.LIMIT))
    nav.authenticate_binding(m, resolver,
                             c.decode(read_handoff(sealed_root, nav.binding_path(m), 4096)),
                             public_key=public)
    data = nav.validate_index(read_handoff(stage_root, nav.object_path(m), nav.LIMIT))
    payloads = {nav.object_path(m): (stage_root, nav.LIMIT),
                nav.resolver_path(m): (stage_root, nav.LIMIT),
                nav.binding_path(m): (sealed_root, 4096),
                nav.MANIFEST: (sealed_root, 4096)}
    descriptors = gaming_media_store.descriptors(data)
    for image in descriptors.values():
        path = c.media_path(image)
        if path not in baseline.paths:
            payloads[path] = (stage_root, c.MEDIA_LIMIT)
    require(set(payloads) & baseline.paths.keys() <= {nav.MANIFEST}, "IMMUTABLE_OBJECT_EXISTS")
    # Read each payload again in the private stage, hash it into the object
    # database, and form an index from the exact pinned parent.
    with tempfile.TemporaryDirectory(prefix="r26-git-index-") as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        def git(*args, input=None):
            return subprocess.check_output(["git", "-C", str(baseline.repo), *args],
                                           input=input, env=env, timeout=180)
        git("read-tree", baseline.ref)
        entries = bytearray()
        for path, (root, maximum) in sorted(payloads.items()):
            raw = read_handoff(root, path, maximum)
            if path == nav.MANIFEST:
                require(nav.manifest(raw) == m, "MANIFEST_CHANGED")
            elif path == nav.object_path(m):
                c.checked_bytes(raw, m["bytes"], m["generation"], nav.LIMIT)
            elif path == nav.resolver_path(m):
                require(c.decode(raw) == resolver, "RESOLVER_CHANGED")
            elif path == nav.binding_path(m):
                nav.authenticate_binding(m, resolver, c.decode(raw), public_key=public)
            else:
                c.check_media(raw, descriptors[path.rsplit("/", 1)[1]])
            oid = git("hash-object", "-w", "--stdin", input=raw).strip()
            entries.extend(b"100644 " + oid + b"\t" + path.encode() + b"\0")
        git("update-index", "-z", "--index-info", input=bytes(entries))
        tree = git("write-tree").decode().strip()
        commit = git("commit-tree", tree, "-p", baseline.ref, "-m",
                     "Gaming navigation revision 16: Ubuntu editorial cut").decode().strip()
        changes = git("diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
                      baseline.ref, commit).split(b"\0")
        require(set(x.decode() for x in changes if x) == payloads.keys(), "COMMIT_CHANGED_PATHS")
        require(git("rev-parse", commit + "^").decode().strip() == baseline.ref, "COMMIT_PARENT")
    return {"commit": commit, "parent": baseline.ref, "files_changed": len(payloads),
            "candidate": m, "local_commit": True, "published": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "verify", "seal", "local-commit"))
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--mount", type=Path)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--key-directory", type=Path)
    parser.add_argument("--sealed-dir", type=Path)
    parser.add_argument("--authorize-local-signing", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    baseline = GitBaseline(args.dist, REF)
    public = args.public_key.read_bytes()
    require(c.digest(public) == nav.r48.KEY_SHA256, "PUBLIC_KEY_PIN")
    if args.action == "prepare":
        require(args.mount and args.base, "MOUNT_AND_BASE_REQUIRED")
        # A fresh directory only; a failed preparation stays visibly incomplete.
        target = args.stage.resolve()
        require(not target.is_relative_to(args.mount.resolve())
                and not target.is_relative_to(args.dist.resolve())
                and not target.is_relative_to(args.base.resolve()), "STAGE_OUTSIDE_INPUTS")
        args.stage.mkdir(mode=0o700)
        prepare(baseline, public, args.mount, args.base, args.stage)
    if args.action == "seal":
        require(args.authorize_local_signing and args.key_directory and args.sealed_dir, "SIGNING_NOT_AUTHORIZED")
        target = args.sealed_dir.resolve()
        require(not target.is_relative_to(args.stage.resolve())
                and not target.is_relative_to(args.dist.resolve())
                and not target.is_relative_to(args.key_directory.resolve()), "SEAL_OUTSIDE_INPUTS")
        result = seal(baseline, public, args.stage, args.key_directory, args.sealed_dir)
    elif args.action == "local-commit":
        require(args.sealed_dir, "SEALED_DIRECTORY_REQUIRED")
        result = local_commit(baseline, public, args.stage, args.sealed_dir)
    else:
        result = verify(baseline, public, args.stage)
    print(json.dumps(result, indent=2))
    print("R26N16E3_" + args.action.upper().replace("-", "_") + "=PASS")
    print("PUBLICATION=NO; KEY_TRANSFER=NO; MASTER_MODIFIED=NO")


if __name__ == "__main__":
    main()
