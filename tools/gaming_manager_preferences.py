"""Private desktop preferences and verified local results, independent of GTK."""
from pathlib import Path
import stat
import os
import subprocess
from lib import gaming_catalog as c
from lib.gaming_catalog_runtime import read_handoff
from lib.gaming_storage import read_private
from lib.gaming_runtime_evidence_export import private_read
from lib.rclone_two_mount_journal import _replace_private
from gaming_manager_desktop_model import batch_dirs
from gaming_ubuntu_stage import GitBaseline, validate_baseline, native_port
from gaming_ubuntu_download import pinned_public

NAME = "desktop-preferences.json"

def defaults():
    return {"key_directory": str(Path.home()/".local/share/masqelec/gamingcloud/keys"),
            "batch_root": "", "reference_link_bps": 100000000}

def validate(doc):
    if (type(doc) is not dict or set(doc)!=set(defaults()) or
        any(type(doc[k]) is not str or (doc[k] and not Path(doc[k]).is_absolute())
            for k in ("key_directory","batch_root")) or not doc["key_directory"] or
        type(doc["reference_link_bps"]) is not int or not 1<=doc["reference_link_bps"]<=10**10):
        raise ValueError("DESKTOP_PREFERENCES_INVALID")
    return doc

def load(state):
    try:
        return validate(c.decode(private_read(Path(state)/NAME,16384)))
    except FileNotFoundError:
        return defaults()

def save(state,doc):
    path=Path(state)/NAME
    if os.path.lexists(path):private_read(path,16384)
    _replace_private(path,c.encode(validate(doc)))

def signing_directory(directory, public_path, forbidden=()):
    path=Path(directory)
    if not path.is_absolute() or path.resolve(strict=True)!=path:
        raise ValueError("SIGNING_KEY_DIRECTORY_UNSAFE")
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)!=0o700:
        raise ValueError("SIGNING_KEY_DIRECTORY_UNSAFE")
    if any(path.is_relative_to(Path(p).resolve()) for p in forbidden if p):
        raise ValueError("SIGNING_KEY_DIRECTORY_UNSAFE")
    raw=read_private(path/"navigation-signing.pem")
    public=pinned_public(public_path)
    proc=subprocess.run(["/usr/bin/openssl","pkey","-inform","PEM","-pubout","-passin","pass:"],
                        input=raw,capture_output=True,timeout=5)
    if proc.returncode or proc.stdout!=public:
        raise ValueError("SIGNING_KEY_MISMATCH")
    return path

def result_report(state,jid):
    return c.decode(read_handoff(Path(state)/jid/"result","report.json",16*1024**2))

def verified_seal(state,rows,lib,pointer):
    """Only a successful exact-generation seal, with actual Git authentication."""
    for jid,row in sorted(rows.items(),key=lambda x:x[1]["created"],reverse=True):
        if row.get("action")!="seal" or row.get("status")!="DONE": continue
        old=row.get("workspace") or {}
        if any(old.get(k)!=pointer[k] for k in ("dist","public-key","generation")): continue
        try:
            r=result_report(state,jid)
            if (r.get("signed") is not True or r.get("published") is not False
                or r.get("candidate")!=lib.manifest or r.get("parent")!=old.get("ref")):
                continue
            if pointer["ref"] not in (r["parent"],r["commit"]): continue
            public=pinned_public(pointer["public-key"])
            base=GitBaseline(pointer["dist"],r["parent"]);signed=GitBaseline(pointer["dist"],r["commit"])
            m,index,resolver=validate_baseline(signed,public)
            old,_,_=validate_baseline(base,public)
            if native_port(base,old,public)!=native_port(signed,m,public):continue
            from gaming_manager_publish import git
            if git(pointer["dist"],"rev-list","--parents","-n","1",r["commit"]).decode().split()!=[r["commit"],r["parent"]]:
                continue
            if m==lib.manifest and index["games"]==lib.games and resolver["paths"]==lib.resolver:
                return r
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
            continue
    return None

def discover_batches(state,rows,pointer,root=""):
    """Recover durable scrape deliveries, not arbitrary historical worker runs.
    Only exact workspace submissions, plus an explicitly configured batch root.
    Existing backend validates the contents and resource revisions before inclusion.
    """
    out=[]
    if root: out.extend(batch_dirs(root))
    for jid,row in sorted(rows.items(),key=lambda x:x[1]["created"]):
        if row.get("action")!="scrape" or row.get("status") not in {"DONE","FAILED"}: continue
        old=row.get("workspace") or {}
        if any(old.get(k)!=pointer[k] for k in ("dist","ref","public-key","generation","database")): continue
        try:
            report=result_report(state,jid)
            if report.get("published") is not False or report.get("database")!=pointer["database"]: continue
            for name in report["batches"]:
                out.extend(batch_dirs(name))
        except (OSError,ValueError,KeyError,TypeError): continue
    return list(dict.fromkeys(out))

def edit_committed(state,jid,row):
    if row.get("status")!="DONE": return False
    from gaming_manager_workspace import read
    p=read(state)
    r=result_report(state,jid)
    return bool(p and p["stage"]==str(Path(state)/jid/"result") and
                p["generation"]==r["candidate"]["generation"])

def port_matches(lib,gid,port):
    from lib import gaming_native_navigation as nn, native_port_manifest as native
    native.validate_structure(port)
    if (gid not in lib.games or lib.state(gid)!="NATIVE" or
        nn.game_id(lib.manifest["library"],port["port_id"],port["variant"])!=gid or
        lib.games[gid]["resource_revision"]!=port["revision"]):
        raise ValueError("PORT_SELECTION_MISMATCH")
