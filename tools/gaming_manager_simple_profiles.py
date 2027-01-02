"""E7: independent local preferences and authenticated profile-only revisions."""
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from contextlib import contextmanager

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_runtime_evidence_export as ex
from gaming_manager_port_evidence import private_dir

NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"
STRATEGIES = ("PRELOAD_FULL", "PRELOAD_PROGRESSIVE", "STREAM_CACHED")
DEFAULTS = dict(strategy="PRELOAD_FULL", preload_mib=512, reference_mbps=100,
                background_mib_s=4, read_ahead_mib=16, read_chunk_mib=4,
                read_streams=1, adaptive=True)
BUILD_DEFAULTS = dict(compression="none", level=None, block_bytes=131072)
COMMON_BUILD_DEFAULTS = dict(compression="lz4", level=None, block_bytes=131072)
COMMON_BLOCKS = (131072,262144,524288)
SPEED_POLICY = "ADAPTIVE_MAX_AVAILABLE_V1"
PERCENTAGES = (25,50,75,100)
ALGORITHMS = {"none": None, "gzip": "ZLIB", "xz": "XZ", "lzo": "LZO",
              "lz4": "LZ4", "zstd": "ZSTD"}
LEVELS = {"gzip": (1,9), "zstd": (1,22)}
LIMITS = dict(preload_mib=(1,65536),reference_mbps=(1,10000),
              background_mib_s=(0,64),read_ahead_mib=(0,128),
              read_chunk_mib=(1,32),read_streams=(1,4))
FILE = "port-settings-v1.json"


def profile_settings(values, partial=False):
    native.require(type(values) is dict and set(values)<=set(DEFAULTS)|{"preload_percent"}
                   and (partial or set(DEFAULTS)<=set(values)), "PROFILE_SETTINGS_FIELDS")
    for k,v in values.items():
        valid = (type(v) is int and v in PERCENTAGES if k=="preload_percent" else v in STRATEGIES if k=="strategy" else type(v) is bool if k=="adaptive"
                 else type(v) is int and LIMITS[k][0]<=v<=LIMITS[k][1])
        native.require(valid, "PROFILE_SETTING_"+k.upper())
    return values


def build_settings(values):
    native.require(type(values) is dict and set(values)==set(BUILD_DEFAULTS),"BUILD_SETTINGS_FIELDS")
    comp,level,block = (values[k] for k in ("compression","level","block_bytes"))
    native.require(type(comp) is str and comp in ALGORITHMS,"BUILD_COMPRESSION")
    native.require(type(block) is int and 4096<=block<=1048576 and not block&(block-1),"BUILD_BLOCK_SIZE")
    native.require(level is None or (comp in LEVELS and type(level) is int and
                   LEVELS[comp][0]<=level<=LEVELS[comp][1]), "BUILD_COMPRESSION_LEVEL")
    return values


def empty():
    return {"schema":"gaming-manager-port-settings/1","global":{},"ports":{},
            "build":dict(COMMON_BUILD_DEFAULTS),"build_ports":{}}


def validate(doc):
    native.require(type(doc) is dict and set(doc) in (set(empty()),set(empty())-{"build_ports"}) and
                   doc["schema"]==empty()["schema"],"PORT_SETTINGS_SCHEMA")
    profile_settings(doc["global"],True)
    build_settings(doc["build"])
    native.require(type(doc["ports"]) is dict,"PORT_SETTINGS_FIELDS")
    for gid,port in doc["ports"].items():
        native.require(re.fullmatch(r"gc-[0-9a-f]{32}",gid) is not None and
                       type(port) is dict and set(port)<={"common",NG,NE},"PORT_SETTINGS_ID")
        for values in port.values(): profile_settings(values,True)
    native.require(type(doc.get("build_ports",{})) is dict,"BUILD_PORTS")
    for gid,settings in doc.get("build_ports",{}).items():
        native.require(re.fullmatch(r"gc-[0-9a-f]{32}",gid) is not None,"PORT_SETTINGS_ID")
        common_build_settings(settings)
    return doc


def common_build_settings(settings):
    build_settings(settings)
    native.require(settings["compression"] in ("none","lz4") and settings["level"] is None
                   and settings["block_bytes"] in COMMON_BLOCKS,"BUILD_COMMON_NG_NE")
    return settings


def effective_build(doc,gid=None):
    validate(doc)
    return dict(doc.get("build_ports",{}).get(gid,doc["build"]))


def load(state):
    p=Path(state)/FILE
    if not p.exists() and not p.is_symlink(): return empty()
    return validate(ex.decode(ex.private_read(p,1024**2),1024**2))


@contextmanager
def locked(folder):
    folder=private_dir(Path(folder))
    fd=os.open(folder/".e7.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        info=os.fstat(fd)
        native.require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                       and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,"E7_LOCK")
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield folder
    finally:
        os.close(fd)


def atomic(path,raw):
    fd,name=tempfile.mkstemp(prefix=".e7-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
        d=os.open(path.parent,os.O_DIRECTORY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        if os.path.exists(name): os.unlink(name)


def save(state, *, gid=None, scope="global", values=None, build=None, reset_build=False):
    with locked(state) as folder:
        doc=load(folder)
        if reset_build:
            if gid:
                doc.setdefault("build_ports",{}).pop(gid,None)
            else:doc["build"]=dict(COMMON_BUILD_DEFAULTS)
        elif build is not None:
            common_build_settings(build)
            if gid:doc.setdefault("build_ports",{})[gid]=dict(build)
            else:doc["build"]=dict(build)
        elif scope=="global":
            doc["global"]=profile_settings(values,True)
        else:
            native.require(scope in {"common",NG,NE},"PROFILE_TARGET")
            doc["ports"].setdefault(gid,{})[scope]=profile_settings(values,True)
        atomic(folder/FILE,native.canonical(validate(doc)))
        return doc


def effective(doc,gid,target):
    validate(doc)
    native.require(target in sq.TARGETS,"PROFILE_TARGET")
    p=doc["ports"].get(gid,{})
    return layered_values(doc["global"],p.get("common",{}),p.get(target,{}))


def layered_values(*layers):
    result=dict(DEFAULTS)
    for layer in layers:
        if "preload_mib" in layer and "preload_percent" not in layer:
            result.pop("preload_percent",None)
        result.update(layer)
    return result


def preload_selection(values,size):
    strategy=values["strategy"]
    if strategy=="PRELOAD_FULL":return strategy,size
    if strategy=="STREAM_CACHED":return strategy,0
    if "preload_percent" in values:
        pct=values["preload_percent"]
        if pct==100:return "PRELOAD_FULL",size
        return strategy,(size*pct+99)//100
    return strategy,min(size,values["preload_mib"]*sq.MIB)



def simple(values,size):
    profile_settings(values)
    strategy,preload=preload_selection(values,size)
    cfg=dict(strategy=strategy,preload_bytes=preload,priority_blocks=[],
             background_bytes_s=values["background_mib_s"]*sq.MIB,
             read_ahead_mib=values["read_ahead_mib"],read_chunk_mib=values["read_chunk_mib"],
             read_streams=values["read_streams"],adaptive=values["adaptive"],validated=False)
    return sq.profile(cfg,size,allow_background_priority=True)


def draft(port,base,target,values,revision,*,preserve_priorities=False):
    sq.validate(base,port)
    native.require(target in base["profiles"] and type(revision) is int and revision>base["profile_revision"],
                   "PROFILE_REVISION")
    new=copy.deepcopy(base)
    cfg=simple(values,base["image"]["bytes"])
    if preserve_priorities:
        previous=base["profiles"][target]
        cfg["priority_blocks"]=copy.deepcopy(previous["priority_blocks"])
        if cfg["strategy"]!="PRELOAD_FULL" and cfg["background_bytes_s"]>0 and "background_priority_blocks" in previous:
            cfg["background_priority_blocks"]=copy.deepcopy(previous["background_priority_blocks"])
    new["profiles"][target]=cfg
    new["profile_revision"]=revision
    return sq.validate(new,port)


def sign_revision(folder,port,base,target,values,key,public,*,historical=(),preserve_priorities=False,use_latest=False):
    """Exclusive local revision namespace. Historical descriptors must authenticate."""
    with locked(folder) as directory:
        revisions=[base["profile_revision"]]
        seen={base["profile_revision"]:base}
        for path in [*historical,*sorted(directory.glob("descriptor-*.json"))]:
            old=sq.authenticate(ex.private_read(Path(path),native.LIMIT),port,public)
            native.require(old["image"]==base["image"] and old.get("verity")==base.get("verity"),
                           "PROFILE_HISTORY_IMAGE")
            r=old["profile_revision"]
            native.require(r not in seen or seen[r]==old,"PROFILE_HISTORY_CONFLICT")
            seen[r]=old
            revisions.append(r)
        if use_latest:
            base=seen[max(revisions)]
        # Never overwrite: reserve revision under lock, then atomic commit.
        revision=max(revisions)+1
        new=draft(port,base,target,values,revision,preserve_priorities=preserve_priorities)
        for path in sorted(directory.glob("descriptor-*.json")):
            old=sq.authenticate(ex.private_read(path,native.LIMIT),port,public)
            if old==dict(new,profile_revision=old["profile_revision"]) and old["profile_revision"]==max(revisions):
                return path,old,native.sha(ex.private_read(path,native.LIMIT))
        raw=sq.sign(new,port,key,public)
        path=directory/f"descriptor-{revision}.json"
        native.require(not path.exists() and not path.is_symlink(),"PROFILE_REVISION_EXISTS")
        atomic(path,raw)
        return path,new,native.sha(raw)


def kernel_compatibility(settings,configs):
    build_settings(settings)
    native.require(type(configs) is dict and set(configs)==sq.TARGETS,"BUILD_KERNEL_CONFIGS_REQUIRED")
    alg=ALGORITHMS[settings["compression"]] or "ZLIB"
    for target,path in configs.items():
        text=Path(path).read_text()
        # Require built-in support or available module as stated by the supplied config.
        flags=dict(re.findall(r"^(CONFIG_[A-Z0-9_]+)=([ym])$", text,re.M))
        native.require("CONFIG_SQUASHFS" in flags and "CONFIG_SQUASHFS_"+alg in flags,
                       "BUILD_KERNEL_"+target.split("-")[1].split(".")[0].upper())
    return True


def audit_image(image):
    import struct
    with Path(image).open("rb") as f: raw=f.read(32)
    return parse_superblock(raw)


def parse_superblock(raw):
    import struct
    native.require(len(raw)==32,"BUILD_SUPERBLOCK")
    magic,_,stamp,block,fragments,comp,log,flags,_,major,minor=struct.unpack("<5I6H",raw)
    native.require(magic==0x73717368 and (major,minor)==(4,0) and block==1<<log,
                   "BUILD_SUPERBLOCK")
    names={1:"gzip",2:"lzma",3:"lzo",4:"xz",5:"lz4",6:"zstd"}
    native.require(comp in names,"BUILD_COMPRESSION")
    return dict(version="4.0",block_bytes=block,compressor=names[comp],flags=flags,
                uncompressed_inodes=bool(flags&1),uncompressed_data=bool(flags&2),
                uncompressed_fragments=bool(flags&8),uncompressed_xattrs=bool(flags&256),
                fragments=fragments,timestamp=stamp,distribution_block_bytes=sq.BLOCK)


def generate(port,report,settings,gid):
    """Prepare a local descriptor draft from an existing builder report, no map."""
    from gaming_manager_port_analyzer import analyze
    analysis=analyze(port,report)
    image=copy.deepcopy(report["image"])
    image["path"]=port["remote_root"]+"/"+image["sha256"]+"/game.squashfs"
    body=dict(schema=sq.VERITY_SCHEMA,port_digest=analysis["identity"]["port_digest"],
              image=image,verity=copy.deepcopy(report["verity"]),profile_revision=1,
              profiles={t:simple(effective(settings,gid,t),image["bytes"]) for t in sorted(port["runtime_targets"])})
    return sq.validate(body,port)


def lab_profile(values,size):
    """Proposed Cloud wire, not accepted by the audited production parser yet."""
    cfg=simple(values,size)
    cfg.update(speed_policy=SPEED_POLICY,background_bytes_s=None,adaptive=True,validated=False)
    return cfg


def validate_lab(body,port):
    """Strictly validate the new extension and reuse the unchanged legacy checks.
    The integer below is only a validation projection, never returned or signed.
    """
    projected=copy.deepcopy(body)
    native.require(projected["schema"]==sq.VERITY_SCHEMA,"LAB_SCHEMA")
    found=False
    for cfg in projected["profiles"].values():
        if "speed_policy" not in cfg:continue
        found=True
        native.require(cfg.pop("speed_policy")==SPEED_POLICY and cfg["background_bytes_s"] is None
                       and cfg["adaptive"] is True and cfg["validated"] is False,"LAB_SPEED_POLICY")
        cfg["background_bytes_s"]=1
    native.require(found,"LAB_SPEED_POLICY")
    sq.validate(projected,port)
    native.require(len(native.canonical(body))<=native.LIMIT-256,"SQUASHFS_LIMIT")
    return body


def generate_lab(port,report,settings,gid):
    body=generate(port,report,settings,gid)
    body["profiles"]={t:lab_profile(effective(settings,gid,t),body["image"]["bytes"]) for t in body["profiles"]}
    return validate_lab(body,port)


def draft_lab(port,base,target,values,revision):
    sq.validate(base,port)
    native.require(target in base["profiles"] and type(revision) is int and revision>base["profile_revision"],"PROFILE_REVISION")
    body=copy.deepcopy(base)
    body["profile_revision"]=revision
    body["profiles"][target]=lab_profile(values,body["image"]["bytes"])
    return validate_lab(body,port)


def verified_image_audit(path,identity):
    """Explicit local read only; bind superblock to exact authenticated image."""
    import hashlib
    path=Path(path)
    with path.open("rb") as stream:
        before=os.fstat(stream.fileno())
        native.require(stat.S_ISREG(before.st_mode) and before.st_size==identity["bytes"],"BUILD_IMAGE_IDENTITY")
        h=hashlib.sha256()
        while chunk:=stream.read(4*sq.MIB):h.update(chunk)
        native.require(h.hexdigest()==identity["sha256"],"BUILD_IMAGE_IDENTITY")
        stream.seek(0)
        raw=stream.read(32)
        after=os.fstat(stream.fileno())
        native.require((before.st_size,before.st_mtime_ns,before.st_ctime_ns)==
                       (after.st_size,after.st_mtime_ns,after.st_ctime_ns),"BUILD_IMAGE_CHANGED")
    result=parse_superblock(raw)
    result["sha256"]=identity["sha256"]
    return result


def rebuild_required(audit,settings):
    if audit is None:return None
    algorithm="none" if audit["uncompressed_inodes"] and audit["uncompressed_data"] else audit["compressor"]
    return (algorithm!=settings["compression"] or audit["block_bytes"]!=settings["block_bytes"]
            or settings["level"] is not None)
