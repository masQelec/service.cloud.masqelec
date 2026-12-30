"""N22 batch manifest producer, with per-game durable checkpoints and safe reuse."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_download_manifest as m
from lib import gaming_direct_policy as policy
from lib.gaming_storage import read_private
from lib.rclone_two_mount_journal import _replace_private
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import private_dir, record, lock
from gaming_manager import require_stable_mount, safe_output
from gaming_remote_qualification import discover, STATE, DirectRead
from gaming_ubuntu_stage import GitBaseline, validate_baseline
from gaming_ubuntu_download import pinned_public, verified_policy, Source, manifest_path


def live_matches(body, selection, source):
    m.matches(body, selection)
    for item in body["resources"]:
        identity = source.identity(item["path"])
        m.require(identity[2] == item["bytes"] and policy.revision(item["path"], identity) == item["revision"],
                  "CONTENT_CHANGED")


def batch(baseline, public, rules, source, output, *, gids=None, private=None, cache=None, pending=False):
    base, index, resolver = validate_baseline(baseline, public)
    doc = {"index": index, "resolver": resolver, "binding": True}
    selected = sorted(index["games"]) if gids is None else sorted(set(gids))
    m.require(selected and set(selected) <= index["games"].keys(), "GAME_SELECTION_INVALID")
    output = private_dir(output)
    if cache is not None:
        cache = private_dir(cache)
    # Bind restart to exactly the same base, rules and selection.
    job = {"commit": baseline.ref, "generation": base["generation"],
           "policy": rules["marker"] if rules else None, "games": selected,
           "signed": private is not None, "pending": pending}
    job_raw = c.encode(job)
    if (output/"batch.json").exists():
        m.require(read_handoff(output,"batch.json",16*1024**2) == job_raw,"BATCH_CHANGED")
    else:
        _replace_private(output/"batch.json", job_raw)
    report = {"generation": base["generation"], "commit": baseline.ref,
              "signed": private is not None, "published": False, "games": {}}
    counts = Counter()
    for i, gid in enumerate(selected, 1):
        try:
            if index["games"][gid].get("format") == "native":
                raise ValueError("DEPENDENCIES_UNVERIFIED")
            closure = m.closure(doc,gid,rules)
        except ValueError as exc:
            if str(exc) != "DEPENDENCIES_UNVERIFIED":
                raise
            report["games"][gid] = {"status":"DEPENDENCIES_UNVERIFIED"}
            counts["DEPENDENCIES_UNVERIFIED"] += 1
            print(f"MANIFEST_PROGRESS={i}/{len(selected)} {gid} DEPENDENCIES_UNVERIFIED",flush=True)
            continue
        path = manifest_path(gid)
        target = output/path if private is not None else output/(gid+".unsigned.json")
        key = c.digest(c.encode([gid,closure]))
        body = raw = None
        # Only authenticated envelopes can be reused for signing. Unsigned
        # checkpoint reuse is limited to this exact private batch and is never published.
        for origin, candidate in (
            ("GITHUB", baseline.read(path,m.MAX_MANIFEST)),
            ("CACHE", read_optional(cache,key+".json",m.MAX_MANIFEST) if cache else None),
            ("CHECKPOINT", read_optional(target.parent,target.name,m.MAX_MANIFEST)),
        ):
            if candidate is None:
                continue
            try:
                if origin == "CHECKPOINT" and private is None:
                    b = m.validate(c.decode(candidate))
                else:
                    b = m.authenticate(candidate,public).body
                live_matches(b,closure,source)
                m.require(b["game_id"] == gid,"GAME_UNKNOWN")
            except (OSError,ValueError,TypeError,KeyError):
                continue
            body = b
            raw = candidate if origin != "CHECKPOINT" or private is not None else None
            status = "REUSED_" + origin
            break
        if body is None:
            body = m.build(gid,closure,source)
            status = "GENERATED"
        if private is not None:
            if raw is None:
                raw = m.sign(body,private,public).raw
            # Verify with live closure for every final output.
            verified = m.authenticate(raw,public)
            live_matches(verified.body,closure,source)
            if cache:
                _replace_private(cache/(key+".json"),raw)
        else:
            raw = c.encode(body)
        if not (pending and status == "REUSED_GITHUB"):
            target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            _replace_private(target,raw)
        report["games"][gid] = {"status":status,"digest":c.digest(raw),"total_bytes":body["total_bytes"],
                                 "resources":len(body["resources"])}
        counts[status] += 1
        print(f"MANIFEST_PROGRESS={i}/{len(selected)} {gid} {status}",flush=True)
    report["counts"] = dict(counts)
    record(output,report,"report.json")
    return report


def read_optional(root, name, maximum):
    if not (root/name).exists():
        return None
    return read_handoff(root,name,maximum)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("dist","public-key","policy","output"):
        p.add_argument("--"+key,required=True,type=Path)
    p.add_argument("--ref",required=True)
    p.add_argument("--policy-sha256",required=True)
    p.add_argument("--game",action="append")
    p.add_argument("--pending",action="store_true")
    p.add_argument("--signing-key",type=Path)
    p.add_argument("--authorize-sign",action="store_true")
    a=p.parse_args()
    try:
        public=pinned_public(a.public_key)
        raw=policy.read_local(a.policy)
        m.require(c.digest(raw)==a.policy_sha256,"POLICY_SHA_MISMATCH")
        rules=verified_policy(raw,public)
        binding=discover()
        private_dir(STATE)
        m.require(bool(a.signing_key)==a.authorize_sign,"SIGNING_APPROVAL_REQUIRED")
        private=None
        if a.signing_key:
            key=a.signing_key.resolve(strict=True)
            m.require(not any(key.is_relative_to(Path(r).resolve()) for r in
                (a.dist,a.output,STATE,binding.mount,Path(__file__).parents[1])),"KEY_LOCATION_UNSAFE")
            private=read_private(key)
        with lock(STATE):
            require_stable_mount(binding)
            if not a.output.exists():
                safe_output(a.output,(binding.mount,a.dist,STATE))
            else:
                m.require(a.output.resolve()==a.output.absolute() and (a.output/"batch.json").is_file()
                          and not any(a.output.resolve().is_relative_to(Path(r).resolve()) for r in
                          (binding.mount,a.dist,STATE)),"INVALID_BATCH_RESUME")
            report=batch(GitBaseline(a.dist,a.ref),public,rules,Source(DirectRead(binding)),a.output,
                         gids=a.game,private=private,cache=STATE/"manifest-cache",pending=a.pending)
            require_stable_mount(binding)
        print(json.dumps(report["counts"],sort_keys=True))
    except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
        print("BLOCKED="+(str(exc) if str(exc).replace("_","").isalnum() and str(exc).isupper() else type(exc).__name__))
        return 2
    return 0

if __name__=="__main__":
    sys.exit(main())
