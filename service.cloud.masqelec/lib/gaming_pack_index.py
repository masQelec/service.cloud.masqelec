#!/usr/bin/env python3
"""Strict digest-pinned PACK index validation shared by the pilot."""
import hashlib
import json
import re

MIB = 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
INDEX_LIMIT = 8 * MIB


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "DUPLICATE_KEY")
        result[key] = value
    return result


def path_ok(path):
    return (isinstance(path, str) and len(path) <= 1024 and
            not any(c in path for c in ("\\", "\x00")) and
            all(p not in ("", ".", "..") for p in path.split("/")))


def digest_ok(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def load_index(raw, expected):
    require(len(raw) <= INDEX_LIMIT and digest_ok(expected) and sha(raw) == expected,
            "INDEX_DIGEST")
    d = json.loads(raw, object_pairs_hook=pairs)
    require(set(d) == {"schema", "compression", "resource_revision", "pack_bytes",
                      "pack_sha256", "block_bytes", "block_sha256", "directories", "files"},
            "INDEX_FIELDS")
    require(d["schema"] == "masqelec-pack-experimental/1" and d["compression"] == "none",
            "INDEX_SCHEMA")
    require(digest_ok(d["pack_sha256"]) and digest_ok(d["resource_revision"]), "IDENTITY")
    size, block = d["pack_bytes"], d["block_bytes"]
    require(type(size) is int and 0 < size <= 64 * 1024 * MIB and block == MIB, "PACK_SIZE")
    require(isinstance(d["block_sha256"], list) and len(d["block_sha256"]) ==
            (size + block - 1) // block and all(map(digest_ok, d["block_sha256"])), "BLOCK_MAP")
    dirs = d["directories"]
    require(isinstance(dirs, list) and all(map(path_ok, dirs)) and len(set(dirs)) == len(dirs),
            "DIRECTORIES")
    dirs = set(dirs)
    require(all("/" not in p or p.rsplit("/", 1)[0] in dirs for p in dirs), "DIRECTORY_PARENT")
    cursor, names = 0, set()
    require(isinstance(d["files"], list) and bool(d["files"]), "FILES")
    for row in d["files"]:
        require(isinstance(row, dict) and set(row) == {"path", "bytes", "offset", "sha256"}, "ROW")
        name, length, offset = row["path"], row["bytes"], row["offset"]
        require(path_ok(name) and name not in names and name not in dirs and
                ("/" not in name or name.rsplit("/", 1)[0] in dirs), "FILE_PATH")
        require(type(length) is int and length >= 0 and type(offset) is int and
                offset == cursor and cursor + length <= size and digest_ok(row["sha256"]), "FILE_RANGE")
        require(length != 0 or row["sha256"] == sha(b""), "EMPTY_HASH")
        names.add(name)
        cursor += length
    require(cursor == size, "PACK_COVERAGE")
    entries = ([{"kind": "directory", "path": name} for name in dirs] +
               [{"kind": "file", **{k: v for k,v in row.items() if k != "offset"}}
                for row in d["files"]])
    canonical = json.dumps(sorted(entries, key=lambda r:r["path"]), sort_keys=True,
                           ensure_ascii=False, allow_nan=False, separators=(",",":")).encode()
    require(sha(canonical) == d["resource_revision"], "RESOURCE_REVISION")
    return d
