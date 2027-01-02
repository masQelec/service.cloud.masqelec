"""Kodi-only read-only GamingCloud cache summary."""
import sys
import shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lib import gaming_squashfs_cache_policy as policy
from lib import gaming_navigation as nav
from lib import gaming_squashfs_cache_maintenance as maintenance

def main():
    import xbmcgui
    try:
        p=policy.read(nav.PROFILE)
        d=shutil.disk_usage(nav.PROFILE)
        u=policy.usage(nav.PROFILE/"native-squashfs-vfs")
        gib=policy.GIB
        text=("Presupuesto próximo montaje: %.2f GiB\nReserva: %.2f GiB\n"
              "Espacio libre: %.2f GiB\nCaché de datos: %s%.2f GiB\n"
              "Los cambios se aplican al siguiente montaje de GamingCloud."
              % (p["budget"]/gib,p["floor"]/gib,d.free/gib,
                 "" if u["complete"] else "al menos ",u["bytes"]/gib))
        rows=maintenance.inventory(nav.PROFILE/maintenance.CACHE)
        groups={}
        for row in rows:
            groups[row["port"]]=groups.get(row["port"],0)+row["bytes"]
        if groups:
            text+="\n\nPor port (datos locales):\n"+"\n".join(
                f"{port}: {size/gib:.2f} GiB" for port,size in sorted(groups.items()))
        if maintenance.queued(nav.PROFILE) is not None:
            text+="\nLimpieza pendiente."
    except (OSError,ValueError):
        text="No se ha podido verificar la configuración o el uso de caché."
    xbmcgui.Dialog().ok("GamingCloud",text)

if __name__=="__main__":
    main()
