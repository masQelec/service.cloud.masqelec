"""Offline-only local VFS maintenance; rclone is the sole online cleaner."""
import json
import os
import re
import shutil
import stat
from datetime import datetime
from pathlib import Path
from .native_port_manifest import require
from .rclone_two_mount_journal import _private_dir, _sync
from . import quiesce as q

REMOTE = "users_gaming_1"
CACHE = "native-squashfs-vfs"
INTENT = ".masqelec-cache-cleanup-v1"
LIMIT = 10000
IMAGE = re.compile(r"ports/(?:[a-z0-9._-]+/)+[0-9a-f]{64}/[a-z0-9._-]+\.squashfs")
TRASH = re.compile(r"\.gaming-cache-retired-[0-9a-f]{32}")

def image_path(value):
    require(type(value) is str and len(value)<=1024 and IMAGE.fullmatch(value)
            and all(part not in (".","..") for part in value.split("/")), "CACHE_IMAGE_PATH")
    return value

def checked(path, device, *, file=False):
    s = path.lstat()
    require(path.resolve(strict=True)==path and s.st_dev==device and s.st_uid==os.geteuid()
            and not s.st_mode&0o022 and (stat.S_ISREG(s.st_mode) and s.st_nlink==1 if file
                                         else stat.S_ISDIR(s.st_mode)), "CACHE_ROOT")
    return s

def inventory(cache):
    """Allocated bytes per image, exact technical port path; unknown pairs skipped."""
    cache=Path(cache)
    if not os.path.lexists(cache):
        return []
    _private_dir(cache)
    require(cache.resolve(strict=True)==cache,"CACHE_ROOT")
    device=cache.lstat().st_dev
    root=cache/"vfs"/REMOTE/"ports"
    if not os.path.lexists(root):
        return []
    for path in (cache/"vfs",cache/"vfs"/REMOTE,root):
        checked(path,device)
    result=[]
    stack=[root]
    count=0
    while stack:
        folder=stack.pop()
        for path in folder.iterdir():
            count+=1
            require(count<=LIMIT,"CACHE_INVENTORY_LIMIT")
            s=path.lstat()
            if stat.S_ISDIR(s.st_mode):
                checked(path,device)
                stack.append(path)
                continue
            relative=path.relative_to(cache/"vfs"/REMOTE).as_posix()
            if not IMAGE.fullmatch(relative):
                continue
            image_path(relative)
            s=checked(path,device,file=True)
            meta=cache/"vfsMeta"/REMOTE/relative
            atime=None
            try:
                for parent in meta.parents:
                    if parent==cache:
                        break
                    checked(parent,device)
                m=checked(meta,device,file=True)
                require(m.st_size<=65536,"CACHE_METADATA")
                with os.fdopen(os.open(meta,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                    data=json.loads(f.read(65537))
                stamp=datetime.fromisoformat(data["ATime"].replace("Z","+00:00"))
                if (stamp.tzinfo is not None and data.get("Dirty") is False
                        and type(data.get("Size")) is int and data["Size"]==s.st_size
                        and type(data.get("Fingerprint")) is str and data["Fingerprint"]):
                    atime=stamp.timestamp()
            except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
                pass
            result.append(dict(image=relative,port=relative.rsplit("/",2)[0],
                               bytes=s.st_blocks*512,atime=atime))
    return sorted(result,key=lambda r:r["image"])

def offline(cache):
    from . import gaming_squashfs_volume as volumes, gaming_squashfs_adaptive as adaptive
    from . import gaming_slot3_runtime as slot
    require(slot.topology()=="ABSENT","CACHE_MOUNT_ACTIVE")
    if os.path.lexists(cache):
        _private_dir(cache)
        require(cache.resolve(strict=True)==cache,"CACHE_ROOT")
        lease=cache/".masqelec-reservation"
        if os.path.lexists(lease):
            _private_dir(lease)
            require(q.read_state(lease,adaptive.RECORD) is None,"CACHE_LEASE_ACTIVE")
    require(cache.parent.resolve(strict=True)==cache.parent,"CACHE_ROOT")
    require(not any(a[4]==str(cache) or a[4].startswith(str(cache)+"/")
                    for a,b in volumes.mount_rows()),"CACHE_MOUNT_ACTIVE")

def pending(cache):
    return os.path.lexists(cache/INTENT) or any(
        TRASH.fullmatch(p.name) for p in cache.parent.glob(".gaming-cache-retired-*"))

def recover(cache):
    """Caller owns slot lifetime lock and session fence; resume before VFS opens."""
    cache=Path(cache)
    offline(cache)
    for trash in cache.parent.glob(".gaming-cache-retired-*"):
        require(TRASH.fullmatch(trash.name),"CACHE_ROOT")
        # Previous whole-cache reset moved the private root atomically.
        _private_dir(trash)
        require(set(p.name for p in trash.iterdir()) <=
                {"vfs","vfsMeta",".masqelec-reservation"},"CACHE_ROOT")
        lease=trash/".masqelec-reservation"
        if os.path.lexists(lease):
            from . import gaming_squashfs_adaptive as adaptive
            _private_dir(lease)
            require(q.read_state(lease,adaptive.RECORD) is None,"CACHE_LEASE_ACTIVE")
        require(trash.resolve(strict=True)==trash and shutil.rmtree.avoids_symlink_attacks,
                "CACHE_ROOT")
        from . import gaming_squashfs_volume as volumes
        require(not any(a[4]==str(trash) or a[4].startswith(str(trash)+"/")
                        for a,b in volumes.mount_rows()),"CACHE_MOUNT_ACTIVE")
        for folder,dirs,files in os.walk(trash,followlinks=False):
            for name in dirs: checked(Path(folder)/name,trash.stat().st_dev)
            for name in files: checked(Path(folder)/name,trash.stat().st_dev,file=True)
        if not os.path.lexists(cache):
            cache.mkdir(mode=0o700)
            _sync(cache.parent)
        shutil.rmtree(trash)
        _sync(cache.parent)
    if not os.path.lexists(cache):
        return
    row=q.read_state(cache,INTENT)
    if row is None:
        return
    require(set(row)=={"image"},"CACHE_CLEANUP_INTENT")
    relative=image_path(row["image"])
    # Both files are absent before rclone can reopen, even after power loss.
    for lane in ("vfsMeta","vfs"):
        path=cache/lane/REMOTE/relative
        if os.path.lexists(path):
            for parent in path.parents:
                if parent==cache:
                    break
                checked(parent,cache.stat().st_dev)
            checked(path,cache.stat().st_dev,file=True)
            path.unlink()
            _sync(path.parent)
    (cache/INTENT).unlink()
    _sync(cache)

def remove(cache, image):
    image=image_path(image)
    recover(cache)
    row=next((r for r in inventory(cache) if r["image"]==image),None)
    require(row is not None and row["atime"] is not None,"CACHE_METADATA")
    q.write_state(cache,INTENT,{"image":image})
    recover(cache)

def candidates(cache, image, size, budget, reserve, *, disk_usage=shutil.disk_usage):
    """Conservative admission: no credit for sparse/partly cached active image."""
    image_path(image)
    rows=inventory(cache)
    old=[r for r in rows if r["image"]!=image]
    from . import gaming_squashfs_cache_policy as policy
    usage=policy.usage(cache,limit=LIMIT)
    require(usage["complete"],"CACHE_INVENTORY_LIMIT")
    existing=sum(r["bytes"] for r in rows if r["image"]==image)
    needed=max(0,reserve+size-disk_usage(cache).free,
               usage["bytes"]-existing+size-budget)
    eligible=sorted((r for r in old if r["atime"] is not None and r["bytes"]>0),
                    key=lambda r:(r["atime"],r["image"]))
    if size<=budget and needed and sum(r["bytes"] for r in eligible)>=needed:
        return eligible
    return []

def reclaim(cache, image, size, budget, reserve, *, disk_usage=shutil.disk_usage):
    recover(cache)
    eligible=candidates(cache,image,size,budget,reserve,disk_usage=disk_usage)
    if not eligible:
        return
    from . import gaming_squashfs_cache_policy as policy
    old=policy.usage(cache,limit=LIMIT)["bytes"]-sum(
        r["bytes"] for r in inventory(cache) if r["image"]==image)
    for row in eligible:
        if disk_usage(cache).free>=reserve+size and old+size<=budget:
            break
        # Same immutable offline inventory under the lifetime lock.
        q.write_state(cache,INTENT,{"image":row["image"]})
        recover(cache)
        old-=row["bytes"]
    # Runtime still enforces actual free bytes and dm-verity independently.

REQUEST="gaming-cache-cleanup-request-v1"

def role_allowed(role):
    return role in ("MASTER","CLIENT")

def queued(profile):
    row=q.read_state(profile,REQUEST)
    if row is not None:
        require(set(row)=={"port"},"CACHE_CLEANUP_INTENT")
        if row["port"] is not None:
            port_path(row["port"])
    return row

def port_path(value):
    require(type(value) is str and len(value)<=900,"CACHE_IMAGE_PATH")
    image_path(value+"/"+"0"*64+"/image.squashfs")
    return value

def queue(profile, port):
    from . import gaming_editorial
    from tools.gaming_squashfs_master import pilot_fence, safe
    require(os.geteuid()==0 and role_allowed(gaming_editorial.role()),"CACHE_ROLE")
    require(profile.resolve(strict=True)==profile,"CACHE_ROOT")
    if port is not None:
        port_path(port)
    with pilot_fence():
        safe(require_receipts=False)
        require(queued(profile) is None,"CACHE_CLEANUP_PENDING")
        if port is not None:
            rows=[r for r in inventory(profile/CACHE) if r["port"]==port]
            require(rows and all(r["atime"] is not None for r in rows),"CACHE_METADATA")
        q.write_state(profile,REQUEST,{"port":port})

def signed_requirement(boot, profile):
    from . import gaming_squashfs_runtime as sr, gaming_squashfs_cache_policy as policy
    row=sr.marker(q.ROOT,boot)
    if row is None:
        row=sr.persistent_row(profile,boot)
    if row is None or not sr.platform_ready():
        return None
    p=policy.read(profile)
    body=sr.configured_profile(boot,row,profile,p,return_body=True)
    return (body["image"]["path"],body["image"]["bytes"],p["budget"],
            p["floor"]+body["verity"]["tree_bytes"])

def mount_maintenance(boot, profile):
    """Called under lifetime lock, before any rclone process opens the cache."""
    from tools.gaming_squashfs_master import pilot_fence, safe
    cache=profile/CACHE
    # Do not make ordinary ROM mounts or early boot depend on Kodi recovery
    # if there is no actual cleanup work.
    if not needs_remount(boot,profile):
        return
    with pilot_fence():
        safe(require_receipts=False)
        recover(cache)
        row=queued(profile)
        if row is not None:
            if row["port"] is None:
                from tools.gaming_squashfs_cache_clear import retire
                retire(cache)
            else:
                images=[r for r in inventory(cache) if r["port"]==row["port"]]
                require(all(r["atime"] is not None for r in images),"CACHE_METADATA")
                for r in images:
                    remove(cache,r["image"])
            (profile/REQUEST).unlink()
            _sync(profile)
        if os.path.lexists(cache):
            try:
                args=signed_requirement(boot,profile)
            except (OSError,ValueError,RuntimeError,KeyError,TypeError):
                return # invalid optional pilot must not evict anything
            if args is not None:
                reclaim(cache,*args)

def needs_remount(boot, profile):
    """Read-only check. Re-evaluated offline; never unlink from live VFS."""
    cache=profile/CACHE
    if queued(profile) is not None or pending(cache):
        return True
    if not os.path.lexists(cache):
        return False
    try:
        args=signed_requirement(boot,profile)
        return args is not None and bool(candidates(cache,*args))
    except (OSError,ValueError,RuntimeError,KeyError,TypeError):
        return False
