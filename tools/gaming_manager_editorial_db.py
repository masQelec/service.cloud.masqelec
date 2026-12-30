"""Reconcile editorial authority without editing either original database.

The pinned worker owns base/state/editorial.sqlite3 and its receipt directory.
Exact equality is the default; explicit editorial equivalence permits only
jobs.updated_at differences on uniquely matched gc_id rows.
"""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat

from gaming_import_transfer import lock, private_dir
from gaming_remote_qualification import STATE
import gaming_manager_workspace as workspace


def runtime_db():
    return Path.home() / "GitHub/gamingcloud-scraper/skyscraper/state/editorial.sqlite3"


def regular(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("EDITORIAL_DATABASE_PATH_UNSAFE")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        raise ValueError("EDITORIAL_DATABASE_PATH_UNSAFE")
    return path


def worker_base(database):
    if database is None or Path(database) != runtime_db():
        raise ValueError("EDITORIAL_DATABASE_NOT_RECONCILED")
    return regular(database).parent.parent


def snapshot(source, dest):
    source = regular(source)
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(dest)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("EDITORIAL_DATABASE_INTEGRITY")


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def compare(a, b):
    with closing(sqlite3.connect(Path(a).resolve().as_uri() + "?mode=ro", uri=True)) as left, \
         closing(sqlite3.connect(Path(b).resolve().as_uri() + "?mode=ro", uri=True)) as right:
        sql = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        schema = left.execute(sql).fetchall()
        if schema != right.execute(sql).fetchall() or any(left.execute("PRAGMA "+p).fetchone() != right.execute("PRAGMA "+p).fetchone() for p in ("user_version","application_id")):
            return {"schema": "DIFFERENT", "identical": False, "editorial_equivalent": False}
        # Exact comparison remains visible in the report. Compare typed values
        # (SQLite INTEGER 1 and REAL 1.0 are not interchangeable here).
        def typed(row):
            return tuple((type(v).__name__, v) for v in row)

        def rows(db, name):
            return Counter(typed(row) for row in db.execute("SELECT * FROM " + ident(name)))

        def jobs_metadata(db):
            cursor = db.execute("SELECT * FROM jobs")
            names = [col[0] for col in cursor.description]
            if "gc_id" not in names or "updated_at" not in names:
                return None
            gc, ts = names.index("gc_id"), names.index("updated_at")
            result = {}
            for row in cursor:
                gid = row[gc]
                if not isinstance(gid, str) or not gid or gid in result:
                    return None
                result[gid] = (typed(row[:ts] + row[ts+1:]), typed((row[ts],)))
            return result

        differences = {}
        timestamp_changes = 0
        equivalent = True
        for kind, name, _, _ in schema:
            if kind != "table":
                continue
            l, r = rows(left, name), rows(right, name)
            d = {"manager_only": sum((l-r).values()), "worker_only": sum((r-l).values()),
                 "manager_rows": sum(l.values()), "worker_rows": sum(r.values())}
            differences[name] = d
            if not d["manager_only"] and not d["worker_only"]:
                continue
            if name != "jobs":
                equivalent = False
                continue
            lm, rm = jobs_metadata(left), jobs_metadata(right)
            if lm is None or rm is None or lm.keys() != rm.keys() or any(
                    lm[gid][0] != rm[gid][0] for gid in lm):
                equivalent = False
                continue
            timestamp_changes = sum(lm[gid][1] != rm[gid][1] for gid in lm)
        return {"schema": "IDENTICAL", "tables": differences,
                "identical": all(not d["manager_only"] and not d["worker_only"] for d in differences.values()),
                "editorial_equivalent": equivalent,
                "allowed_differences": {"jobs.updated_at": timestamp_changes}}


@contextmanager
def exclusive_file(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600:
            raise ValueError("EDITORIAL_LOCK_UNSAFE")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def reconcile(state, audit, *, activate=False, allow_updated_at=False):
    old = workspace.read(state)
    if not old or not old["database"]:
        raise ValueError("EDITORIAL_WORKSPACE_MISSING")
    local = regular(old["database"])
    remote = regular(runtime_db())
    if local == remote:
        return {"already_canonical": True, "activated": False}
    if local != Path(state) / "editorial.sqlite3":
        raise ValueError("EDITORIAL_DATABASE_UNEXPECTED")
    audit = private_dir(Path(audit))
    if audit.resolve() != audit or any(audit.is_relative_to(p) for p in (local.parent, remote.parent)):
        raise ValueError("EDITORIAL_AUDIT_PATH_UNSAFE")
    # Same lock order as the pinned worker: Manager lease, then worker lease.
    # Activation additionally requires the desktop queue to be stopped.
    private_dir(STATE)
    with lock(STATE), exclusive_file(remote.parent / "worker.lock"):
        from contextlib import nullcontext
        with (exclusive_file(Path(state) / "desktop.lock") if activate else nullcontext()):
            if activate:
                for job in Path(state).glob("job-*/job.json"):
                    if json.loads(job.read_text())["status"] not in {"DONE","FAILED","CANCELLED","INTERRUPTED"}:
                        raise ValueError("EDITORIAL_QUEUE_NOT_IDLE")
            snapshot(local, audit / "manager.sqlite3")
            snapshot(remote, audit / "worker.sqlite3")
            report = compare(audit / "manager.sqlite3", audit / "worker.sqlite3")
            report["activated"] = False
            accepted = report["editorial_equivalent"] if allow_updated_at else report["identical"]
            report["accepted"] = accepted
            if activate and accepted:
                workspace.choose(state, old, database=str(remote), database_only=True)
                report["activated"] = True
            return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--activate-identical", action="store_true")
    group.add_argument("--activate-equivalent", action="store_true",
                       help="Explicitly accept only jobs.updated_at differences")
    group.add_argument("--compare-equivalent", action="store_true",
                       help="Compare without changing the workspace pointer")
    args = parser.parse_args()
    os.umask(0o077)
    result = reconcile(args.state, args.audit,
                       activate=args.activate_identical or args.activate_equivalent,
                       allow_updated_at=args.activate_equivalent or args.compare_equivalent)
    print(json.dumps(result, indent=2))
    if not result.get("accepted", result.get("already_canonical", False)):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
