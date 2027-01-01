"""P5: private Manager evidence ledger. Trust pins are supplied out of band."""
import os
import sqlite3
import stat
from pathlib import Path
from contextlib import contextmanager

from lib import gaming_runtime_evidence_export as ex
from lib import native_port_manifest as native

KEYS = {"generation","descriptor_sha256","game_id","manifest_digest","variant",
        "port_digest","port_id","resource_revision","profile_revision","image_sha256",
        "image_bytes","block_bytes","verity_root_hash","target","engine"}
MAX_RECORDS = 256
MAX_TOTAL = 256 * 1024**2
DB = "runtime-evidence-v1.sqlite3"


def binding(report):
    return {k: report["identity"][k] for k in KEYS}


def authenticate(raw, credentials, pins):
    # Untrusted header selects an already allowlisted credential, never a secret.
    env = ex.decode(raw, ex.MAX_BYTES)
    try:
        provenance = env["body"]["provenance"]
        key = (provenance["producer_id"], provenance["key_id"])
    except (KeyError,TypeError):
        raise ValueError("MANAGER_EVIDENCE_HEADER") from None
    ex.require(all(type(k) is str and ex.LABEL.fullmatch(k) for k in key),
               "MANAGER_EVIDENCE_HEADER")
    ex.require(key in credentials, "MANAGER_UNKNOWN_PRODUCER_KEY")
    eid, body = ex.verify(raw, credentials[key])
    ident = binding(body["report"])
    pin=ex.canonical({"producer_id":key[0],"identity":ident})
    ex.require(any(ex.canonical(p)==pin for p in pins),
               "MANAGER_UNTRUSTED_BINDING")
    return eid, body


def private_dir(folder):
    folder = Path(folder)
    ex.private_profile(folder)
    ex.require(stat.S_IMODE(folder.stat().st_mode)==0o700, "MANAGER_EVIDENCE_DIRECTORY")
    return folder


def check_file(path):
    info=path.lstat()
    ex.require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
               and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,
               "MANAGER_EVIDENCE_DATABASE")


@contextmanager
def ledger(folder):
    path=private_dir(folder)/DB
    try:
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    check_file(path)
    for suffix in ("-journal","-wal","-shm"):
        side=Path(str(path)+suffix)
        if side.exists() or side.is_symlink(): check_file(side)
    db=sqlite3.connect(path,timeout=10)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        ex.require(db.execute("PRAGMA journal_mode=DELETE").fetchone()[0]=="delete",
                   "MANAGER_LEDGER_MODE")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS evidence (
            id TEXT PRIMARY KEY, report_sha TEXT UNIQUE NOT NULL, raw BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS drafts (
            id TEXT PRIMARY KEY, raw BLOB NOT NULL)""")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def import_report(folder, raw, credentials, pins, *, delivered=False):
    eid, body=authenticate(raw,credentials,pins)
    digest=body["report_sha256"]
    with ledger(folder) as db:
        row=db.execute("SELECT report_sha,raw FROM evidence WHERE id=?",(eid,)).fetchone()
        if row is not None:
            ex.require(row==(digest,raw),"MANAGER_EVIDENCE_ID_CONFLICT")
            status="EXISTS"
        else:
            ex.require(not db.execute("SELECT 1 FROM evidence WHERE report_sha=?",(digest,)).fetchone(),
                       "MANAGER_DUPLICATE_REPORT")
            count,total=db.execute("SELECT count(*),coalesce(sum(length(raw)),0) FROM evidence").fetchone()
            ex.require(count<MAX_RECORDS and total+len(raw)<=MAX_TOTAL,"MANAGER_EVIDENCE_QUOTA")
            db.execute("INSERT INTO evidence VALUES (?,?,?)",(eid,digest,raw))
            status="IMPORTED"
        if delivered:
            # First successful SSH delivery only; retries never alter the timestamp.
            db.execute("CREATE TABLE IF NOT EXISTS delivery_receipts (id TEXT PRIMARY KEY, received_at TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO delivery_receipts VALUES (?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",(eid,))
    return {"status":status,"evidence_id":eid,"report_sha256":digest,"quality":body["quality"],
            "provenance":body["provenance"]}


def verified_reports(db, credentials, pins):
    # Re-authenticate every stored record, including metadata, on review.
    for eid,digest,raw in db.execute("SELECT id,report_sha,raw FROM evidence ORDER BY id"):
        actual,body=authenticate(raw,credentials,pins)
        ex.require((actual,body["report_sha256"])==(eid,digest),"MANAGER_LEDGER_CORRUPT")
        yield body


def credentials_map(rows):
    result={}
    ex.require(type(rows) is list and 0<len(rows)<=64,"MANAGER_KEYS")
    secrets=set()
    for row in rows:
        producer,key,secret=ex.credentials(row)
        ex.require((producer,key) not in result and secret not in secrets,"MANAGER_DUPLICATE_KEY")
        result[producer,key]=row
        secrets.add(secret)
    return result

