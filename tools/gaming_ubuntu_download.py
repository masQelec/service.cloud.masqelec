"""Ubuntu manifest producer using the unchanged R30 download/1 contract."""
import calendar
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess

from lib import gaming_catalog as c, gaming_navigation as nav
from lib import gaming_download_manifest as m, gaming_direct_policy as policy
from lib import firmware_signature
from lib.gaming_resources import relative_path
from lib.gaming_storage import read_private
from gaming_import_transfer import record, private_dir
from gaming_remote_qualification import DirectRead, STATE, lock, discover
from gaming_ubuntu_stage import validate_baseline, GitBaseline
from base64 import b64decode


def pinned_public(path):
    raw = Path(path).read_bytes()
    m.require(c.digest(raw) == nav.r48.KEY_SHA256, "PUBLIC_KEY_PIN")
    return raw


def verified_policy(raw, public):
    """Reuse the policy schema and signature domain, without Kodi profile access."""
    m.require(0 < len(raw) <= policy.LIMIT, "POLICY_SIZE")
    envelope = c.decode(raw)
    m.require(set(envelope) == {"body", "signature"}, "POLICY_ENVELOPE")
    body = policy.validate_body(envelope["body"])
    firmware_signature.verify_signature(policy.signed_bytes(body),
                                        b64decode(envelope["signature"], validate=True), public)
    return {"body": body, "marker": policy.floor(body)}


def timestamp(value):
    # Avoid float rounding: revision depends on exact integer nanoseconds.
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", value)
    m.require(match is not None, "DIRECT_TIMESTAMP_UNVERIFIED")
    base = datetime.strptime(match[1], "%Y-%m-%dT%H:%M:%S")
    return calendar.timegm(base.timetuple()) * 10**9 + int((match[2] or "").ljust(9, "0"))


class Source:
    """Direct plaintext reads via crypt. Never trust a stale VFS payload."""
    def __init__(self, remote):
        self.remote = remote

    def identity(self, path):
        relative_path(path)
        row = json.loads(self.remote.run("lsjson", self.remote.path(path),
                                         "--stat", "--no-mimetype"))
        m.require(isinstance(row, dict) and row.get("IsDir") is False
                  and row.get("Name") == path.rsplit("/", 1)[-1]
                  and type(row.get("Size")) is int and row["Size"] > 0,
                  "DIRECT_RESOURCE_UNVERIFIED")
        # policy.revision consumes indices 2 and 4; ID (if available) is an
        # additional consistency fence and isn't incorporated into revisions.
        return (row.get("ID"), path, row["Size"], None, timestamp(row["ModTime"]))

    @contextmanager
    def open(self, path, identity):
        m.require(self.identity(path) == identity, "CONTENT_CHANGED")
        with self.remote.plaintext(path) as stream:
            yield stream
        m.require(self.identity(path) == identity, "CONTENT_CHANGED")


def manifest_path(gid):
    m.require(nav.fullmatch(m.GAME_ID, gid), "GAME_UNKNOWN")
    return "gaming/download/v1/" + gid + ".json"


def prepare(baseline, public, rules, source, gids, output, *, private=None):
    """Create one private output directory; seal only with the existing key."""
    baseline_manifest, indexed, resolver = validate_baseline(baseline, public)
    doc = {"index": indexed, "resolver": resolver, "binding": True}
    m.require(len(gids) == len(set(gids)) and 0 < len(gids) <= nav.MAX_ENTRIES,
              "GAME_SELECTION_INVALID")
    output = Path(output)
    output.mkdir(mode=0o700, exist_ok=False)
    report = {"generation": baseline_manifest["generation"], "signed": private is not None,
              "published": False, "games": {}}
    for gid in gids:
        m.require(gid in resolver["paths"], "NATIVE_DOWNLOAD_UNSUPPORTED")
        selected = m.closure(doc, gid, rules)
        body = m.build(gid, selected, source)
        m.matches(body, selected)
        if private is not None:
            verified = m.sign(body, private, public)
            # Store exact canonical envelope, not pretty JSON.
            path = output / manifest_path(gid)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            from lib.rclone_two_mount_journal import _replace_private
            _replace_private(path, verified.raw)
            m.require(path.read_bytes() == verified.raw, "MANIFEST_ENCODING")
            digest = verified.digest
        else:
            record(output, body, gid + ".unsigned.json")
            digest = c.digest(c.encode(body))
        report["games"][gid] = {"digest": digest, "total_bytes": body["total_bytes"],
                                "resources": len(body["resources"])}
    record(output, report, "report.json")
    return report


def run(args):
    public = pinned_public(args.public_key)
    # Private policy is an authenticated input, not a new invented closure.
    policy_raw = policy.read_local(args.policy)
    m.require(c.digest(policy_raw) == args.policy_sha256, "POLICY_SHA_MISMATCH")
    rules = verified_policy(policy_raw, public)
    baseline = GitBaseline(args.dist, args.ref)
    private = None
    if args.signing_key is not None:
        m.require(args.authorize_sign, "SIGNING_NOT_AUTHORIZED")
        key = args.signing_key.resolve(strict=True)
        for root in (args.output.resolve(), args.dist.resolve(), Path(__file__).resolve().parents[1],
                     discover().mount):
            m.require(not key.is_relative_to(root), "KEY_OUTSIDE_ARTIFACT_AND_REPOSITORY")
        private = read_private(key)
    elif args.authorize_sign:
        m.require(False, "SIGNING_KEY_REQUIRED")
    binding = discover()
    from gaming_manager import require_stable_mount, safe_output
    safe_output(args.output, (binding.mount, args.dist))
    private_dir(STATE)
    with lock(STATE):
        require_stable_mount(binding)
        result = prepare(baseline, public, rules, Source(DirectRead(binding)),
                         args.game, args.output, private=private)
        require_stable_mount(binding)
    return result
