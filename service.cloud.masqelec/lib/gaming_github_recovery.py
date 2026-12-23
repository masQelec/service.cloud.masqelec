"""Persistent recovery of immutable Git blob transfers."""

import base64
import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path

from .cloud_version_routes import GAMING_ACTIVE_BRANCH
from . import gaming_catalog as c


ROOT = Path(
    "/storage/.kodi/userdata/addon_data/"
    "service.cloud.masqelec/"
    "gaming-github-recovery-v1"
)

API = (
    "https://api.github.com/repos/"
    "masQelec/cloud.masqelec/git/"
)

BRANCH = GAMING_ACTIVE_BRANCH
RAW = "application/vnd.github.raw+json"
MAX_OBJECT = 8 * 1024**2


class BlobRecovery:

    def __init__(self, directory=ROOT, *, probe_existing=False):
        self.directory = Path(directory)
        self.probe_existing = probe_existing

    def sync_directory(self):
        fd = os.open(
            self.directory,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def prepare(self):
        created = False

        try:
            self.directory.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        info = self.directory.lstat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise PermissionError("Unsafe Git recovery directory")

        if created:
            fd = os.open(
                self.directory.parent,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def record(self, path, document):
        fd, temporary = tempfile.mkstemp(
            prefix=".pending-",
            dir=self.directory,
        )

        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(c.encode(document))
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temporary, path)
            self.sync_directory()

        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def read(self, path):
        fd = os.open(
            path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
        )

        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
                or not 0 < info.st_size <= 4096
            ):
                raise ValueError("Invalid Git recovery receipt")

            raw = stream.read(4097)

        if len(raw) > 4096:
            raise ValueError("Oversized Git recovery receipt")

        return c.decode(raw)

    def probe(self, publisher, raw, expected):
        publisher.guard()

        status, response = publisher.transport.request(
            "GET",
            API + "blobs/" + expected,
            {"Accept": RAW},
            None,
            len(raw),
        )

        if status == 404:
            return False

        if status != 200:
            raise OSError(
                "Git recovery probe HTTP " + str(status)
            )

        if type(response) is not bytes or response != raw:
            raise ValueError("Recovered Git blob integrity mismatch")

        return True

    def ensure(self, publisher, raw, expected):
        publisher.guard()

        if (
            not publisher.transport.publish_authorized
            or publisher.transport.branch != BRANCH
        ):
            raise PermissionError("Git recovery publisher disabled")

        if type(raw) is not bytes or not 0 < len(raw) <= MAX_OBJECT:
            raise ValueError("Invalid Git recovery object")

        git_hash = hashlib.sha1()
        git_hash.update(
            ("blob " + str(len(raw)) + "\0").encode("ascii")
        )
        git_hash.update(raw)
        actual = git_hash.hexdigest()

        if not re.fullmatch(r"[a-f0-9]{40}", expected):
            raise ValueError("Invalid Git recovery SHA")

        if actual != expected:
            raise ValueError("Git recovery SHA mismatch")

        self.prepare()

        digest = hashlib.sha256(raw).hexdigest()
        path = self.directory / (digest + ".json")

        document = {
            "schema": 1,
            "repository": "masQelec/cloud.masqelec",
            "branch": BRANCH,
            "sha256": digest,
            "git_sha": expected,
            "bytes": len(raw),
        }

        try:
            previous = self.read(path)
        except FileNotFoundError:
            previous = None

        if previous is not None:
            if previous != document:
                raise ValueError("Git recovery receipt conflict")

            if self.probe(publisher, raw, expected):
                if hasattr(publisher, "record_transfer"):
                    publisher.record_transfer("recovered")
                return expected

        else:
            self.record(path, document)

            if self.probe_existing:
                if self.probe(publisher, raw, expected):
                    if hasattr(publisher, "record_transfer"):
                        publisher.record_transfer("recovered")
                    publisher.log(
                        "[EDITORIAL] Recovered existing Git blob: "
                        + expected
                    )
                    return expected

        publisher.guard()

        result = publisher.call(
            "POST", "blobs", (201,),
            {
                "content": base64.b64encode(raw).decode("ascii"),
                "encoding": "base64",
            },
        )

        if result.get("sha") != expected:
            raise ValueError("Git blob integrity mismatch")

        if hasattr(publisher, "record_transfer"):
            publisher.record_transfer("uploaded")

        return expected

    def retire(self, digest, expected):
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid recovery digest")

        if not re.fullmatch(r"[a-f0-9]{40}", expected):
            raise ValueError("Invalid recovery Git SHA")

        self.prepare()
        path = self.directory / (digest + ".json")

        try:
            document = self.read(path)
        except FileNotFoundError:
            return

        if (
            document.get("schema") != 1
            or document.get("repository") != "masQelec/cloud.masqelec"
            or document.get("branch") != BRANCH
            or document.get("sha256") != digest
            or document.get("git_sha") != expected
        ):
            raise ValueError("Recovery retirement conflict")

        path.unlink()
        self.sync_directory()
