"""G6: sign a local revision-17 navigation candidate from the signed G5 tree.

No payload reads, mount changes, workspace activation or publication.
"""
import argparse
import os
from pathlib import Path
import tempfile

from lib import gaming_catalog as c, gaming_navigation as nav
from lib import gaming_native_catalog as nc, native_port_manifest as native
from lib import gaming_native_navigation as nn
from gaming_native_release import key_check
from gaming_ubuntu_stage import GitBaseline, validate_baseline, write_file
from gaming_manager_publish import git, changed, check_origin, remote_head
from gaming_manager import safe_output
from gaming_import_transfer import private_dir, record, lock
from gaming_remote_qualification import MOUNT, STATE

BASE = "c26a08fcf1329f52375310d9553d97ad077ce2af"
GENERATION = "b8f8ca66f1d94322c60a318390949cb9efd14a66537b4d79be580f9944b21168"


def prepare(base, public, key, output, *, expected_count, expected_generation, guard=lambda: None):
    old, index, resolver = validate_baseline(base, public)
    native.require(old["revision"] == 16 and old["generation"] == expected_generation
                   and len(index["games"]) == expected_count, "G6_BASELINE")
    port = nc.authenticate(c.fetch(base, nc.object_path(old), nc.LIMIT), old, public)["port"]
    gid = nn.game_id(old["library"], port["port_id"], port["variant"])
    native.require(gid not in index["games"] and not any(nn.is_native(v) for v in index["games"].values()),
                   "G6_NATIVE_ALREADY_PRESENT")
    new_index = dict(index, games=dict(index["games"], **{gid: nn.row(port)}))
    raw = c.encode(new_index)
    new = nav.manifest(c.encode(dict(old, revision=old["revision"]+1, bytes=len(raw), generation=c.digest(raw))))
    new_resolver = nav.resolver_object(new, dict(resolver["paths"]))
    native.require(nav.validate_index(raw) == new_index, "G6_INDEX")
    guard()
    key = key_check(key, public, (base.repo, output, MOUNT, Path.home()/"GitHub"))
    binding = nav.sign_binding(new, new_resolver, key.parent, public_key=public)
    sidecar = nc.sign(new, port, key, public)
    objects = {nav.MANIFEST:c.encode(new), nav.object_path(new):raw,
               nav.resolver_path(new):c.encode(new_resolver), nav.binding_path(new):c.encode(binding),
               nc.object_path(new):sidecar}
    native.require(all(base.read(p, nav.LIMIT) is None for p in objects if p != nav.MANIFEST),
                   "G6_IMMUTABLE_CONFLICT")
    output = safe_output(output, (base.repo, MOUNT, key.parent))
    private_dir(output)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE":str(Path(tmp)/"index")}
        git(base.repo, "read-tree", base.ref, extra_env=env)
        entries = bytearray()
        for path, data in sorted(objects.items()):
            oid = git(base.repo,"hash-object","-w","--stdin",input=data,extra_env=env).strip()
            entries+=b"100644 "+oid+b"\t"+path.encode()+b"\0"
        git(base.repo,"update-index","-z","--index-info",input=bytes(entries),extra_env=env)
        tree=git(base.repo,"write-tree",extra_env=env).decode().strip()
        candidate=git(base.repo,"commit-tree",tree,"-p",base.ref,"-m",
                      "R26: signed native navigation candidate (HOLD)",extra_env=env).decode().strip()
    native.require(changed(base.repo,base.ref,candidate)=={p:"M" if p==nav.MANIFEST else "A" for p in objects},
                   "G6_DIFF")
    receiver=GitBaseline(base.repo,candidate)
    actual=nn.verify(receiver,public)
    native.require(actual==(new,new_index,new_resolver,port,sidecar), "G6_READBACK")
    native.require(all(receiver.read(p,nav.LIMIT)==data for p,data in objects.items()), "G6_OBJECT_READBACK")
    guard()
    for path,data in objects.items():
        write_file(output,path,data)
    report={"schema":"gaming-native-navigation-candidate/1","parent":base.ref,
            "commit":candidate,"navigation":new,"game":gid,
            "local":nn.local_id(port["port_id"],port["variant"]),
            "games_preserved":len(index["games"]),"games_total":len(new_index["games"]),
            "port_revision":port["revision"],"manifest_digest":native.sha(sidecar),
            "signed":True,"published":False,"launch":False,"download":False,
            "legacy_activation":"HOLD"}
    git(base.repo,"update-ref","refs/masqelec/gaming-candidates/"+candidate,candidate)
    record(output,report,"report.json")
    return report


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("dist","public-key","signing-key","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--authorize-sign",action="store_true",required=True)
    args=parser.parse_args()
    check_origin(args.dist)
    public=args.public_key.read_bytes()
    native.public_check(public)
    private_dir(STATE)
    with lock(STATE):
        def guard():
            native.require(remote_head(args.dist)==BASE,"G6_REMOTE_CHANGED")
        guard()
        report=prepare(GitBaseline(args.dist,BASE),public,args.signing_key,args.output,
                       expected_count=3489,expected_generation=GENERATION,guard=guard)
    print(c.encode(report).decode())
    print("G6_SIGNED_CANDIDATE=PASS; PUBLICATION=NO; NATIVE_RUNTIME=HOLD")


if __name__=="__main__":
    main()
