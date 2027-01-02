"""E8: local-only prepared port intake. No remote transfer, activation or signature."""
import copy
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from lib import native_port_manifest as native, gaming_native_navigation as nn
from lib import gaming_navigation as nav, gaming_catalog as c
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_squashfs_manifest as sq, gaming_native_registry as registry
from gaming_import_transfer import private_dir, record
import gaming_manager_squashfs_build as gb
import gaming_manager_simple_profiles as sp

ACTION="port-import"
SCHEMA="gaming-manager-port-import/1"
SPEC_FIELDS={"port_id","title","variant","remote_slug","engine","runtime_targets"}
REQ_FIELDS={"source","workspace","game_id","spec","kernel_configs","recipe","profiles","editorial","approved"}
RESERVE=2*1024**3


def require(ok,code):
    native.require(ok,"E8_"+code)


def local(value):
    from gaming_manager_port_tasks import local_path
    return local_path(value)


def kernel_pin(path):
    path=local(str(path))
    require(path.is_file() and path.stat().st_size<=4*1024**2,"KERNEL_CONFIG")
    return {"path":str(path),"sha256":gb.digest_file(path)}


def validate_request(req):
    from gaming_manager_workspace import FIELDS
    require(type(req) is dict and set(req)==REQ_FIELDS and req["approved"] is True,"REQUEST")
    require(type(req["workspace"]) is dict and set(req["workspace"])==FIELDS and
            all(type(v) is str for v in req["workspace"].values()),"WORKSPACE")
    require(type(req["game_id"]) is str and re.fullmatch(r"gc-[0-9a-f]{32}",req["game_id"]),"GAME_ID")
    source=local(req["source"])
    require(source.is_dir(),"SOURCE")
    spec=req["spec"]
    if spec is not None:
        require(type(spec) is dict and set(spec)==SPEC_FIELDS,"SPEC")
        # Validate metadata with a minimal synthetic inventory, without accepting it as actual content.
        native.draft({**spec,"entries":[{"path":"embedded","kind":"directory"},
                    {"path":"gamedata","kind":"directory"},{"path":"gamedata/placeholder","kind":"file","bytes":0,"sha256":native.sha(b"")}]})
    ed=req["editorial"]
    require(ed is None or (type(ed) is dict and set(ed)=={"description","images"}
            and nav.text(ed["description"],4096,empty=True) and type(ed["images"]) is dict
            and set(ed["images"])<=nav.MEDIA),"EDITORIAL")
    if ed:
        for item in ed["images"].values():
            require(type(item) is dict and set(item)=={"path","sha256"} and native.valid_hash(item["sha256"]),"EDITORIAL_IMAGE")
            local(item["path"])
    sp.common_build_settings(req["recipe"])
    require(type(req["profiles"]) is dict and set(req["profiles"])==sq.TARGETS,"PROFILES")
    for values in req["profiles"].values():sp.profile_settings(values)
    configs=req["kernel_configs"]
    require(type(configs) is dict and set(configs)==sq.TARGETS,"KERNEL_CONFIGS")
    for item in configs.values():
        require(type(item) is dict and set(item)=={"path","sha256"} and native.valid_hash(item["sha256"]),"KERNEL_CONFIG")
        local(item["path"])
    return req


def request(source,workspace,library,game_id,spec,configs,settings,recipe=None,editorial=None):
    if spec is not None:
        require(game_id==nn.game_id(library,spec["port_id"],spec["variant"]),"GAME_ID")
    return validate_request({"source":str(Path(source).resolve(strict=True)),"workspace":dict(workspace),
        "game_id":game_id,"spec":spec,"kernel_configs":{t:kernel_pin(p) for t,p in configs.items()},
        "recipe":recipe or sp.effective_build(settings,game_id),"editorial":editorial,
        "profiles":{t:sp.effective(settings,game_id,t) for t in (sp.NG,sp.NE)},"approved":True})


def authenticated_context(req,state):
    from gaming_manager_workspace import read
    from gaming_manager_import_flow import load_library
    from gaming_ubuntu_stage import native_port
    require(read(state)==req["workspace"],"WORKSPACE_CHANGED")
    lib=load_library(req["workspace"])
    # The unsigned editorial stage may change presentation, not native admission.
    port=native_port(lib.baseline,nav.manifest(c.fetch(lib.baseline,nav.MANIFEST,4096)),lib.public)
    gid=req["game_id"]
    prior=port if port and nn.game_id(lib.manifest["library"],port["port_id"],port["variant"])==gid else None
    if req["spec"] is None:
        require(prior is not None and gid in lib.games and nn.is_native(lib.games[gid]),"EXISTING_PORT")
        spec={k:copy.deepcopy(prior[k]) for k in SPEC_FIELDS-{"remote_slug"}}
        spec["remote_slug"]=prior["remote_root"].split("/")[1]
    else:
        spec=copy.deepcopy(req["spec"])
        require(nn.game_id(lib.manifest["library"],spec["port_id"],spec["variant"])==gid,"GAME_ID")
        # Same id must be treated as an update, never a new library row.
        require(gid not in lib.games or prior is not None,"IDENTITY_COLLISION")
        if prior:require(spec["remote_slug"]==prior["remote_root"].split("/")[1],"REMOTE_SLUG_CHANGED")
        elif port:require(spec["remote_slug"]!=port["remote_root"].split("/")[1],"REMOTE_SLUG_COLLISION")
    editorial=copy.deepcopy(lib.games[gid]) if prior else {
        "platform":"ports","format":"native","availability":"UNVERIFIED",
        "title":spec["title"],"description":"","images":{}}
    require(prior is None or req["editorial"] is None,"PRESERVE_EXISTING_EDITORIAL")
    require(nav.text(editorial["title"],256),"EDITORIAL_TITLE")
    return spec,prior,editorial


def classify(port,prior):
    if prior is None:return "NEW"
    if port==prior:return "IDENTICAL_RESOURCES_REPACK"
    return "UPDATE"


def progress(percent,phase):
    print(f"E8_PROGRESS={percent} {phase}",flush=True)


def safe_cleanup(job):
    # Only builder-owned temporary directories in this exact private job.
    for path in [*job.glob(".gm-squashfs-*"),*job.glob(".e8-result-*")]:
        info=path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.geteuid()
                and stat.S_IMODE(info.st_mode)==0o700,"TEMP_UNSAFE")
        shutil.rmtree(path)


def configs_for(req):
    for item in req["kernel_configs"].values():
        require(kernel_pin(item["path"])==item,"KERNEL_CONFIG_CHANGED")
    configs={t:Path(x["path"]) for t,x in req["kernel_configs"].items()}
    # Also validate both kernels for NONE, even on the legacy default recipe.
    sp.kernel_compatibility(req["recipe"],configs)
    return configs


def prepare(req,state,job):
    from gaming_manager_port_tasks import verify_files
    from gaming_manager_port_analyzer import analyze_bundle,read_json
    from gaming_manager_workspace import read
    validate_request(req)
    source=local(req["source"])
    require(not source.is_relative_to(state) and not state.is_relative_to(source),"SOURCE_OVERLAP")
    spec,prior,editorial=authenticated_context(req,state)
    configs=configs_for(req)
    if req["editorial"] is not None:
        from gaming_manager_operations import image_data
        from lib.rclone_two_mount_journal import _replace_private
        editorial["description"]=req["editorial"]["description"]
        media=private_dir(job/"e8-media")
        for role,item in req["editorial"]["images"].items():
            image,raw=image_data(local(item["path"]))
            require(image["sha256"]==item["sha256"],"EDITORIAL_IMAGE_CHANGED")
            path=media/image["sha256"]
            if path.exists():require(gb.digest_file(path)==image["sha256"],"EDITORIAL_IMAGE_CHANGED")
            else:_replace_private(path,raw)
            editorial["images"][role]=image
    progress(5,"Inventario y SHA-256")
    entries=gb.inventory(source)
    port=native.draft({**spec,"entries":entries})
    if prior and req["spec"] is None:
        # Galaxy pilot (and any incumbent): do not silently turn a failed copy
        # into a technical update. Updates have an explicit metadata request.
        require(port["revision"]==prior["revision"],"ORIGINAL_INVENTORY_MISMATCH")
    kind=classify(port,prior)
    receipt={"request_sha256":native.sha(native.canonical(req)),"port":port}
    checkpoint=job/"e8-inventory.json"
    if checkpoint.exists():
        require(ex.decode(ex.private_read(checkpoint,4*1024**2),4*1024**2)==receipt,"SOURCE_CHANGED_SINCE_APPROVAL")
    else:record(job,receipt,checkpoint.name)
    bundle=job/"e8-bundle"
    safe_cleanup(job)
    if not bundle.exists():
        # Builder keeps stage + extraction + image simultaneously. Worst case
        # uncompressed image + metadata/tree overhead, with free-space reserve.
        require(shutil.disk_usage(job).free>=4*port["data_bytes"]+RESERVE,"INSUFFICIENT_LOCAL_SPACE")
        progress(20,"Construcción local SquashFS")
        gb.build(source,bundle,settings=req["recipe"],kernel_configs=configs,approved=True,
                 progress=progress)
    else:progress(75,"Reutilización de imagen local terminada")
    report=read_json(bundle/"report.json")
    require(report["resource_revision"]==port["revision"],"BUNDLE_INVENTORY_CHANGED")
    analyze_bundle(port,bundle)
    progress(85,"Verificación DM-Verity")
    draft=sp.generate(port,report,sp.empty(),req["game_id"])
    draft["profiles"]={t:sp.lab_profile(req["profiles"][t],draft["image"]["bytes"]) for t in port["runtime_targets"]}
    sp.validate_lab(draft,port)
    proof=verify_files(bundle/"game.squashfs",bundle/"hash.verity",draft)
    audit=sp.audit_image(bundle/"game.squashfs")
    require(sp.rebuild_required(audit,req["recipe"]) is False,"RECIPE_MISMATCH")
    require(read(state)==req["workspace"],"WORKSPACE_CHANGED")
    editorial["resource_revision"]=port["revision"]
    nn.technical_row(editorial)
    # This is an unsigned handoff, not a catalog candidate consumable by existing production.
    result={"schema":SCHEMA,"status":"PREPARED_LOCAL","classification":kind,"game_id":req["game_id"],
            "port":port,"prior_revision":prior["revision"] if prior else None,
            "editorial":editorial,"missing_editorial":sorted(nav.MEDIA-set(editorial["images"]))+
              ([] if editorial.get("description") else ["description"]),
            "dependencies":{"engine":port["engine"],"declared_targets":port["runtime_targets"],
                            "runtime_accreditation":"HOLD","common_kernel_config":"CHECKED"},
            "recipe":req["recipe"],"image":proof,"descriptor_draft":draft,
            "data_bytes":port["data_bytes"],"image_bytes":draft["image"]["bytes"],
            "bundle":str(bundle),"workspace":req["workspace"],
            "local_media":str(job/"e8-media") if req["editorial"] is not None else None,
            "transfer":{"destination":draft["image"]["path"],"tree_sha256":draft["verity"]["tree_sha256"],
                        "approval_required":True,"authorized":False,"catalog_contract":"NATIVE2_WIRE_INTEROP_PENDING"},
            "native_registry_draft":registry.draft(nav.LIBRARY,req["game_id"],port,editorial,draft),
            "signed":False,"published":False,"validated":False,"eligible_for_signing":False}
    return result


def execute(req,state,output):
    job=private_dir(output.parent)
    require(not output.is_symlink(),"RESULT_UNSAFE")
    result=prepare(req,state,job)
    if output.exists():
        # Interrupted after atomic result commit: verify exact receipt again.
        require(ex.decode(ex.private_read(output/"report.json",16*1024**2),16*1024**2)==result,"RESULT_CONFLICT")
    else:
        with tempfile.TemporaryDirectory(prefix=".e8-result-",dir=job) as tmp:
            folder=Path(tmp)/"result";folder.mkdir(mode=0o700)
            record(folder,result,"report.json")
            record(folder,result["port"],"port.json")
            record(folder,result["descriptor_draft"],"descriptor-lab-unsigned.json")
            record(folder,result["native_registry_draft"],"native-registry-unsigned.json")
            gb.rename_noreplace(folder,output)
    progress(100,"Preparado localmente; distribución bloqueada")
    return result
