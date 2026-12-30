"""Atomic local workspace pointer. Never publishes or modifies a signed baseline."""
import argparse
from pathlib import Path
import os

from lib import gaming_catalog as c
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import private_dir, lock, record

NAME = "active-library.json"
FIELDS = {"dist", "ref", "public-key", "stage", "database", "generation"}


def read(state):
    try:
        doc = c.decode(read_handoff(Path(state), NAME, 32768))
    except FileNotFoundError:
        return None
    if (not isinstance(doc, dict) or set(doc) != FIELDS
            or not all(isinstance(v, str) for v in doc.values())
            or not c.SHA.fullmatch(doc["generation"])
            or any(v and not Path(v).is_absolute() for k,v in doc.items()
                   if k in {"dist","public-key","stage","database"})):
        raise ValueError("WORKSPACE_POINTER_INVALID")
    return doc


def verified(dist, ref, public_key, stage=None, database=None):
    from gaming_manager_desktop_model import Library
    doc = {"dist": str(Path(dist).resolve(strict=True)), "ref": ref,
           "public-key": str(Path(public_key).resolve(strict=True)),
           "stage": str(Path(stage).resolve(strict=True)) if stage else "",
           "database": str(Path(database).resolve(strict=True)) if database else ""}
    lib = Library.load(doc["dist"],ref,doc["public-key"],doc["stage"] or None,doc["database"] or None)
    doc["generation"] = lib.manifest["generation"]
    return doc


def activate(state, expected, dist, ref, public_key, stage=None, database=None, *, required_doc=None):
    """CAS complete pointer, including database and baseline; verify before commit."""
    state = private_dir(Path(state))
    new = verified(dist, ref, public_key, stage, database)
    if required_doc is not None and new != required_doc:
        raise ValueError("WORKSPACE_DATABASE_ONLY_CHANGED")
    with lock(state):
        if read(state) != expected:
            raise ValueError("WORKSPACE_CHANGED")
        record(state,new,NAME)
    return new


def choose(state, expected, *, database_only=False, **changes):
    if expected is None:
        raise ValueError("WORKSPACE_NOT_INITIALIZED")
    if database_only and set(changes) != {"database"}:
        raise ValueError("WORKSPACE_DATABASE_ONLY_CHANGED")
    current = {**expected, **changes}
    return activate(state,expected,current["dist"],current["ref"],current["public-key"],
                    current["stage"],current["database"], required_doc=current if database_only else None)


def check_submission(state, action, fields):
    old = read(state)
    if old is None:
        if action == "native-release": raise ValueError("WORKSPACE_NOT_INITIALIZED")
        return None
    if action == "native-release":
        if any(str(fields.get(k) or "") != old[k] for k in ("ref","generation","stage","dist","public-key")) or Path(fields["state"]).resolve()!=Path(state).resolve():
            raise ValueError("WORKSPACE_CHANGED")
    if action in {"edit","seal","scrape","scrape-one","scrape-repair","withdraw-plan"}:
        if any(str(fields[k]) != old[k] for k in ("ref","generation","stage","dist","public-key")):
            raise ValueError("WORKSPACE_CHANGED")
    if action in {"scrape","scrape-repair","scraper-preview"}:
        if str(fields.get("database") or "") != old["database"] or not old["database"]:
            raise ValueError("EDITORIAL_DATABASE_CHANGED")
    if action == "catalog":
        if str(fields.get("previous-stage") or "") != old["stage"]:
            raise ValueError("WORKSPACE_CHANGED")
    if action in {"catalog","manifest","batch","publish"}:
        if any(str(fields[k]) != old[k] for k in ("dist","public-key")):
            raise ValueError("WORKSPACE_CHANGED")
        if action in {"catalog","manifest","batch","publish"} and str(fields["ref"]) != old["ref"]:
            raise ValueError("WORKSPACE_CHANGED")
    return old


def complete_edit(state, row, output):
    old = row.get("workspace")
    if old is None:
        return
    report = c.decode(read_handoff(output,"report.json",65536))
    if report.get("previous_generation") != old["generation"]:
        raise ValueError("EDIT_GENERATION_CHANGED")
    # Idempotence if the worker died after writing the pointer.
    active = read(state)
    if active and active["stage"] == str(output) and active["generation"] == report["candidate"]["generation"]:
        return
    choose(state,old,stage=str(output))


def recover(state, dist, ref, public_key, stage, database, baseline_stage, expected_games, expected_titles):
    """Copy only the selected, validated candidate to permanent storage.
    Old histories are left intact; never replay their commands.
    """
    import sqlite3
    import shutil
    import tempfile
    from lib import gaming_media_store, gaming_navigation as nav
    from gaming_manager_desktop_model import Library
    from gaming_ubuntu_stage import write_file
    state=Path(state)
    state.parent.mkdir(parents=True,exist_ok=True)
    private_dir(state)
    existing=read(state)
    if existing is not None:
        current=verified(existing["dist"],existing["ref"],existing["public-key"],existing["stage"],existing["database"])
        if existing!=current:
            raise ValueError("EXISTING_WORKSPACE_INVALID")
        return existing
    old=Library.load(dist,ref,public_key,baseline_stage,database)
    latest=Library.load(dist,ref,public_key,stage,database)
    if (len(latest.games)!=expected_games or latest.resolver!=old.resolver
            or latest.games.keys()!=old.games.keys()
            or any(latest.games[g]["resource_revision"]!=old.games[g]["resource_revision"] for g in old.games)
            or sum(latest.games[g]["title"]!=old.games[g]["title"] for g in old.games)!=expected_titles):
        raise ValueError("RECOVERY_EXPECTATIONS_FAILED")
    library=private_dir(state/"library")
    final=library/latest.manifest["generation"]
    # Rebuild from bounded, verified files, not a recursive copy of unknown entries.
    if not final.exists():
        temp=Path(tempfile.mkdtemp(prefix=".recover-",dir=library))
        try:
            for name,limit in (("candidate.json",4096),("report.json",65536),("mapping.json",32*1024**2),
                               (nav.object_path(latest.manifest),nav.LIMIT),(nav.resolver_path(latest.manifest),nav.LIMIT)):
                write_file(temp,name,read_handoff(latest.stage,name,limit))
            indexed={"games":latest.games}
            for image in gaming_media_store.descriptors(indexed).values():
                path=c.media_path(image)
                if path not in latest.baseline.paths:
                    write_file(temp,path,c.check_media(read_handoff(latest.stage,path,c.MEDIA_LIMIT),image))
            Library.load(dist,ref,public_key,temp,database)
            os.rename(temp,final)
        finally:
            if temp.exists():
                shutil.rmtree(temp)
    candidate=Library.load(dist,ref,public_key,final,database)
    if candidate.manifest!=latest.manifest or candidate.games!=latest.games:
        raise ValueError("RECOVERED_CANDIDATE_MISMATCH")
    for image in gaming_media_store.descriptors({"games":candidate.games}).values():
        path=c.media_path(image)
        if path not in candidate.baseline.paths:
            c.check_media(read_handoff(final,path,c.MEDIA_LIMIT),image)
    db=state/"editorial.sqlite3"
    if database:
        if not db.exists():
            fd,tmp=tempfile.mkstemp(prefix=".editorial-",dir=state)
            os.close(fd)
            try:
                from contextlib import closing
                with closing(sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro",uri=True)) as src:
                    with closing(sqlite3.connect(tmp)) as dst:
                        src.backup(dst)
                        if dst.execute("PRAGMA integrity_check").fetchone()!=("ok",):
                            raise ValueError("RECOVERED_DATABASE_INTEGRITY")
                os.replace(tmp,db)
            finally:
                Path(tmp).unlink(missing_ok=True)
        if latest.statuses!=Library.load(dist,ref,public_key,final,db).statuses:
            raise ValueError("RECOVERED_DATABASE_MISMATCH")
    return activate(state,None,dist,ref,public_key,final,db if database else None)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state",required=True,type=Path)
    p.add_argument("--dist",required=True)
    p.add_argument("--ref",required=True)
    p.add_argument("--public-key",required=True)
    p.add_argument("--stage",required=True)
    p.add_argument("--database")
    p.add_argument("--expect-games",type=int)
    p.add_argument("--baseline-stage")
    p.add_argument("--expect-titles",type=int)
    a=p.parse_args()
    if a.baseline_stage:
        if a.expect_games is None or a.expect_titles is None:
            p.error("Recovery requires expected games and title changes")
        doc=recover(a.state,a.dist,a.ref,a.public_key,a.stage,a.database,a.baseline_stage,a.expect_games,a.expect_titles)
        print("ACTIVE_GENERATION="+doc["generation"])
        print("RECOVERY_VERIFIED=PASS")
        print("PUBLICATION=NO")
        return
    from gaming_manager_desktop_model import Library
    lib=Library.load(a.dist,a.ref,a.public_key,a.stage,a.database)
    if a.expect_games is not None and len(lib.games)!=a.expect_games:
        raise ValueError("RECOVERY_GAME_COUNT_CHANGED")
    a.state.parent.mkdir(parents=True,exist_ok=True)
    old=read(a.state) if a.state.exists() else None
    if old is not None:
        # Never overwrite previously saved edits from an installer.
        if old != verified(a.dist,a.ref,a.public_key,a.stage,a.database):
            raise ValueError("EXISTING_WORKSPACE_PRESERVED")
        print("WORKSPACE_ALREADY_INITIALIZED")
        return
    doc=activate(a.state,None,a.dist,a.ref,a.public_key,a.stage,a.database)
    print("GAMES="+str(len(lib.games)))
    print("ACTIVE_GENERATION="+doc["generation"])
    print("PUBLICATION=NO")


if __name__=="__main__":
    os.umask(0o077)
    main()
