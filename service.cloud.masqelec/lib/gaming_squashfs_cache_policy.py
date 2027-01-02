"""Local slot3 VFS policy. rclone remains the only online eviction owner."""
import os
import shutil
import stat
import xml.etree.ElementTree as ET
from pathlib import Path
from .native_port_manifest import require

GIB = 1024**3
MAX = 64*GIB
DEFAULT = {"budget": 6*GIB, "floor": 2*GIB, "max_age": "876000h"}
LEGACY = {"budget": 6*GIB, "floor": 4*GIB, "max_age": "720h"}
SETTINGS = {"gaming_cache_auto", "gaming_cache_budget_gib", "gaming_cache_reserve_gib"}

def validate(row):
    require(type(row) is dict and set(row)==set(DEFAULT), "SQUASHFS_CACHE_POLICY")
    require(type(row["budget"]) is int and 0 <= row["budget"] <= MAX
            and row["budget"]%(1024**2)==0
            and type(row["floor"]) is int and 2*GIB <= row["floor"] <= 8*GIB and row["floor"]%GIB==0
            and row["max_age"] in (DEFAULT["max_age"], LEGACY["max_age"]),
            "SQUASHFS_CACHE_POLICY")
    return row

def read(profile, *, disk_usage=shutil.disk_usage):
    """Bounded local Kodi settings, never IPC or catalogue values.
    Auto: at most half the volume, maximum 64 GiB, minus minimum reserve.
    No cache mutation or remote I/O. Invalid settings block new admission.
    """
    profile=Path(profile)
    values={}
    try:
        fd=os.open(profile/"settings.xml",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        pass
    else:
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            require(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid()
                    and s.st_size<=262144 and not s.st_mode&0o022,"SQUASHFS_CACHE_SETTINGS")
            raw=f.read(262145)
        require(len(raw)<=262144 and b'<!' not in raw,"SQUASHFS_CACHE_SETTINGS")
        try:
            root=ET.fromstring(raw)
        except ET.ParseError as exc:
            raise ValueError("SQUASHFS_CACHE_SETTINGS") from exc
        for item in root.iter("setting"):
            k=item.get("id")
            if k in SETTINGS:
                require(k not in values,"SQUASHFS_CACHE_SETTINGS")
                values[k]=(item.get("value") or item.text or "").strip()
    auto=values.get("gaming_cache_auto","true")
    require(auto in ("true","false"),"SQUASHFS_CACHE_SETTINGS")
    def number(key,default,lo,hi):
        raw=values.get(key,str(default))
        require(raw.isascii() and raw.isdecimal() and len(raw)<=2,"SQUASHFS_CACHE_SETTINGS")
        n=int(raw)
        require(lo<=n<=hi,"SQUASHFS_CACHE_SETTINGS")
        return n*GIB
    floor=number("gaming_cache_reserve_gib",2,2,8)
    manual=number("gaming_cache_budget_gib",6,1,64)
    total=disk_usage(profile).total
    usable=max(0,total-floor)
    budget=min(MAX,usable,total//2) if auto=="true" else min(manual,usable)
    # Whole MiB so CLI and in-process policy have exactly equal units.
    budget=budget//(1024**2)*(1024**2)
    return validate(dict(budget=budget,floor=floor,max_age=DEFAULT["max_age"]))

def flags(policy):
    p=validate(policy)
    return {"--vfs-cache-max-size":"6G" if p==LEGACY else str(p["budget"]//(1024**2))+"M",
            "--vfs-cache-min-free-space":str(p["floor"]//GIB)+"G",
            "--vfs-cache-max-age":p["max_age"],"--vfs-cache-poll-interval":"10s"}

def pinned(state):
    return validate(state.get("squashfs_cache_policy",LEGACY.copy()))

def usage(cache, *, limit=10000):
    """Bounded, read-only allocated-byte inventory; never follows links."""
    cache=Path(cache)
    root=cache/"vfs"
    if not os.path.lexists(root):
        return {"bytes":0,"files":0,"complete":True}
    s=root.lstat()
    require(stat.S_ISDIR(s.st_mode) and root.resolve()==root,"SQUASHFS_CACHE_ROOT")
    total=files=entries=0
    stack=[root]
    while stack:
        folder=stack.pop()
        with os.scandir(folder) as listing:
            for entry in listing:
                entries+=1
                if entries>limit:
                    return {"bytes":total,"files":files,"complete":False}
                info=entry.stat(follow_symlinks=False)
                require(info.st_dev==s.st_dev and info.st_uid==os.geteuid(),"SQUASHFS_CACHE_ROOT")
                if stat.S_ISDIR(info.st_mode):
                    stack.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode):
                    total+=info.st_blocks*512
                    files+=1
                else:
                    raise ValueError("SQUASHFS_CACHE_ROOT")
    return {"bytes":total,"files":files,"complete":True}

def background_space(cache, floor, *, disk_usage=shutil.disk_usage):
    """Stop *speculative* reads before the reserve, with a read-ahead margin."""
    return disk_usage(cache).free >= floor+128*1024**2
