"""Publish a verified catalog and signed manifests as one fast-forward Git commit."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from lib import gaming_catalog as c, gaming_navigation as nav, gaming_media_store
from lib import gaming_download_manifest as m, gaming_direct_policy as policy
from lib.gaming_catalog_runtime import read_handoff
from gaming_ubuntu_stage import GitBaseline, validate_baseline, native_rows, native_port, verify_media
from lib import gaming_native_catalog as nc, gaming_native_navigation as nn
from gaming_ubuntu_download import pinned_public, verified_policy, manifest_path, Source
from gaming_manager_batch import live_matches
from gaming_manager import direct_scan, identities, require_stable_mount, safe_output
from gaming_remote_qualification import STATE, discover, DirectRead
from gaming_import_transfer import private_dir, lock, record
from gaming_manager_timing import phase

BRANCH = "refs/heads/lab/gaming-catalog-v2"
ORIGINS = {"git@github.com:masQelec/cloud.masqelec.git",
           "git@github.com:masQelec/cloud.masqelec",
           "https://github.com/masQelec/cloud.masqelec.git",
           "https://github.com/masQelec/cloud.masqelec",
           "ssh://git@github.com/masQelec/cloud.masqelec.git"}
SHA = re.compile("[0-9a-f]{40}")

# Reviewed Cloud ACK registry. An entry authorizes exactly one signed child,
# never a later generation. Compatibility of the live fleet is an independent
# operator attestation, not inferred from the MASTER deployment.
NATIVE_EDITORIAL_ACKS = frozenset({
    ("c2af9a88c2275902a1eae480d5dcf3a421dfb612",
     "41c2b592a81813ba386b1abee46a0847f191108d",
     "092ee904d21b9cfed435fe3a91b7ec9f72dbef3e60e925d8f5e221da4af3b69c", 19),
})


def native_editorial_scope(candidate, parent, generation, revision):
    return (candidate, parent, generation, revision) in NATIVE_EDITORIAL_ACKS


def require_native_editorial_ack(candidate, parent, manifest, compatible, batch_dir):
    m.require(native_editorial_scope(candidate,parent,manifest["generation"],manifest["revision"]),
              "NATIVE_EDITORIAL_PUBLICATION_HOLD")
    m.require(compatible is True,"ACTIVE_CONSUMERS_COMPATIBILITY_REQUIRED")
    m.require(batch_dir is None,"NATIVE_EDITORIAL_EXACT_CANDIDATE_REQUIRED")



def git(repo,*args,**kwargs):
    env=dict(os.environ,GIT_TERMINAL_PROMPT="0",**kwargs.pop("extra_env",{}))
    # No credential prompts or raw stderr in task logs.
    return subprocess.check_output(["git","-C",str(repo),*args],env=env,stderr=subprocess.DEVNULL,timeout=1800,**kwargs)


def remote_head(repo):
    raw=git(repo,"ls-remote","--exit-code","origin",BRANCH).decode().splitlines()
    m.require(len(raw)==1,"REMOTE_BRANCH_MISSING")
    oid,ref=raw[0].split("\t")
    m.require(SHA.fullmatch(oid) and ref==BRANCH,"REMOTE_REF_INVALID")
    return oid


def check_origin(repo):
    for args in (("remote","get-url","--all","origin"),("remote","get-url","--push","--all","origin")):
        values=git(repo,*args).decode().splitlines()
        m.require(len(values)==1 and values[0] in ORIGINS,"DISTRIBUTION_ORIGIN_INVALID")


def changed(repo,old,new):
    raw=git(repo,"diff-tree","--no-commit-id","-r","--name-status","-z","--no-renames",old,new)
    items=raw.decode().split("\0")[:-1]
    m.require(len(items)%2==0,"DIFF_INVALID")
    return dict(zip(items[1::2],items[::2]))


def prepare_commit(repo, parent, candidate, public, rules, source, scanner, output, batch_dir=None, *, compatible_active_consumers=False, review_only=False):
    """Validate all objects and closures before constructing a single child of parent."""
    base=GitBaseline(repo,parent)
    signed=GitBaseline(repo,candidate)
    old,previous,prevresolver=validate_baseline(base,public)
    new,index,resolver=validate_baseline(signed,public)
    m.require(new["revision"]==old["revision"]+int(new["generation"]!=old["generation"]),"REVISION_INVALID")
    m.require(previous["games"].keys()<=index["games"].keys()
              and all(resolver["paths"][gid]==path for gid,path in prevresolver["paths"].items()),"IDENTITY_REMOVED")
    if parent!=candidate:
        m.require(git(repo,"rev-list","--parents","-n","1",candidate).decode().split()==[candidate,parent],
                  "CANDIDATE_PARENT_INVALID")
    m.require(nn.technical_rows(index)==nn.technical_rows(previous),"NATIVE_SELECTION_CHANGED")
    native_editorial = native_rows(index)!=native_rows(previous)
    if native_editorial:
        require_native_editorial_ack(candidate,parent,new,
                                     compatible_active_consumers is True or review_only is True,batch_dir)
        m.require(resolver["paths"]==prevresolver["paths"]
                  and {gid: row for gid,row in index["games"].items() if not nn.is_native(row)}
                  == {gid: row for gid,row in previous["games"].items() if not nn.is_native(row)},
                  "NATIVE_EDITORIAL_ROM_CHANGED")
    port=native_port(base,old,public)
    m.require(native_port(signed,new,public)==port,"NATIVE_MANIFEST_CHANGED")
    wanted={gid:(path,index["games"][gid]["resource_revision"]) for gid,path in resolver["paths"].items()}
    allowed={nav.MANIFEST,nav.object_path(new),nav.resolver_path(new),nav.binding_path(new)}
    if port is not None:
        allowed.add(nc.object_path(new))
    descriptors=gaming_media_store.descriptors(index)
    allowed.update(c.media_path(image) for image in descriptors.values())
    verify_media(signed,descriptors.values())
    changes=changed(repo,parent,candidate)
    m.require(all(p in allowed and (s=="A" or (p==nav.MANIFEST and s=="M"))
                  for p,s in changes.items()),"CANDIDATE_CHANGE_NOT_ALLOWED")
    if parent!=candidate:
        m.require(new!=old and changes.get(nav.MANIFEST)=="M","CATALOG_NOT_CHANGED")
    doc={"index":index,"resolver":resolver,"binding":True}
    updates={}
    if batch_dir is not None:
        report=c.decode(read_handoff(batch_dir,"report.json",32*1024**2))
        m.require(report["signed"] is True and report["published"] is False
                  and report["generation"]==new["generation"] and report["commit"]==candidate,
                  "BATCH_NOT_BOUND")
        for gid, item in report["games"].items():
            m.require(gid in index["games"],"GAME_UNKNOWN")
            if item["status"]=="DEPENDENCIES_UNVERIFIED":
                continue
            m.require(gid in resolver["paths"],"NATIVE_DOWNLOAD_UNSUPPORTED")
            path=manifest_path(gid)
            raw = (read_handoff(batch_dir,path,m.MAX_MANIFEST) if (batch_dir/path).exists()
                   else signed.read(path,m.MAX_MANIFEST))
            verified=m.authenticate(raw,public)
            m.require(verified.digest==item["digest"] and verified.body["game_id"]==gid,"BATCH_DIGEST_INVALID")
            live_matches(verified.body,m.closure(doc,gid,rules),source)
            if raw!=signed.read(path,m.MAX_MANIFEST):
                updates[path]=raw
    with phase("publish_inventory"):
        m.require(identities(scanner())==wanted,"LIVE_RESOURCES_CHANGED")
    m.require(changes or updates,"NOTHING_TO_PUBLISH")
    m.require(not review_only or not updates,"REVIEW_ONLY_BATCH_UNSUPPORTED")
    if not updates:
        # Exact already-authenticated signed direct child, no needless new tree/commit.
        report={"parent":parent,"commit":candidate,"candidate":candidate,"generation":new["generation"],
                "revision":new["revision"],"files_changed":len(changes),"manifests_changed":0,"published":False}
        if native_editorial:
            report["native_editorial_ack"]=True
            report["compatible_active_consumers"]=compatible_active_consumers is True and not review_only
        if review_only:
            report["review_only"]=True
        record(output,report,"report.json")
        return report
    # Retain exact original tree, change only explicitly verified objects.
    with tempfile.TemporaryDirectory() as temp:
        env={"GIT_INDEX_FILE":str(Path(temp)/"index")}
        git(repo,"read-tree",candidate,extra_env=env)
        entries=bytearray()
        for path,raw in sorted(updates.items()):
            oid=git(repo,"hash-object","-w","--stdin",input=raw,extra_env=env).strip()
            entries+=b"100644 "+oid+b"\t"+path.encode()+b"\0"
        if entries:
            git(repo,"update-index","-z","--index-info",input=bytes(entries),extra_env=env)
        tree=git(repo,"write-tree",extra_env=env).decode().strip()
        final=git(repo,"commit-tree",tree,"-p",parent,"-m",f"Gaming revision {new['revision']}: catalog and manifests",extra_env=env).decode().strip()
    allchanges=changed(repo,parent,final)
    m.require(set(allchanges)==set(changes)|set(updates) and all(v in {"A","M"} for v in allchanges.values()),"FINAL_DIFF_INVALID")
    validated,_,_=validate_baseline(GitBaseline(repo,final),public)
    m.require(validated==new,"FINAL_CATALOG_INVALID")
    # Pin local candidate to survive GC; never touch a remote ref in this function.
    git(repo,"update-ref","refs/masqelec/gaming-candidates/"+final,final)
    report={"parent":parent,"commit":final,"candidate":candidate,"generation":new["generation"],
            "revision":new["revision"],"files_changed":len(allchanges),"manifests_changed":len(updates),
            "published":False}
    record(output,report,"report.json")
    return report


def publish(repo, report):
    check_origin(repo)
    # Recheck the reviewed scope at the transport boundary; no batch-derived
    # commit or modified report can use this authorization.
    m.require(not report.get("review_only"),"PUBLICATION_REVIEW_ONLY")
    scope=any(report["commit"]==entry[0] or
              (report["candidate"]==entry[0] and report["parent"]==entry[1])
              for entry in NATIVE_EDITORIAL_ACKS)
    if scope or report.get("native_editorial_ack"):
        require_native_editorial_ack(report["candidate"],report["parent"],report,
                                     report.get("compatible_active_consumers"),None)
        m.require(report.get("native_editorial_ack") is True
                  and report["commit"]==report["candidate"] and report["manifests_changed"]==0,
                  "NATIVE_EDITORIAL_EXACT_CANDIDATE_REQUIRED")
    observed=remote_head(repo)
    if observed != report["commit"]:
        m.require(observed==report["parent"],"REMOTE_HEAD_CHANGED")
        # Exact compare-and-swap, including concurrent remote rewind. Require
        # direct-child ancestry before the lease; no non-fast-forward allowed.
        m.require(git(repo,"rev-list","--parents","-n","1",report["commit"]).decode().split()
                  ==[report["commit"],report["parent"]],"CANDIDATE_PARENT_INVALID")
        with phase("publish_push"):
            git(repo,"push","--porcelain","--force-with-lease="+BRANCH+":"+report["parent"],
                "origin",report["commit"]+":"+BRANCH)
    m.require(remote_head(repo)==report["commit"],"REMOTE_READBACK_MISMATCH")
    return dict(report,published=True)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("dist","public-key","output"):
        p.add_argument("--"+key,type=Path,required=True)
    for key in ("parent","ref"):
        p.add_argument("--"+key,required=True)
    p.add_argument("--batch",type=Path)
    p.add_argument("--policy",type=Path)
    p.add_argument("--policy-sha256")
    p.add_argument("--authorize-publish",action="store_true",required=True)
    p.add_argument("--compatible-active-consumers",action="store_true",
                   help="Operator attests all active consumers are compatible; others remain offline")
    a=p.parse_args()
    try:
        m.require((a.parent=="auto" or SHA.fullmatch(a.parent)) and SHA.fullmatch(a.ref),"INVALID_COMMIT")
        check_origin(a.dist)
        with phase("publish_remote_head"):
            observed=remote_head(a.dist)
        if a.parent=="auto":
            a.parent=observed
        m.require(observed==a.parent,"REMOTE_HEAD_CHANGED")
        if a.ref!=a.parent:
            m.require(git(a.dist,"rev-list","--parents","-n","1",a.ref).decode().split()==[a.ref,a.parent],
                      "REMOTE_HEAD_CHANGED")
        else:
            m.require(a.batch is not None,"NOTHING_TO_PUBLISH")
        public=pinned_public(a.public_key)
        rules=None
        if a.batch:
            m.require(a.policy and nav.fullmatch(c.SHA,a.policy_sha256),"POLICY_REQUIRED")
            raw=policy.read_local(a.policy)
            m.require(c.digest(raw)==a.policy_sha256,"POLICY_SHA_MISMATCH")
            rules=verified_policy(raw,public)
        binding=discover()
        private_dir(STATE)
        with lock(STATE):
            require_stable_mount(binding)
            safe_output(a.output,(a.dist,binding.mount,STATE))
            private_dir(a.output)
            source=Source(DirectRead(binding))
            def scan():
                require_stable_mount(binding)
                return direct_scan(source.remote)
            report=prepare_commit(a.dist,a.parent,a.ref,public,rules,source,scan,a.output,a.batch,
                                  compatible_active_consumers=a.compatible_active_consumers)
            require_stable_mount(binding)
            report=publish(a.dist,report)
            record(a.output,report,"report.json")
        print("PUBLISHED="+report["commit"])
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        print("BLOCKED="+(str(exc) if re.fullmatch("[A-Z0-9_]+",str(exc)) else type(exc).__name__))
        return 2
    return 0

if __name__=="__main__":
    sys.exit(main())
