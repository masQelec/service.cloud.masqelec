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
ALGORITHMS = {"none": None, "gzip": "ZLIB", "xz": "XZ", "lzo": "LZO",
              "lz4": "LZ4", "zstd": "ZSTD"}
LEVELS = {"gzip": (1,9), "zstd": (1,22)}
LIMITS = dict(preload_mib=(1,65536),reference_mbps=(1,10000),
              background_mib_s=(0,64),read_ahead_mib=(0,128),
              read_chunk_mib=(1,32),read_streams=(1,4))
FILE = "port-settings-v1.json"


def profile_settings(values, partial=False):
    native.require(type(values) is dict and set(values)<=set(DEFAULTS)
                   and (partial or set(values)==set(DEFAULTS)), "PROFILE_SETTINGS_FIELDS")
    for k,v in values.items():
        valid = (v in STRATEGIES if k=="strategy" else type(v) is bool if k=="adaptive"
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
            "build":dict(BUILD_DEFAULTS)}


def validate(doc):
    native.require(type(doc) is dict and set(doc)==set(empty()) and
                   doc["schema"]==empty()["schema"],"PORT_SETTINGS_SCHEMA")
    profile_settings(doc["global"],True)
    build_settings(doc["build"])
    native.require(type(doc["ports"]) is dict,"PORT_SETTINGS_FIELDS")
    for gid,port in doc["ports"].items():
        native.require(re.fullmatch(r"gc-[0-9a-f]{32}",gid) is not None and
                       type(port) is dict and set(port)<={"common",NG,NE},"PORT_SETTINGS_ID")
        for values in port.values(): profile_settings(values,True)
    return doc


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


def save(state, *, gid=None, scope="global", values=None, build=None):
    with locked(state) as folder:
        doc=load(folder)
        if build is not None:
            doc["build"]=build_settings(build)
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
    return dict(DEFAULTS,**doc["global"]) | p.get("common",{}) | p.get(target,{})


def simple(values,size):
    profile_settings(values)
    strategy=values["strategy"]
    preload=size if strategy=="PRELOAD_FULL" else 0 if strategy=="STREAM_CACHED" else min(size,values["preload_mib"]*sq.MIB)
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
