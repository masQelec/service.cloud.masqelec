"""P6/P7: authenticated evidence to isolated unsigned editorial revision."""
import argparse
import copy
import sys
import re
from pathlib import Path
from collections import Counter

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq, gaming_squashfs_verity as dv
from lib import gaming_runtime_evidence_export as ex
import gaming_manager_port_evidence as pe

SCHEMA="gaming-manager-port-release-draft/1"
BRANCH="refs/heads/lab/gaming-catalog-v2"
QUALITY_FLAGS=["PARTIAL_CAPTURE","NO_PHYSICAL_VALIDATION"]


def identities(port, body, context):
    sq.validate(body,port)
    ex.require(body["schema"]==sq.VERITY_SCHEMA,"MANAGER_V2_REQUIRED")
    ex.require(set(context)=={"generation","game_id","manifest_digest","descriptor_sha256","catalog_parent"},
               "MANAGER_CONTEXT")
    ex.require(all(native.valid_hash(context[k]) for k in ("generation","manifest_digest","descriptor_sha256"))
               and isinstance(context["game_id"],str) and re.fullmatch(r"gc-[0-9a-f]{32}",context["game_id"])
               and isinstance(context["catalog_parent"],str) and len(context["catalog_parent"])==40
               and all(c in "0123456789abcdef" for c in context["catalog_parent"]),
               "MANAGER_CONTEXT")
    result={k:v for k,v in context.items() if k!="catalog_parent"}
    result.update(port_id=port["port_id"],variant=port["variant"],resource_revision=port["revision"],
                  engine=port["engine"],port_digest=body["port_digest"],
                  profile_revision=body["profile_revision"],image_sha256=body["image"]["sha256"],
                  image_bytes=body["image"]["bytes"],block_bytes=sq.BLOCK,
                  verity_root_hash=body["verity"]["root_hash"])
    return {t:dict(result,target=t) for t in sorted(body["profiles"])}


def observed_order(reads, remaining, total):
    # Skip already visited blocks in near-linear time, even for overlapping reads.
    links=list(range(total+1))
    def find(i):
        while links[i]!=i:
            links[i]=links[links[i]]
            i=links[i]
        return i
    for i in reversed(range(total)):
        if i not in remaining:
            links[i]=links[i+1]
    order={}
    for read in reads:
        block=find(read["first_block"])
        while block<=read["last_block"]:
            order[block]=len(order)
            links[block]=find(block+1)
            block=links[block]
    return order


def optimize(port, base, context, reports):
    bindings=identities(port,base,context)
    next_body=copy.deepcopy(base)
    diagnostics={}
    changed=[]
    for target,ident in bindings.items():
        profile=base["profiles"][target]
        initial,remaining=dv.plan(ident["image_bytes"],profile)
        remaining=set(remaining)
        support=Counter()
        ranks=Counter()
        used=[]
        rejected=[]
        for envelope in reports:
            r=envelope["report"]
            if pe.binding(r)!=ident:
                continue
            eid=envelope["evidence_id"]
            quality=envelope["quality"]
            cfg=r["configuration"]
            compatible=(cfg["strategy"]==profile["strategy"] and
                        cfg["preload_bytes"]==profile["preload_bytes"] and
                        cfg["signed_background_bytes_s"]==profile["background_bytes_s"] and
                        cfg["adaptive"]==profile["adaptive"])
            # A deliberately omitted unverified lifecycle tail is not a lost
            # bracketed window. Historical ambiguous discards remain rejected.
            clean = quality["flags"] in (QUALITY_FLAGS, QUALITY_FLAGS+["UNVERIFIED_TRACE_TAIL"])
            if (r["producer"]!="R01-O12-B2" or not clean
                    or not quality["foreground_context_reads"] or not compatible):
                rejected.append(eid)
                continue
            order=observed_order(r["observations"]["foreground_context_reads"],remaining,
                                 len(base["image"]["blocks"]))
            if not order:
                rejected.append(eid)
                continue
            used.append(eid)
            support.update(order.keys())
            ranks.update(order)
        ranked=sorted(support,key=lambda b:(-support[b],ranks[b],b))
        # Never change an initial plan or promote FULL from partial runtime evidence.
        if ranked and profile["strategy"]!="PRELOAD_FULL" and profile["background_bytes_s"]>0:
            previous=profile.get("background_priority_blocks",[])
            priority=list(dict.fromkeys(ranked+[b for b in previous if b in remaining]))[:4096]
            if priority!=previous:
                candidate=next_body["profiles"][target]
                candidate.update(background_priority_blocks=priority,validated=False)
                changed.append(target)
                pre,after=dv.plan(ident["image_bytes"],candidate)
                ex.require(pre==initial and set(after)==remaining,"MANAGER_PLAN_CHANGED")
        diagnostics[target]={"evidence_used":sorted(used),"diagnostic_only":sorted(rejected),
                             "observed_remaining_blocks":ranked[:4096],
                             "state":"OPTIMIZED" if target in changed else "GENERATED",
                             "validated":False}
    if changed:
        next_body["profile_revision"]+=1
    sq.validate(next_body,port)
    # No image or verity changes; no signature creation.
    ex.require(all(next_body[k]==base[k] for k in ("schema","port_digest","image","verity")),
               "MANAGER_CONTENT_CHANGED")
    return {"schema":SCHEMA,"context":context,"base_body_sha256":native.sha(native.canonical(base)),
            "descriptor_draft":next_body,"changed_targets":changed,"targets":diagnostics,
            "editorial_state":"OPTIMIZED" if changed else "GENERATED",
            "signature_message_sha256":native.sha(sq.message(next_body)) if changed else None,
            "incremental":{"branch":BRANCH,"expected_parent":context["catalog_parent"],
                           "descriptor_candidate":bool(changed),
                           "previous_descriptor_sha256":context["descriptor_sha256"],
                           "candidate_body_sha256":native.sha(native.canonical(next_body)) if changed else None,
                           "image_upload":False,"verity_upload":False,
                           "catalog_write":False,"required":["PHYSICAL_HOMOLOGATION",
                           "AUTHENTICATED_CATALOG_DESCRIPTOR_BINDING","RECHECK_REMOTE_PARENT",
                           "EXPLICIT_SIGNING_AND_PUBLICATION_AUTHORIZATION"],
                           "status":"HOLD"},
            "validated":False,"eligible_for_signing":False,"signed":False,"published":False}


def prepare(folder, port, base, context, credentials, pins):
    with pe.ledger(folder) as db:
        reports=list(pe.verified_reports(db,credentials,pins))
        result=optimize(port,base,context,reports)
        raw=native.canonical(result)
        digest=native.sha(raw)
        row=db.execute("SELECT raw FROM drafts WHERE id=?",(digest,)).fetchone()
        if row is None:
            count,total=db.execute("SELECT count(*),coalesce(sum(length(raw)),0) FROM drafts").fetchone()
            ex.require(count<pe.MAX_RECORDS and total+len(raw)<=pe.MAX_TOTAL,"MANAGER_DRAFT_QUOTA")
            db.execute("INSERT INTO drafts VALUES (?,?)",(digest,raw))
        else:
            ex.require(row==(raw,),"MANAGER_DRAFT_CORRUPT")
    return dict(result,draft_id=digest)


def private_json(path, limit):
    return ex.decode(ex.private_read(Path(path),limit),limit)


def verified_base(dist, context, descriptor, public):
    # Existing signed navigation and native sidecar are the authoritative catalog.
    # Experimental descriptor selection still requires an independent operator pin.
    from gaming_ubuntu_stage import GitBaseline, validate_baseline, native_rows
    from lib import gaming_native_catalog as nc, gaming_catalog as c, gaming_native_navigation as nn
    baseline=GitBaseline(dist,context["catalog_parent"])
    manifest,index,_=validate_baseline(baseline,public)
    ex.require(manifest["generation"]==context["generation"],"MANAGER_GENERATION")
    raw=c.fetch(baseline,nc.object_path(manifest),nc.LIMIT)
    ex.require(native.sha(raw)==context["manifest_digest"],"MANAGER_NATIVE_PIN")
    port=nc.authenticate(raw,manifest,public)["port"]
    row=native_rows(index).get(context["game_id"])
    ex.require(row is not None and row["resource_revision"]==port["revision"]
               and context["game_id"]==nn.game_id(manifest["library"],port["port_id"],port["variant"]),
               "MANAGER_GAME_PIN")
    raw=ex.private_read(descriptor,native.LIMIT)
    ex.require(native.sha(raw)==context["descriptor_sha256"],"MANAGER_DESCRIPTOR_PIN")
    base=sq.authenticate(raw,port,public)
    identities(port,base,context)
    return port,base


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store",type=Path)
    parser.add_argument("--credentials",type=Path)
    parser.add_argument("--pins",type=Path)
    sub=parser.add_subparsers(dest="action",required=True)
    imp=sub.add_parser("import")
    imp.add_argument("export",type=Path)
    review=sub.add_parser("prepare")
    pin=sub.add_parser("derive-pins")
    pin.add_argument("--producer-id",required=True)
    for command in (review,pin):
        for option in ("dist","descriptor","public-key","context"):
            command.add_argument("--"+option,type=Path,required=True)
    args=parser.parse_args()
    if args.action!="derive-pins":
        ex.require(args.store and args.credentials and args.pins,"MANAGER_LOCAL_INPUTS")
        credentials=pe.credentials_map(private_json(args.credentials,65536))
        pins=private_json(args.pins,1024**2)
        ex.require(type(pins) is list and 0<len(pins)<=512,"MANAGER_PINS")
    if args.action=="import":
        result=pe.import_report(args.store,ex.private_read(args.export,ex.MAX_BYTES),credentials,pins)
    else:
        context=private_json(args.context,8192)
        with args.public_key.open("rb") as stream:
            public=stream.read(8193)
        ex.require(len(public)<=8192,"MANAGER_PUBLIC_KEY")
        native.public_check(public)
        port,base=verified_base(args.dist,context,args.descriptor,public)
        if args.action=="derive-pins":
            ex.require(ex.LABEL.fullmatch(args.producer_id),"MANAGER_PRODUCER")
            result=[{"producer_id":args.producer_id,"identity":identity}
                    for identity in identities(port,base,context).values()]
        else:
            result=prepare(args.store,port,base,context,credentials,pins)
    sys.stdout.buffer.write(native.canonical(result))


if __name__=="__main__":
    main()
