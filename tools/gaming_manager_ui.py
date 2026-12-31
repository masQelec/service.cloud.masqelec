"""Desktop-only input and GNOME integration; no catalog schema changes."""
from datetime import date
from pathlib import Path
import math
import os
import re
import shutil
import subprocess

FIELD_HINTS = {
    "title": "Título obligatorio (máximo 256 caracteres).",
    "description": "Descripción de hasta 4096 caracteres.",
    "release_date": "Fecha válida: AAAA, DD/MM/AAAA o AAAA-MM-DD.",
    "players": "Jugadores: entero positivo o intervalo, por ejemplo 1-2.",
    "rating": "Valoración entre 0 y 1 (por ejemplo 0,8), o 8/10, 4/5, 80%.",
}
LABELS = {"developer":"Desarrollador","publisher":"Editor","genre":"Género",
          "region":"Región","language":"Idioma","title":"Título","description":"Descripción",
          "release_date":"Fecha","players":"Jugadores","rating":"Valoración"}

def field_error(key):
    return FIELD_HINTS.get(key, LABELS.get(key,key)+": texto de hasta 256 caracteres.")

def parse_editor_fields(row, values, description):
    """Only convert changed fields. A year alone uses explicit UI convention Jan 1."""
    from gaming_manager_operations import edited_row
    changes = {}
    for key, raw in values.items():
        val = raw.strip()
        if val == str(row.get(key,"")):
            continue
        try:
            if key == "title":
                changes[key] = val
            elif not val:
                changes[key] = None
            elif key == "release_date":
                if re.fullmatch(r"[0-9]{4}", val):
                    val += "-01-01"
                elif re.fullmatch(r"[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}",val):
                    d,m,y = map(int,val.split("/"))
                    val = date(y,m,d).isoformat()
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",val):
                    raise ValueError()
                changes[key] = date.fromisoformat(val).isoformat()
            elif key == "rating":
                val = val.replace(",", ".")
                if val.endswith("%"):
                    rating = float(val[:-1])/100
                elif "/" in val:
                    num,den = val.split("/")
                    denominator = float(den)
                    if denominator not in (5,10,100):
                        raise ValueError()
                    rating = float(num)/denominator
                else:
                    rating = float(val)
                if not math.isfinite(rating):
                    raise ValueError()
                changes[key] = rating
            elif key == "players":
                val = re.sub(r"\s*[-–]\s*", "-", val)
                changes[key] = int(val) if re.fullmatch(r"[0-9]+",val) else val
            else:
                changes[key] = val
            edited_row(row,{key:changes[key]})
        except (ValueError,TypeError,OverflowError) as exc:
            raise ValueError(field_error(key)) from exc
    if description != row.get("description",""):
        changes["description"] = description
    edited_row(row,changes)
    return changes

def gnome_dark():
    override = os.environ.get("GTK_THEME","").lower()
    if override:
        return "dark" in override
    try:
        def setting(key):
            return subprocess.check_output(["gsettings","get","org.gnome.desktop.interface",key],
                text=True,stderr=subprocess.DEVNULL,timeout=2).strip().lower()
        scheme = setting("color-scheme")
        if "prefer-dark" in scheme:
            return True
        if "prefer-light" in scheme:
            return False
        return "dark" in setting("gtk-theme")
    except (OSError,subprocess.SubprocessError):
        return False

def palette(dark):
    # Neutral GNOME-inspired colors, accent follows Ubuntu's orange identity.
    if dark:
        return ("#242424","#303030","#484848","#f4f4f4","#b8b8b8","#e95420","#a33b15")
    return ("#fafafa","#ffffff","#deddda","#242424","#646464","#b84217","#f7dfd5")

def native_picker(directory=False, *, title="Seleccionar archivo", initialdir=None,
                  filetypes=(), parent=None):
    """Native GTK chooser through Zenity; cancel never opens a second chooser."""
    from tkinter import filedialog, messagebox
    executable = shutil.which("zenity")
    if executable:
        args = [executable,"--file-selection","--title="+title]
        if directory:
            args.append("--directory")
        if initialdir and Path(initialdir).is_dir():
            args.append("--filename="+str(Path(initialdir))+"/")
        if not directory:
            for label,pattern in filetypes:
                args.append("--file-filter="+label+" | "+pattern)
        try:
            result = subprocess.run(args,capture_output=True,text=True,check=False)
            if result.returncode == 0:
                value = result.stdout.removesuffix("\n")
                if value and Path(value).is_absolute():
                    return value
                return ""
            if result.returncode == 1 and not result.stderr.strip():
                return ""
            if result.returncode == 1:
                # GTK may print warnings even on a normal cancel.
                return ""
            messagebox.showwarning("Selector de archivos","No se pudo abrir el selector GTK.",parent=parent)
            return ""
        except OSError:
            pass
    # Keep a functional fallback outside GNOME or before Zenity is installed.
    opts={"title":title,"parent":parent}
    if initialdir: opts["initialdir"]=initialdir
    if filetypes and not directory: opts["filetypes"]=filetypes
    return (filedialog.askdirectory if directory else filedialog.askopenfilename)(**opts)

def provider_choices(database, budgets):
    """Only show authorized providers with usable configuration, without requests."""
    from gaming_manager_repair import PROVIDERS, credential_ready, worker_base
    config=worker_base(database)/"gamingcloud.ini"
    ready=[]
    for provider in PROVIDERS:
        if provider in budgets:
            try:
                if credential_ready(config,provider):
                    ready.append(provider)
            except (OSError,ValueError):
                continue
    return ready
