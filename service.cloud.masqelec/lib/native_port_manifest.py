"""Private SMG native catalogue contract, deliberately independent of download/1."""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
import unicodedata

SCHEMA = "masqelec-native-port/1"
DOMAIN = b"masqelec-native-port-v1\0"
PORT = "super-mario-galaxy"
REV = "6302d6ab76848111b40352672a1530a6511d5eee944dfb920b7d56c45d68d9ce"
INVENTORY_SHA = "3fc50e81c9ca4e02c8ec6347cb2b6884eddb1d4dc1320ca5fb112334dcad4ed3"
ENGINE_SHA = "50d70cc8d3a9588b24475bb102485960160b1712bffa28131f8e4d90760394bf"
KEY_SHA = "4c1566b8a16ffe5c29ae258b90fd45da579ef313340b726194529d8546f7d504"
REMOTE = "ports/smg/revisions/" + REV
LIMIT = 2 * 1024 * 1024

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def decode(raw):
    require(len(raw) <= LIMIT, "NATIVE_MANIFEST_LIMIT")
    def unique(items):
        seen = {}
        for k, v in items:
            require(k not in seen, "DUPLICATE_KEY")
            seen[k] = v
        return seen
    def invalid(value):
        raise ValueError("NATIVE_NONFINITE")
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)

def valid_hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None

def validate_entries(entries, *, prepared_marker=True):
    require(isinstance(entries, list) and 0 < len(entries) <= 10000, "NATIVE_ENTRIES")
    seen, folded = {}, set()
    for row in entries:
        require(isinstance(row, dict) and row.get("kind") in {"file", "directory"}, "NATIVE_ENTRY")
        is_file = row["kind"] == "file"
        require(set(row) == ({"path","kind","bytes","sha256"} if is_file else {"path","kind"}), "NATIVE_FIELDS")
        name = row["path"]
        require(isinstance(name, str) and len(name.encode()) <= 1024, "NATIVE_PATH")
        parts = name.split("/")
        require((0 < len(parts) <= 32 and parts[0] in {"gamedata","embedded"} and
                all(len(x.encode("utf-8")) <= 255 and x not in {"", ".", ".."} and not x.endswith((" ",".")) and
                    not any(ord(ch)<32 or ch in '\\:*?"<>|' for ch in x) for x in parts) and
                not any(x.startswith(".") for x in parts)) or name == "gamedata/.prepared", "NATIVE_PATH")
        require(PurePosixPath(name).as_posix() == name, "NATIVE_PATH")
        fold = unicodedata.normalize("NFC", name).casefold()
        require(fold not in folded, "NATIVE_COLLISION")
        folded.add(fold)
        if is_file:
            require(type(row["bytes"]) is int and 0 <= row["bytes"] <= 2**34 and valid_hash(row["sha256"]), "NATIVE_FILE")
            require(row["bytes"] != 0 or row["sha256"] == sha(b""), "NATIVE_EMPTY_HASH")
        seen[name] = row["kind"]
    require(list(seen) == sorted(seen) and all(seen.get(x) == "directory" for x in ("gamedata","embedded"))
            and ("gamedata/.prepared" not in seen or seen["gamedata/.prepared"] == "file")
            and (not prepared_marker or seen.get("gamedata/.prepared") == "file")
            and any(kind == "file" for kind in seen.values()), "NATIVE_TREE")
    for name in seen:
        if "/" in name:
            require(seen.get(name.rsplit("/",1)[0]) == "directory", "NATIVE_PARENT")
    return entries

def inventory(raw):
    require(sha(raw) == INVENTORY_SHA, "NATIVE_INVENTORY_PIN")
    doc = decode(raw)
    require(set(doc) == {"galaxy","hashes_calculated","publication_authorized","schema","signature"} and
            doc["schema"] == "emuelec-native-inventory-draft/1" and doc["hashes_calculated"] is True
            and doc["publication_authorized"] is False and doc["signature"] is None, "NATIVE_INVENTORY")
    g = doc["galaxy"]
    require(g["port_id"] == PORT and g["variant_id"] == "RMGE01" and
            g["prepared_revision"] == "RMGE01 revision 0, setup 1" and
            g["entries_sha256"] == REV, "NATIVE_VARIANT")
    entries = validate_entries(g["entries"])
    require(sha(canonical(entries)) == REV, "NATIVE_REVISION")
    body = {"schema": SCHEMA, "port_id": PORT, "title": "Super Mario Galaxy", "platform": "ports",
            "variant": "RMGE01-r0-s1", "revision": REV, "remote_root": REMOTE,
            "engine": {"name": "galaxy.aarch64", "abi": "aarch64", "adapter": "galaxy-0.1.15",
                       "sha256": ENGINE_SHA},
            "runtime_targets": ["Amlogic-ng.arm"], "entries": entries,
            "data_bytes": sum(x.get("bytes",0) for x in entries)}
    return validate(body)

def validate_structure(body, *, prepared_marker=False):
    """Common unsigned draft validation. Not an engine accreditation or grant.

    The v1 signed pilot still calls validate() below. The fixed gamedata and
    embedded roots are the existing projection ABI, not a game-specific path.
    """
    require(isinstance(body, dict) and set(body) == {"schema","port_id","title","platform","variant",
            "revision","remote_root","engine","runtime_targets","entries","data_bytes"}, "NATIVE_BODY")
    port, variant, title = body["port_id"], body["variant"], body["title"]
    require(body["schema"] == SCHEMA and body["platform"] == "ports"
            and isinstance(port, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", port)
            and isinstance(variant, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", variant)
            and isinstance(title, str) and 0 < len(title.encode("utf-8")) <= 512
            and not any(ord(ch) < 32 for ch in title)
            and valid_hash(body["revision"]), "NATIVE_BODY")
    require(isinstance(body["remote_root"], str) and re.fullmatch(
        r"ports/[a-z0-9][a-z0-9-]{0,63}/revisions/" + body["revision"], body["remote_root"]),
        "NATIVE_REMOTE_ROOT")
    engine = body["engine"]
    require(isinstance(engine, dict) and set(engine) == {"name","abi","adapter","sha256"}
            and all(isinstance(engine[k], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", engine[k])
                    for k in ("name", "adapter"))
            and engine["abi"] == "aarch64" and valid_hash(engine["sha256"]), "NATIVE_ENGINE")
    targets = body["runtime_targets"]
    require(isinstance(targets, list) and 0 < len(targets) <= 2
            and all(x in ("Amlogic-ng.arm", "Amlogic-ne.aarch64") for x in targets)
            and len(set(targets)) == len(targets), "NATIVE_TARGETS")
    entries = validate_entries(body["entries"], prepared_marker=prepared_marker)
    require(sha(canonical(entries)) == body["revision"] and type(body["data_bytes"]) is int
            and body["data_bytes"] == sum(x.get("bytes",0) for x in entries), "NATIVE_REVISION")
    require(len(canonical(body)) <= LIMIT, "NATIVE_MANIFEST_LIMIT")
    return body



def draft(spec):
    """Derive a deterministic unsigned candidate from a prepared inventory.

    The caller supplies descriptive engine metadata and file hashes; this
    function neither reads payloads nor grants a runtime. Signing the pilot
    still requires validate(), and additional registries are future work.
    """
    require(isinstance(spec, dict) and set(spec) == {"port_id","title","variant",
            "remote_slug","engine","runtime_targets","entries"}, "NATIVE_DRAFT")
    require(isinstance(spec["remote_slug"], str) and
            re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", spec["remote_slug"]), "NATIVE_REMOTE_ROOT")
    entries = validate_entries(spec["entries"], prepared_marker=False)
    revision = sha(canonical(entries))
    return validate_structure({"schema":SCHEMA, "platform":"ports",
            **{k:spec[k] for k in ("port_id","title","variant","engine","runtime_targets","entries")},
            "revision":revision, "remote_root":"ports/" + spec["remote_slug"] + "/revisions/" + revision,
            "data_bytes":sum(row.get("bytes",0) for row in entries)})

def validate(body):
    validate_structure(body, prepared_marker=True)
    require(body["port_id"] == PORT and body["title"] == "Super Mario Galaxy"
            and body["variant"] == "RMGE01-r0-s1" and body["revision"] == REV
            and body["remote_root"] == REMOTE and body["runtime_targets"] == ["Amlogic-ng.arm"]
            and body["engine"] == {"name":"galaxy.aarch64","abi":"aarch64","adapter":"galaxy-0.1.15","sha256":ENGINE_SHA},
            "NATIVE_REGISTRY")
    entries = body["entries"]
    require(body["data_bytes"] == 3385183628
            and sum(x["kind"]=="file" for x in entries)==2376 and len(entries)==2455, "NATIVE_REVISION")
    return body

def openssl(*args):
    return subprocess.run(["openssl", *map(str,args)], check=True, capture_output=True, timeout=15).stdout

def public_check(public):
    require(sha(public) == KEY_SHA, "NATIVE_KEY_PIN")

def authenticate(raw, public):
    public_check(public)
    envelope = decode(raw)
    require(set(envelope) == {"body","signature"} and raw == canonical(envelope), "NATIVE_ENVELOPE")
    body = validate(envelope["body"])
    sig = base64.b64decode(envelope["signature"], validate=True)
    require(len(sig)==64 and base64.b64encode(sig).decode()==envelope["signature"], "NATIVE_SIGNATURE")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp/"pub").write_bytes(public)
        (tmp/"msg").write_bytes(DOMAIN + canonical(body))
        (tmp/"sig").write_bytes(sig)
        openssl("pkeyutl","-verify","-pubin","-inkey",tmp/"pub","-rawin","-in",tmp/"msg","-sigfile",tmp/"sig")
    return body

def sign(body, private_path, public):
    public_check(public)
    validate(body)
    p = Path(private_path)
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode)==0o600 and 0<info.st_size<=4096, "NATIVE_PRIVATE_KEY")
        key = f.read(4097)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fd = os.open(tmp/"key",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"wb") as f: f.write(key)
        (tmp/"msg").write_bytes(DOMAIN+canonical(body))
        signature = openssl("pkeyutl","-sign","-inkey",tmp/"key","-rawin","-in",tmp/"msg")
    raw = canonical({"body":body,"signature":base64.b64encode(signature).decode()})
    authenticate(raw,public)
    return raw
