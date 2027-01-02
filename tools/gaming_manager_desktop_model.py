"""Desktop read-only adapters for R26. No second import/editorial engine."""
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

from lib import gaming_catalog as c, gaming_navigation as nav
from lib.gaming_catalog_runtime import read_handoff
from lib.rclone_two_mount_journal import _replace_private
from gaming_ubuntu_stage import preview_resolver, GitBaseline, validate_baseline
from gaming_ubuntu_download import pinned_public
from gaming_import_transfer import fingerprint, private_dir
from gaming_import import safe_destination, destination_platform
from gaming_remote_qualification import MOUNT

PLANNER_SHA = "28daf3b7dd0a305e9dee1f103938f119537666e910d131ac00d1a07d37960432"

STATUS = {"READY": "Completo", "INCOMPLETE": "Incompleto", "NEW": "Nuevo",
          "CHANGED": "Modificado", "RUNNING": "En curso", "REMOVED": "Retirado",
          "STALE": "Revisión antigua", "NATIVE": "Port nativo", "UNKNOWN": "Sin estado"}
TASKS = {"plan": "Plan de importación", "catalog": "Catálogo incremental",
         "scraper-preview": "Plan editorial", "manifest": "Manifiestos",
         "import": "Importar a GamingCloud", "edit": "Corrección editorial",
         "seal": "Firmar candidato local", "scrape": "Scraping de novedades",
         "scrape-one": "Scraping individual", "scrape-repair": "Completar fichas (multiproveedor)", "withdraw-plan": "Plan de retirada",
         "native-draft": "Preparar port nativo SMG", "native-seal": "Firmar catálogo nativo local", "native-release": "Preparar catálogo firmado con SMG", "batch": "Manifiestos pendientes / todos", "publish": "Publicar catálogo y manifiestos"}
TASKS["import-flow"]="Importación y metadatos"
PORT_TASKS = {"port-profile", "port-evidence-cycle", "port-galaxy-check", "port-import"}
TASKS.update({"port-import":"Preparar port local","port-profile":"Perfil automático de port",
              "port-evidence-cycle":"Importar evidencias y optimizar perfil",
              "port-galaxy-check":"Comprobar Galaxy sin reconstruir"})
TERMINAL = {"DONE", "FAILED", "CANCELLED", "INTERRUPTED"}
PLAN_STATES = {"NEW", "IDENTICAL", "CONFLICT", "REVIEW_DEPENDENCIES", "REVIEW_FORMAT"}


def fail(code):
    raise ValueError(code)


def json_at(root, name, limit=nav.LIMIT):
    return c.decode(read_handoff(root, name, limit))


def open_database(path):
    if path is None:
        return {}
    path = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("SELECT gc_id,resource_revision,processed_revision,status FROM jobs").fetchmany(
            nav.MAX_ENTRIES + 1)
    if len(rows) > nav.MAX_ENTRIES:
        fail("SQLITE_ROW_LIMIT")
    return {gid: (revision, processed, status) for gid, revision, processed, status in rows}


@dataclass
class Library:
    manifest: dict
    games: dict
    resolver: dict
    statuses: dict
    stage: Path | None
    baseline: object
    mapping: Path | None

    @classmethod
    def load(cls, dist, ref, public_key, stage=None, database=None):
        baseline = GitBaseline(Path(dist), ref)
        return cls.load_verified(baseline, pinned_public(public_key), stage, database)

    @classmethod
    def load_verified(cls, baseline, public, stage=None, database=None):
        m, indexed, resolved = validate_baseline(baseline, public)
        mapping = None
        if stage:
            root = Path(stage).resolve(strict=True)
            candidate = nav.manifest(read_handoff(root, "candidate.json", 4096))
            # Compare with the real signed baseline, never promote a local preview.
            report = json_at(root, "report.json", 64 * 1024)
            if (report.get("baseline") != m or report.get("candidate") != candidate
                    or report.get("signed") is not False or report.get("published") is not False):
                fail("PREVIEW_BASELINE_MISMATCH")
            if candidate["revision"] != m["revision"] + int(candidate["generation"] != m["generation"]):
                fail("PREVIEW_REVISION_MISMATCH")
            raw = read_handoff(root, nav.object_path(candidate), nav.LIMIT)
            new = nav.validate_index(c.checked_bytes(raw, candidate["bytes"], candidate["generation"], nav.LIMIT))
            resolver = preview_resolver(candidate, new, json_at(root, nav.resolver_path(candidate)), indexed)
            if not indexed["games"].keys() <= new["games"].keys():
                fail("PREVIEW_MISSING_IDENTITIES")
            if any(resolver["paths"][gid] != path for gid, path in resolved["paths"].items()):
                fail("PREVIEW_IDENTITY_CHANGED")
            map_doc = json_at(root, "mapping.json", 32 * 1024**2)
            expected = {path: {"gc_id": gid, "resource_revision": new["games"][gid]["resource_revision"]}
                        for gid, path in resolver["paths"].items()}
            if (set(map_doc) != {"library", "generation", "games"} or
                    map_doc["library"] != nav.LIBRARY or not c.SHA.fullmatch(map_doc["generation"])
                    or map_doc["games"] != expected):
                fail("PREVIEW_MAPPING_MISMATCH")
            m, indexed, resolved = candidate, new, resolver
            stage, mapping = root, root / "mapping.json"
        return cls(m, indexed["games"], resolved["paths"], open_database(database),
                   stage, baseline, mapping)

    def worker_state(self, gid):
        if gid in self.games and gid not in self.resolver:
            return "NATIVE"
        status = self.statuses.get(gid)
        if not status:
            return "UNKNOWN"
        revision, processed, state = status
        current = self.games[gid].get("resource_revision")
        if revision != current or (state == "READY" and processed != current):
            return "STALE"
        return state if state in STATUS else "UNKNOWN"

    def missing_editorial(self, gid):
        row=self.games[gid]
        # Same policy as multiprovider repair: description and three images.
        absent=sorted(nav.MEDIA-set(row["images"]))
        if not row.get("description","").strip(): absent.append("description")
        return absent

    def state(self, gid):
        if gid in self.games and gid not in self.resolver:
            return "NATIVE"
        if gid not in self.games:
            return "UNKNOWN"
        return "INCOMPLETE" if self.missing_editorial(gid) else "READY"

    def display_status(self,gid):
        status=self.state(gid)
        if status=="NATIVE":
            return STATUS[status]+" · "+STATUS["INCOMPLETE" if self.missing_editorial(gid) else "READY"]
        return STATUS[status]

    def counts(self):
        return Counter(self.state(gid) for gid in self.games)

    def select(self, text="", platform="", state="", missing_media=False):
        query = text.casefold().strip()
        rows = []
        for gid, row in self.games.items():
            status = self.state(gid)
            if platform and platform != row["platform"]:
                continue
            if state and state != status:
                continue
            if missing_media and set(row["images"]) == nav.MEDIA:
                continue
            if query and query not in (row["title"] + " " + self.resolver.get(gid, "Port nativo") + " " + gid).casefold():
                continue
            rows.append(gid)
        return sorted(rows, key=lambda gid: (self.games[gid]["title"].casefold(), gid))

    def image(self, gid, role):
        image = self.games[gid]["images"].get(role)
        if not image:
            return None
        path = c.media_path(image)
        # A corrupt staged image never falls back to another source.
        if self.stage:
            try:
                raw = read_handoff(self.stage, path, c.MEDIA_LIMIT)
            except FileNotFoundError:
                raw = self.baseline.read(path, c.MEDIA_LIMIT)
        else:
            raw = self.baseline.read(path, c.MEDIA_LIMIT)
        if raw is None:
            fail("MEDIA_NOT_AVAILABLE")
        return c.check_media(raw, image)


def batch_dirs(root):
    root = Path(root).resolve(strict=True)
    candidates = [root] if c.SHA.fullmatch(root.name) else sorted(root.iterdir())
    result = []
    for path in candidates:
        if c.SHA.fullmatch(path.name):
            if path.is_symlink() or not path.is_dir() or not (path / "editorial.json").is_file():
                fail("BATCH_PATH_INVALID")
            result.append(path)
    if not result:
        fail("NO_C13_BATCHES")
    return result


def import_review(path):
    doc = json_at(Path(path), "plan.json", 64 * 1024**2)
    if (doc.get("schema") != 2 or doc.get("transfer_authorized") is not False
            or doc.get("publication_authorized") is not False or not isinstance(doc.get("files"), list)):
        fail("INVALID_PLAN")
    rows = doc["files"]
    if len(rows) > nav.MAX_ENTRIES or any(r["state"] not in PLAN_STATES for r in rows):
        fail("INVALID_PLAN_ROWS")
    for row in rows:
        if (set(row) != {"source", "destination", "platform", "state", "size", "sha256"}
                or not isinstance(row["source"], str) or not Path(row["source"]).is_absolute()
                or not isinstance(row["size"], int) or isinstance(row["size"], bool) or row["size"] <= 0
                or not c.SHA.fullmatch(row["sha256"])
                or destination_platform(safe_destination(row["destination"])) != row["platform"]):
            fail("INVALID_PLAN_ROW")
    return rows, Counter(r["state"] for r in rows), fingerprint(doc)


def command(action, fields, output, *, executable=sys.executable):
    """Fixed command grammar. No arbitrary CLI, shell, signing or write actions."""
    fields = dict(fields)
    cmd = [executable, str(Path(__file__).with_name("gaming_manager.py")), action]
    def take(key):
        value = fields.pop(key)
        if not isinstance(value, (str, Path)) or not str(value) or "\0" in str(value):
            fail("INVALID_JOB_FIELD")
        return str(value)
    def option(key):
        cmd.extend(["--" + key, take(key)])
    if action == "plan":
        option("source")
        if fields.get("platform"):
            if not nav.PLATFORM.fullmatch(fields["platform"]):
                fail("INVALID_PLATFORM")
            option("platform")
        else:
            fields.pop("platform", None)
    elif action in {"catalog", "manifest"}:
        for key in ("dist", "ref", "public-key"):
            option(key)
        if not re.fullmatch(r"[a-f0-9]{40}", cmd[cmd.index("--ref")+1]):
            fail("INVALID_BASELINE_REF")
        if action == "catalog":
            cmd.append("--preview-rw")
            if fields.get("previous-stage"):
                option("previous-stage")
            else:
                fields.pop("previous-stage",None)
            batches = fields.pop("batches", [])
            if not isinstance(batches, (tuple, list)):
                fail("INVALID_BATCH_LIST")
            for batch in batches:
                if not isinstance(batch, (Path, str)) or not str(batch) or "\0" in str(batch):
                    fail("INVALID_BATCH_PATH")
                cmd.extend(["--batch", str(batch)])
        else:
            option("policy")
            if not c.SHA.fullmatch(str(fields.get("policy-sha256", ""))):
                fail("INVALID_POLICY_SHA")
            option("policy-sha256")
            gids = fields.pop("games")
            if not isinstance(gids, (tuple, list)) or not 0 < len(gids) <= nav.MAX_ENTRIES or len(set(gids)) != len(gids):
                fail("INVALID_GAME_SELECTION")
            if fields.get("signing-key"):
                if fields.pop("approved",False) is not True:
                    fail("EXPLICIT_SIGN_APPROVAL_REQUIRED")
                option("signing-key")
                cmd.append("--authorize-sign")
            for gid in gids:
                if not re.fullmatch(r"gc-[a-f0-9]{32}", gid):
                    fail("INVALID_GAME_SELECTION")
                cmd.extend(["--game", gid])
    elif action == "import-flow":
        cmd[1] = str(Path(__file__).with_name("gaming_manager_import_flow.py"))
        for key in ("state","request","request-sha256"): option(key)
        if not c.SHA.fullmatch(cmd[-1]): fail("FLOW_REQUEST_CHANGED")
    elif action in PORT_TASKS:
        cmd[1] = str(Path(__file__).with_name("gaming_manager_port_tasks.py"))
        for key in ("state","request","request-sha256"):
            option(key)
        if not c.SHA.fullmatch(cmd[-1]):
            fail("PORT_REQUEST_SHA")
    elif action == "native-draft":
        cmd[1] = str(Path(__file__).with_name("gaming_native_prepare.py"))
        option("inventory")
    elif action == "native-release":
        cmd[1] = str(Path(__file__).with_name("gaming_native_release.py"))
        if fields.pop("approved",False) is not True: fail("EXPLICIT_SIGN_APPROVAL_REQUIRED")
        for key in ("dist","ref","public-key","generation","state","inventory","signing-key"): option(key)
        if fields.get("stage"):
            option("stage")
        else:
            fields.pop("stage",None)
        if not re.fullmatch(r"[a-f0-9]{40}", cmd[cmd.index("--ref")+1]) or not c.SHA.fullmatch(cmd[cmd.index("--generation")+1]):
            fail("INVALID_BASELINE_REF")
        cmd.append("--authorize-sign")
    elif action == "native-seal":
        cmd[1] = str(Path(__file__).with_name("gaming_native_catalog_prepare.py"))
        if fields.pop("approved",False) is not True: fail("EXPLICIT_SIGN_APPROVAL_REQUIRED")
        for key in ("dist","ref","public-key","inventory","signing-key"): option(key)
        if not re.fullmatch(r"[a-f0-9]{40}", cmd[cmd.index("--ref")+1]): fail("INVALID_BASELINE_REF")
        cmd.append("--authorize-sign")
    elif action in {"batch","publish"}:
        cmd[1] = str(Path(__file__).with_name("gaming_manager_"+action+".py"))
        # These entry points accept options only, not a subcommand.
        for key in ("dist","ref","public-key"): option(key)
        if not re.fullmatch(r"[a-f0-9]{40}", cmd[cmd.index("--ref")+1]):
            fail("INVALID_BASELINE_REF")
        if action=="publish":
            if fields.pop("approved",False) is not True: fail("EXPLICIT_PUBLISH_APPROVAL_REQUIRED")
            option("parent")
            if fields.get("batch"):
                option("batch"); option("policy"); option("policy-sha256")
            if fields.pop("compatible-active-consumers",False) is True:
                cmd.append("--compatible-active-consumers")
            cmd.append("--authorize-publish")
        else:
            option("policy"); option("policy-sha256")
            if fields.pop("pending",False): cmd.append("--pending")
            if fields.get("signing-key"):
                if fields.pop("approved",False) is not True: fail("EXPLICIT_SIGN_APPROVAL_REQUIRED")
                option("signing-key"); cmd.append("--authorize-sign")
    elif action in {"import","edit","seal","scrape","scrape-one","scrape-repair","withdraw-plan"}:
        cmd[1] = str(Path(__file__).with_name("gaming_manager_operations.py"))
        if action == "import":
            if fields.pop("approved",False) is not True:
                fail("EXPLICIT_IMPORT_APPROVAL_REQUIRED")
            for key in ("plan","sha256"):
                option(key)
            if "probe" in fields: # historical queued/CLI clients
                option("probe")
            cmd.extend(["--authorize-import","--confirm-exclusive-account-writer"])
        else:
            for key in ("dist","ref","public-key","stage","generation"):
                if key=="stage" and action in {"edit","scrape-one","scrape-repair"} and fields.get(key)=="":
                    fields.pop(key)
                else: option(key)
            if action=="edit":
                for key in ("request","request-sha256"): option(key)
            elif action=="seal":
                if fields.pop("approved",False) is not True:
                    fail("EXPLICIT_SIGN_APPROVAL_REQUIRED")
                option("key-directory")
                cmd.append("--authorize-sign")
            elif action=="withdraw-plan":
                option("games")
            elif action=="scrape-repair":
                if fields.pop("approved",False) is not True:
                    fail("EXPLICIT_SCRAPE_APPROVAL_REQUIRED")
                for key in ("worker","database","provider","limit"): option(key)
                for key in ("games","query","native-platform"):
                    if fields.get(key): option(key)
                    else: fields.pop(key,None)
                cmd.append("--authorize-scrape")
            elif action=="scrape-one":
                if fields.pop("approved",False) is not True:
                    fail("EXPLICIT_SCRAPE_APPROVAL_REQUIRED")
                for key in ("worker","game","query"): option(key)
                cmd.append("--authorize-scrape")
            else:
                if fields.pop("approved",False) is not True:
                    fail("EXPLICIT_SCRAPE_APPROVAL_REQUIRED")
                for key in ("worker","limit","database"): option(key)
                if fields.get("platform"): option("platform")
                else: fields.pop("platform",None)
                cmd.append("--authorize-scrape")
    elif action == "scraper-preview":
        planner = Path(fields["planner"]).resolve(strict=True)
        if planner.stat().st_size > 1024**2 or c.digest(planner.read_bytes()) != PLANNER_SHA:
            fail("PLANNER_NOT_PINNED")
        fields["planner"] = planner
        for key in ("planner", "database", "mapping"):
            option(key)
    else:
        fail("ACTION_NOT_ALLOWED")
    if fields:
        fail("UNEXPECTED_JOB_FIELD")
    # Use = for option values to avoid treating names starting with - as flags.
    result = cmd[:3]
    i = 3
    while i < len(cmd):
        if cmd[i] in {"--preview-rw","--authorize-import","--confirm-exclusive-account-writer","--authorize-sign","--authorize-scrape","--authorize-publish","--compatible-active-consumers","--pending"}:
            result.append(cmd[i]); i += 1
        else:
            result.append(cmd[i] + "=" + cmd[i+1]); i += 2
    if action in {"batch","publish","native-draft","native-seal","native-release","import-flow"}: result.pop(2)
    return result + ["--output=" + str(output)]


class Jobs:
    """One local queue; every task has a new output directory and durable status.
    Recovered tasks are marked interrupted, never silently restarted.
    """
    def __init__(self, state, *, persistent=False):
        state = Path(state).absolute()
        if any(state.resolve().is_relative_to(root.resolve()) for root in
               (MOUNT, Path(__file__).parents[1])):
            fail("STATE_MUST_BE_OUTSIDE_REPO_AND_MOUNT")
        state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state.parent.resolve() != state.parent:
            fail("STATE_PARENT_UNSAFE")
        self.state = private_dir(state)
        self.persistent = persistent
        self.fd = os.open(state / "desktop.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            s = os.fstat(self.fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid()
                    or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600):
                fail("DESKTOP_LOCK_UNSAFE")
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.rows = {}
            self.pending = []
            self.child = None
            self.active = None
            self.cancel_at = None
            self.started_at = None
            for path in sorted(state.glob("job-*")):
                if path.is_symlink() or not path.is_dir() or not re.fullmatch(r"job-[a-f0-9]{32}", path.name):
                    continue
                try:
                    row = json_at(path, "job.json", 32*1024)
                    if row["id"] != path.name or row["action"] not in TASKS:
                        continue
                    if row["status"] not in TERMINAL:
                        # Only manifest batches are safe to restart after a crash.
                        if persistent and row["status"] == "RUNNING" and row["action"] == "batch":
                            row["status"] = "QUEUED"
                        elif not (persistent and row["status"] == "QUEUED"):
                            row["status"] = "INTERRUPTED"
                        self.save(row)
                    self.rows[row["id"]] = row
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        except BaseException:
            os.close(self.fd)
            raise

    def save(self, row):
        _replace_private(self.state / row["id"] / "job.json", c.encode(row))

    def submit(self, action, fields):
        jid = "job-" + uuid.uuid4().hex
        root = self.state / jid
        from gaming_manager_workspace import check_submission
        workspace = check_submission(self.state, action, fields)
        if action == "import-flow":
            from gaming_manager_import_flow import request_check, plan_rows
            if workspace is None or set(fields)!={"mode","worker","plan","sha256","limit","approved"}:
                fail("FLOW_REQUEST_INVALID")
            req={**fields,"workspace":workspace,"worker":str(fields["worker"]),"plan":str(fields["plan"])}
            request_check(req)
            plan_rows(req)
            private_dir(root)
            if req["mode"]=="import":
                path=Path(req["plan"])
                raw=read_handoff(path.parent,path.name,64*1024**2)
                if fingerprint(c.decode(raw))!=req["sha256"]: fail("APPROVED_CONTENT_CHANGED")
                snapshot=root/"flow-plan.json"
                _replace_private(snapshot,raw)
                req["plan"]=str(snapshot)
            raw=c.encode(req)
            snapshot=root/"flow-request.json"
            _replace_private(snapshot,raw)
            cmd=command(action,{"state":self.state,"request":snapshot,"request-sha256":c.digest(raw)},root/"result")
        elif action in PORT_TASKS:
            from gaming_manager_port_tasks import validate_request, MAX_REQUEST
            if set(fields)!={"request"}:
                fail("PORT_REQUEST_FIELDS")
            from lib.native_port_manifest import canonical
            if action=="port-import" and (workspace is None or fields["request"].get("workspace")!=workspace):
                fail("WORKSPACE_CHANGED")
            raw=canonical(validate_request(action,fields["request"]))
            if len(raw)>MAX_REQUEST:
                fail("PORT_REQUEST_SIZE")
            snapshot=root/"port-request.json"
            cmd=command(action,{"state":self.state,"request":snapshot,
                                "request-sha256":c.digest(raw)},root/"result")
            private_dir(root)
            _replace_private(snapshot,raw)
        else:
            cmd = command(action, fields, root / "result")
            private_dir(root)
        if action in {"native-draft","native-seal","native-release"}:
            from native_port_manifest import inventory
            index=next(i for i,v in enumerate(cmd) if v.startswith("--inventory="))
            path=Path(cmd[index].split("=",1)[1])
            raw=read_handoff(path.parent,path.name,2*1024**2)
            inventory(raw)
            snapshot=root/"native-inventory.json"
            _replace_private(snapshot,raw)
            cmd[index]="--inventory="+str(snapshot)
        if action in {"import","edit"}:
            field = "plan" if action=="import" else "request"
            index=next(i for i,v in enumerate(cmd) if v.startswith("--"+field+"="))
            path=Path(cmd[index].split("=",1)[1])
            raw=read_handoff(path.parent,path.name,64*1024**2 if action=="import" else 65536)
            digest=fingerprint(c.decode(raw)) if action=="import" else c.digest(raw)
            expected=fields["sha256" if action=="import" else "request-sha256"]
            if digest!=expected: fail("APPROVED_CONTENT_CHANGED")
            if action=="edit":
                # Capture approved image bytes before publishing the queue row.
                # The worker must not depend on a removable Downloads/USB file.
                from gaming_manager_operations import image_data
                req=c.decode(raw)
                if (not isinstance(req,dict) or set(req)!={"game","changes","images"}
                        or not isinstance(req["images"],dict) or not set(req["images"])<=nav.MEDIA):
                    fail("EDIT_REQUEST_FIELDS")
                if req["images"]:
                    approved=raw
                    for role,item in req["images"].items():
                        if not isinstance(item,dict) or set(item)!={"path","sha256"}:
                            fail("IMAGE_REQUEST")
                        image,data=image_data(item["path"])
                        if image["sha256"]!=item["sha256"]:
                            fail("EDIT_IMAGE_CHANGED:"+role)
                        target=root/("image-"+role)
                        _replace_private(target,data)
                        item["path"]=str(target)
                    _replace_private(root/"request-approved.json",approved)
                    raw=c.encode(req)
                    sha_index=next(i for i,v in enumerate(cmd) if v.startswith("--request-sha256="))
                    cmd[sha_index]="--request-sha256="+c.digest(raw)
            snapshot=root/(field+".json")
            _replace_private(snapshot,raw)
            cmd[index]="--"+field+"="+str(snapshot)
        if action == "scraper-preview":
            planner_arg = next(i for i, value in enumerate(cmd) if value.startswith("--planner="))
            source = Path(cmd[planner_arg].split("=", 1)[1]).read_bytes()
            if c.digest(source) != PLANNER_SHA:
                fail("PLANNER_NOT_PINNED")
            planner_copy = root / "planner.py"
            _replace_private(planner_copy, source)
            cmd[planner_arg] = "--planner=" + str(planner_copy)
        row = {"id": jid, "action": action, "status": "QUEUED", "created": time.time(),
               "returncode": None}
        if workspace is not None:
            row["workspace"] = workspace
        if self.persistent:
            _replace_private(root/"command.json", c.encode(cmd))
        self.save(row)
        self.rows[jid] = row
        self.pending.append((jid, cmd))
        return jid

    def fail_job(self, row, exc):
        # Persist only structured, sanitized diagnostics even if the child
        # never starts. The private job record is the fallback log.
        from gaming_manager_diagnostics import lines
        row["diagnostic"] = lines(row["action"], exc)
        row["status"] = "FAILED"
        row["returncode"] = 2
        self.save(row)

    def tick(self):
        changed = False
        if self.persistent:
            # All requests are produced by the same private GUI account.
            for path in sorted(self.state.glob("job-*")):
                if path.is_symlink() or not re.fullmatch(r"job-[a-f0-9]{32}",path.name):
                    continue
                item = None
                try:
                    row=json_at(path,"job.json",32768)
                    if row["id"]!=path.name or row["action"] not in TASKS: continue
                    jid=row["id"]
                    if jid not in self.rows:
                        self.rows[jid]=row
                    if jid != self.active and (path/"resume").exists() and self.rows[jid]["action"] in {"batch","import-flow","port-import"} and self.rows[jid]["status"] in {"FAILED","INTERRUPTED","CANCELLED"}:
                        (path/"resume").unlink()
                        (path/"cancel").unlink(missing_ok=True)
                        self.rows[jid]["status"]="QUEUED"
                        self.save(self.rows[jid])
                    item=self.rows[jid]
                    if item["status"]=="QUEUED" and not any(j==jid for j,_ in self.pending):
                        cmd=json_at(path,"command.json",4*1024**2)
                        # No generic command executor; fixed executable/script and output.
                        names={"import-flow":"gaming_manager_import_flow.py","native-release":"gaming_native_release.py","native-seal":"gaming_native_catalog_prepare.py","native-draft":"gaming_native_prepare.py","batch":"gaming_manager_batch.py","publish":"gaming_manager_publish.py",
                               "import":"gaming_manager_operations.py","edit":"gaming_manager_operations.py",
                               "seal":"gaming_manager_operations.py","scrape":"gaming_manager_operations.py",
                               "scrape-one":"gaming_manager_operations.py","scrape-repair":"gaming_manager_operations.py","withdraw-plan":"gaming_manager_operations.py"}
                        script=str(Path(__file__).with_name("gaming_manager_port_tasks.py" if item["action"] in PORT_TASKS
                                                            else names.get(item["action"],"gaming_manager.py")))
                        if (not isinstance(cmd,list) or len(cmd)<3 or cmd[:2]!=[sys.executable,script]
                                or not all(isinstance(s,str) for s in cmd)
                                or cmd[-1]!="--output="+str(path/"result")):
                            fail("QUEUE_COMMAND_INVALID")
                        if item["action"]=="import-flow":
                            expected=command(item["action"],{"state":self.state,"request":path/"flow-request.json",
                               "request-sha256":c.digest(read_handoff(path,"flow-request.json",65536))},path/"result")
                            if cmd!=expected: fail("QUEUE_COMMAND_INVALID")
                        if item["action"] in PORT_TASKS:
                            expected=command(item["action"],{"state":self.state,
                               "request":path/"port-request.json",
                               "request-sha256":c.digest(read_handoff(path,"port-request.json",16384))},
                               path/"result")
                            if cmd!=expected:
                                fail("QUEUE_COMMAND_INVALID")
                        if item["action"]=="native-draft" and cmd[2:]!=[
                                "--inventory="+str(path/"native-inventory.json"),
                                "--output="+str(path/"result")]:
                            fail("QUEUE_COMMAND_INVALID")
                        if item["action"]=="native-seal":
                            keys=["--dist=","--ref=","--public-key=","--inventory=","--signing-key="]
                            if (len(cmd)!=9 or not all(v.startswith(k) and len(v)>len(k)
                                     for k,v in zip(keys,cmd[2:7]))
                                    or cmd[5]!="--inventory="+str(path/"native-inventory.json")
                                    or cmd[7]!="--authorize-sign"):
                                fail("QUEUE_COMMAND_INVALID")
                        if item["action"]=="native-release":
                            keys=["--dist=","--ref=","--public-key=","--generation=","--state=","--inventory=","--signing-key="]
                            snapshot=item.get("workspace")
                            if (not snapshot or len(cmd) not in (11,12) or
                                    not all(v.startswith(k) and len(v)>len(k) for k,v in zip(keys,cmd[2:9])) or
                                    cmd[6]!="--state="+str(self.state) or
                                    cmd[7]!="--inventory="+str(path/"native-inventory.json") or
                                    cmd[-2]!="--authorize-sign" or
                                    any(cmd[i]!="--"+k+"="+snapshot[k] for i,k in ((2,"dist"),(3,"ref"),(4,"public-key"),(5,"generation"))) or
                                    cmd[9:-2]!=(["--stage="+snapshot["stage"]] if snapshot["stage"] else [])):
                                fail("QUEUE_COMMAND_INVALID")
                        self.pending.append((jid,cmd))
                    if (path/"cancel").exists():
                        self.cancel(jid)
                        (path/"cancel").unlink(missing_ok=True)
                except (OSError,ValueError,TypeError,KeyError) as exc:
                    if item is not None and item["status"] == "QUEUED":
                        self.fail_job(item, exc)
                        changed = True
                    continue
        if self.child is not None:
            code = self.child.poll()
            if code is None and self.cancel_at is not None and time.monotonic() - self.cancel_at >= 3:
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if code is not None:
                if self.cancel_at is not None:
                    try:
                        os.killpg(self.child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                row = self.rows[self.active]
                if code == 0 and self.cancel_at is None and row["action"] == "edit":
                    from gaming_manager_workspace import complete_edit
                    try:
                        complete_edit(self.state,row,self.state / row["id"] / "result")
                    except (OSError,ValueError,KeyError,TypeError):
                        code = 1
                        with (self.state / row["id"] / "output.log").open("ab") as log:
                            log.write(b"\nBLOCKED=WORKSPACE_CHANGED_OR_INVALID; RESULT_PRESERVED\n")
                row["status"] = "CANCELLED" if self.cancel_at is not None else "DONE" if code == 0 else "FAILED"
                row["returncode"] = code
                if self.started_at is not None:
                    with (self.state / row["id"] / "output.log").open("ab") as log:
                        log.write(f"\nTIMING phase=job_total seconds={time.monotonic()-self.started_at:.3f}\n".encode())
                self.started_at = None
                self.save(row)
                self.active = self.child = self.cancel_at = None
                changed = True
        if self.child is None and self.pending:
            jid, cmd = self.pending.pop(0)
            row = self.rows[jid]
            if row["status"] != "QUEUED":
                return True
            try:
                from gaming_manager_workspace import read
                current=read(self.state)
                if row["action"] in {"edit","seal","scrape","scrape-one","scrape-repair","withdraw-plan","catalog","publish","native-release","port-import"} and current!=row.get("workspace"):
                    with (self.state / jid / "output.log").open("ab") as log:
                        log.write(b"BLOCKED=WORKSPACE_CHANGED\n")
                    row["status"]="FAILED"
                    self.save(row)
                    return True
                with (self.state / jid / "output.log").open("ab" if self.persistent else "xb") as log:
                    self.child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log,
                        stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(self.fd,))
                self.active = jid
                self.started_at = time.monotonic()
                row["status"] = "RUNNING"
            except (OSError,ValueError,TypeError,KeyError) as exc:
                self.fail_job(row, exc)
            self.save(row)
            changed = True
        return changed

    def cancel(self, jid):
        row = self.rows[jid]
        if row["status"] == "QUEUED":
            row["status"] = "CANCELLED"
            self.save(row)
        elif jid == self.active and self.cancel_at is None:
            self.cancel_at = time.monotonic()
            try:
                os.killpg(self.child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def result(self, jid):
        if self.rows[jid]["status"] != "DONE":
            fail("JOB_NOT_COMPLETED")
        return self.state / jid / "result"

    def log(self, jid):
        try:
            with (self.state / jid / "output.log").open("rb") as f:
                f.seek(max(0, os.fstat(f.fileno()).st_size - 32768))
                log = f.read(32768).decode("utf-8", errors="replace")
        except FileNotFoundError:
            log = ""
        return log + self.rows[jid].get("diagnostic", "")

    def close(self):
        if self.child is not None or any(self.rows[j]["status"] == "QUEUED" for j, _ in self.pending):
            fail("TASKS_ACTIVE")
        os.close(self.fd)
