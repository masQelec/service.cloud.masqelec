"""Private, read-only LaunchBox index and bounded editorial retrieval (GM-R04)."""
import argparse
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
import unicodedata
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image, ImageOps
from lib import gaming_catalog as c, gaming_navigation as nav
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import private_dir, lock

PLATFORMS = {
    "gba": ("Nintendo Game Boy Advance",), "gbc": ("Nintendo Game Boy Color",),
    "mame": ("Arcade",), "mastersystem": ("Sega Master System",),
    "megadrive": ("Sega Genesis", "Sega Mega Drive"),
    "nes": ("Nintendo Entertainment System",), "snes": ("Super Nintendo Entertainment System",),
}
ROLES = {"logo": "Clear Logo", "screenshot": "Screenshot - Gameplay", "cover": "Box - Front"}
SIZES = {"logo": (600, 240), "cover": (600, 600), "screenshot": (640, 480)}
IMAGE_HOST = "images.launchbox-app.com"
MAX_SOURCE = 32 * 1024**2
REGIONS = {"spain": 0, "europe": 1, "world": 2, "": 3, "north america": 4, "japan": 5}
Image.MAX_IMAGE_PIXELS = 25_000_000


def location():
    return Path.home()/".local/state/masqelec/gaming-manager/launchbox"


def exact(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def canonical(value):
    value = re.sub(r"\s*\((?:esp|es|spain|europe|usa|japan|world)\)\s*$", "", exact(value))
    value = re.sub(r"^(.*),\s*(the|a|an)$", r"\2 \1", value)
    value = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in value if ch.isalnum())


def romkey(value):
    return exact(Path(value).stem if Path(value).suffix.lower() in {".zip",".7z",".nes",".gba",".gbc",".sms",".md",".bin",".sfc",".smc"} else Path(value).name)


def private_file(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1:
        raise ValueError("LAUNCHBOX_PRIVATE_FILE_REQUIRED")


def digest_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024**2), b""):
            h.update(chunk)
    return h.hexdigest()


def records(archive, name):
    info = archive.getinfo(name)
    if info.file_size > 1024**3:
        raise ValueError("LAUNCHBOX_XML_TOO_LARGE")
    with archive.open(info) as f:
        depth = 0
        for event, elem in ET.iterparse(f, events=("start","end")):
            if event == "start":
                depth += 1
                if depth == 1: root = elem
            else:
                if depth == 2:
                    yield elem
                    root.clear()
                depth -= 1


def build_index(archive, expected, target=None):
    target = target or location()
    if digest_file(archive) != expected or not c.SHA.fullmatch(expected):
        raise ValueError("LAUNCHBOX_ARCHIVE_HASH")
    private_dir(target)
    allowed = {p for values in PLATFORMS.values() for p in values}
    with lock(target):
        fd, tmp = tempfile.mkstemp(dir=target, prefix=".index-")
        os.close(fd)
        try:
            with closing(sqlite3.connect(tmp)) as db, zipfile.ZipFile(archive) as z:
                if len(z.namelist()) != len(set(z.namelist())):
                    raise ValueError("LAUNCHBOX_DUPLICATE_ZIP_ENTRY")
                db.executescript("""
                    CREATE TABLE meta (schema INTEGER, sha TEXT);
                    CREATE TABLE games (id TEXT PRIMARY KEY, platform TEXT, name TEXT, overview TEXT);
                    CREATE TABLE names (id TEXT, exact TEXT, canonical TEXT);
                    CREATE TABLE files (platform TEXT, rom TEXT, name TEXT);
                    CREATE TABLE media (id TEXT, role TEXT, file TEXT, region TEXT);
                """)
                for e in records(z,"Metadata.xml"):
                    gid = e.findtext("DatabaseID","")
                    if not re.fullmatch(r"[1-9][0-9]{0,11}",gid): continue
                    if e.tag == "Game" and e.findtext("Platform") in allowed:
                        name = e.findtext("Name","")
                        db.execute("INSERT INTO games VALUES (?,?,?,?)",(gid,e.findtext("Platform"),name,e.findtext("Overview","")))
                        db.execute("INSERT INTO names VALUES (?,?,?)",(gid,exact(name),canonical(name)))
                    elif e.tag == "GameAlternateName":
                        name=e.findtext("AlternateName","")
                        if name: db.execute("INSERT INTO names VALUES (?,?,?)",(gid,exact(name),canonical(name)))
                    elif e.tag == "GameImage" and e.findtext("Type") in ROLES.values():
                        db.execute("INSERT INTO media VALUES (?,?,?,?)",(gid,e.findtext("Type"),e.findtext("FileName",""),e.findtext("Region","")))
                for name in ("Files.xml","Mame.xml"):
                    for e in records(z,name):
                        platform = "Arcade" if name=="Mame.xml" else e.findtext("Platform")
                        file = e.findtext("FileName","")
                        title = e.findtext("Name" if name=="Mame.xml" else "GameName","")
                        if platform in allowed and file and title:
                            db.execute("INSERT INTO files VALUES (?,?,?)",(platform,romkey(file),title))
                db.executescript("""
                    DELETE FROM names WHERE id NOT IN (SELECT id FROM games);
                    DELETE FROM media WHERE id NOT IN (SELECT id FROM games);
                    CREATE INDEX names_exact ON names(exact);
                    CREATE INDEX names_canonical ON names(canonical);
                    CREATE INDEX files_rom ON files(platform,rom);
                    CREATE INDEX media_id ON media(id,role);
                """)
                db.execute("INSERT INTO meta VALUES (1,?)",(expected,))
                count=db.execute("SELECT COUNT(*) FROM games").fetchone()[0]
                if count==0: raise ValueError("LAUNCHBOX_EMPTY_INDEX")
                db.commit()
                if db.execute("PRAGMA quick_check").fetchone()!=("ok",):
                    raise ValueError("LAUNCHBOX_INDEX_CORRUPT")
            if digest_file(archive)!=expected: raise ValueError("LAUNCHBOX_ARCHIVE_CHANGED")
            path=target/"index.sqlite3"
            if path.exists() or path.is_symlink(): private_file(path)
            os.replace(tmp,path)
            return count
        finally:
            Path(tmp).unlink(missing_ok=True)


def ready():
    path=location()/"index.sqlite3"
    try:
        private_file(path)
        with closing(open_index()) as db: archive_sha(db)
        return True
    except (OSError,ValueError,sqlite3.Error):
        return False


def open_index():
    path=location()/"index.sqlite3"
    private_file(path)
    return sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)


def archive_sha(db):
    rows=db.execute("SELECT schema,sha FROM meta").fetchall()
    if len(rows)!=1 or rows[0][0]!=1 or not c.SHA.fullmatch(rows[0][1]):
        raise ValueError("LAUNCHBOX_INDEX_SCHEMA")
    return rows[0][1]


def match(db, platform, title, path, query=None):
    platforms=PLATFORMS.get(platform,())
    if not platforms: return set(), "UNSUPPORTED_PLATFORM"
    placeholders=",".join("?" for _ in platforms)
    def candidates(name, mode):
        value=(exact if mode=="exact" else canonical)(name)
        if not value: return set()
        return {r[0] for r in db.execute(
            f"SELECT DISTINCT games.id FROM games JOIN names ON names.id=games.id WHERE games.platform IN ({placeholders}) AND names.{mode}=?",
            (*platforms,value))}
    by_title=candidates(title,"exact")
    if not by_title: by_title=candidates(title,"canonical")
    by_file=set()
    for (name,) in db.execute(f"SELECT DISTINCT name FROM files WHERE platform IN ({placeholders}) AND rom=?",
                              (*platforms,romkey(path))):
        by_file |= candidates(name,"exact") or candidates(name,"canonical")
    # Conflicting titles and filenames are never automatically selected.
    if by_title and by_file and not by_title & by_file:
        return by_title|by_file,"IDENTITY_REVIEW"
    choices=(by_title & by_file) if by_title and by_file else by_title or by_file
    if query:
        if not re.fullmatch(r"gameid=[1-9][0-9]{0,11}",query):
            raise ValueError("LAUNCHBOX_QUERY_ID_REQUIRED")
        requested=query.split("=")[1]
        # An explicit ID may only disambiguate a supported title/file match.
        if requested not in choices: return choices,"IDENTITY_REVIEW"
        choices={requested}
    return choices, "MATCH" if len(choices)==1 else "AMBIGUOUS" if choices else "NO_MATCH"


class SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u=urllib.parse.urlsplit(newurl)
        if u.scheme!="https" or u.netloc!=IMAGE_HOST:
            raise ValueError("LAUNCHBOX_REDIRECT_REJECTED")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch_image(file, role):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,200}\.(?:png|jpe?g|webp)",file,re.I):
        raise ValueError("LAUNCHBOX_IMAGE_NAME")
    request=urllib.request.Request("https://"+IMAGE_HOST+"/"+urllib.parse.quote(file,safe=""),
                                   headers={"User-Agent":"masQelec-Gaming-Manager/1"})
    with urllib.request.build_opener(SameHost()).open(request,timeout=30) as f:
        raw=f.read(MAX_SOURCE+1)
    if not 0<len(raw)<=MAX_SOURCE: raise ValueError("LAUNCHBOX_IMAGE_SIZE")
    with Image.open(BytesIO(raw)) as opened:
        if opened.format not in {"PNG","JPEG","WEBP"} or getattr(opened,"n_frames",1)!=1:
            raise ValueError("LAUNCHBOX_STATIC_IMAGE_REQUIRED")
        if opened.width*opened.height>25_000_000: raise ValueError("LAUNCHBOX_IMAGE_PIXELS")
        img=ImageOps.exif_transpose(opened)
        alpha="A" in img.getbands() or "transparency" in img.info
        img=img.convert("RGBA" if alpha else "RGB")
        img.thumbnail(SIZES[role],Image.Resampling.LANCZOS)
        buf=BytesIO()
        img.save(buf,format="WEBP",lossless=role!="cover" or alpha,quality=85,method=4)
        data=buf.getvalue()
    descriptor={"sha256":c.digest(data),"bytes":len(data),"type":"image/webp"}
    c.check_media(data,descriptor)
    return descriptor,data


def translation(gid, overview):
    path=location()/"translations-es.json"
    if not path.exists(): return None
    private_file(path)
    doc=c.decode(read_handoff(path.parent,path.name,1024**2))
    if not isinstance(doc,dict) or doc.get("schema")!=1 or not isinstance(doc.get("translations"),dict):
        raise ValueError("LAUNCHBOX_TRANSLATION_SCHEMA")
    row=doc["translations"].get(gid)
    if not row: return None
    if (row.get("source_sha256")!=c.digest(overview.encode()) or row.get("language")!="es-ES"
            or row.get("reviewed") is not True or not nav.text(row.get("text"),4096)
            or exact(row["text"])==exact(overview)):
        return None
    return row["text"]


def retrieve(db, row, path, remaining, query=None, download=fetch_image):
    choices,status=match(db,row["platform"],row["title"],path,query)
    evidence={"status":status,"database_ids":sorted(choices),"archive_sha256":archive_sha(db)}
    patch={"metadata":{},"images":{}}
    objects={}
    if status!="MATCH": return patch,objects,evidence
    gid=next(iter(choices))
    name,overview=db.execute("SELECT name,overview FROM games WHERE id=?",(gid,)).fetchone()
    evidence.update({"database_id":gid,"source_title":name,"media":{},"image_requests":0})
    if "description" in remaining and overview.strip():
        source_sha=c.digest(overview.encode())
        spanish=translation(gid,overview)
        evidence["translation"]={"source_sha256":source_sha,"status":"REVIEWED_ES" if spanish else "PENDING_ES"}
        if spanish: patch["metadata"]["description"]=spanish
    for role,kind in ROLES.items():
        if role not in remaining: continue
        options=db.execute("SELECT file,region FROM media WHERE id=? AND role=?",(gid,kind)).fetchall()
        options=sorted(options,key=lambda e:(REGIONS.get(exact(e[1]),9),e[0]))
        if not options: continue
        file,region=options[0]
        if evidence["image_requests"]: time.sleep(1)
        evidence["image_requests"]+=1
        desc,raw=download(file,role)
        c.check_media(raw,desc)
        objects[c.media_path(desc)]=raw
        patch["images"][role]=desc
        evidence["media"][role]={"file":file,"region":region}
    evidence["status"]="ADDED" if any(patch.values()) else "NO_NEW_FIELDS"
    return patch,objects,evidence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--state",type=Path)
    a=parser.parse_args()
    if a.archive:
        print("LAUNCHBOX_INDEX_GAMES="+str(build_index(a.archive,a.sha256 or "")))
    if a.state:
        from gaming_manager_workspace import read
        from gaming_manager_desktop_model import Library
        from gaming_manager_repair import plan
        doc=read(a.state)
        lib=Library.load(doc["dist"],doc["ref"],doc["public-key"],doc["stage"],doc["database"])
        result=[]
        with closing(open_index()) as db:
            for r in plan(lib):
                ids,status=match(db,r["platform"],r["title"],lib.resolver[r["game"]])
                entry={**r,"database_ids":sorted(ids),"status":status}
                if status=="MATCH":
                    gid=next(iter(ids))
                    image_types={v[0] for v in db.execute("SELECT DISTINCT role FROM media WHERE id=? AND file<>''",(gid,))}
                    entry["recoverable"]=[role for role,kind in ROLES.items() if role in r["missing"] and kind in image_types]
                    if "description" in r["missing"]:
                        original=db.execute("SELECT overview FROM games WHERE id=?",(gid,)).fetchone()[0]
                        if original.strip():
                            entry["recoverable"].append("description")
                            if not translation(gid,original):
                                entry["translation_request"]={"database_id":gid,"source_sha256":c.digest(original.encode()),"original":original}
                result.append(entry)
            print(json.dumps({"archive_sha256":archive_sha(db),"rows":result},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
