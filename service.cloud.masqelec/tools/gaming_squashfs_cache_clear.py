"""Explicit offline cache reset. Never competes with the running VFS cleaner."""
import os
import shutil
import stat
import sys
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lib import gaming_navigation as nav, gaming_slot3_runtime as slot
from lib import gaming_squashfs_runtime as sr, gaming_squashfs_adaptive as adaptive
from lib import gaming_squashfs_volume as volumes, quiesce as q
from lib import native_port_manifest as native
from lib.rclone_two_mount_journal import _private_dir, _sync
from gaming_squashfs_master import pilot_fence, safe

def clear():
    from lib import gaming_editorial
    native.require(os.geteuid()==0 and gaming_editorial.role()=="MASTER","CACHE_MASTER")
    cache=nav.PROFILE/sr.CACHE
    # Slot3 inherits this lock across exec, so even a concurrent unit start
    # cannot open its VFS while we hold it. No stop/start command here.
    with slot.native_lock(), pilot_fence():
        safe(require_receipts=False)
        native.require(slot.topology()=="ABSENT","CACHE_MOUNT_ACTIVE")
        retire(cache)

def retire(cache):
    """Internal: caller already holds offline slot and reservation fences."""
    if not os.path.lexists(cache):
        return
    _private_dir(cache)
    native.require(cache.resolve()==cache and shutil.rmtree.avoids_symlink_attacks,
                   "CACHE_ROOT")
    native.require(not any(a[4]==str(cache) or a[4].startswith(str(cache)+"/")
                           for a,b in volumes.mount_rows()),"CACHE_MOUNT_ACTIVE")
    lease=cache/".masqelec-reservation"
    if os.path.lexists(lease):
        _private_dir(lease)
        native.require(q.read_state(lease,adaptive.RECORD) is None,"CACHE_LEASE_ACTIVE")
    native.require(set(p.name for p in cache.iterdir()) <=
                   {"vfs","vfsMeta",".masqelec-reservation"},"CACHE_ROOT")
    # No symlink/special file/hardlink or nested mount may be purged.
    count=0
    device=cache.stat().st_dev
    for folder,dirs,files in os.walk(cache,followlinks=False):
        for name in dirs+files:
            count+=1
            native.require(count<=100000,"CACHE_INVENTORY_LIMIT")
            s=(Path(folder)/name).lstat()
            native.require(s.st_dev==device and s.st_uid==os.geteuid()
                           and (stat.S_ISDIR(s.st_mode) or
                                (stat.S_ISREG(s.st_mode) and s.st_nlink==1)),"CACHE_ROOT")
    trash=cache.parent/(".gaming-cache-retired-"+uuid.uuid4().hex)
    # One atomic rename moves both VFS data and metadata together.
    cache.rename(trash)
    _sync(cache.parent)
    cache.mkdir(mode=0o700)
    _sync(cache.parent)
    shutil.rmtree(trash)
    _sync(cache.parent)


def main():
    import xbmcgui
    dialog=xbmcgui.Dialog()
    if not dialog.yesno("GamingCloud","¿Eliminar toda la caché local de ports? No se borrarán las partidas ni los juegos remotos. Solo funciona con GamingCloud desmontado."):
        return
    try:
        clear()
        dialog.ok("GamingCloud","Caché local eliminada.")
    except (OSError,ValueError,RuntimeError):
        dialog.ok("GamingCloud","Limpieza no ejecutada o incompleta. Cierra el juego y desmonta únicamente GamingCloud antes de reintentar.")

if __name__=="__main__":
    main()
