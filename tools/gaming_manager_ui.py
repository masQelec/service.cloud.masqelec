"""Desktop-only input and GNOME integration; no catalog schema changes."""
from datetime import date
from pathlib import Path
import math
import re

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
