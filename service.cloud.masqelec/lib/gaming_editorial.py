"""C13 editorial handoff: presentation-only deltas and durable consumption."""
import os
import re
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import gaming_catalog as c
from .rclone_two_mount_journal import _private_dir, _replace_private, _sync

PROTOCOL = "c13-editorial/2"
READY = "ready-v2.json"
ACK = "ack-v2.json"
LIMIT = 8 * 1024**2
HISTORY_LIMIT = 64
STATES = {"APPLIED", "UNCHANGED", "STALE", "INVALID"}


class BatchRejected(ValueError):
    """Invalid batch envelope or budget; must not block inventory publication."""


def role():
    from .rclone_two_mount_standalone_role import _read_role_standalone
    try:
        result = _read_role_standalone()
    except (OSError, ValueError, SyntaxError, RuntimeError):
        return "UNKNOWN"
    return result if result in ("MASTER", "CLIENT") else "UNKNOWN"


def capabilities():
    actual = role()
    if actual == "UNKNOWN":
        return {"result": "BLOCKED", "reason": "ROLE_UNVERIFIED", "editorial_protocols": []}
    return {"result": "OK", "role": actual, "editorial_protocols": [PROTOCOL]}


def authorized(directory):
    from .gaming_storage import read_private
    try:
        settings = c.decode(read_private(directory / "editorial-v2.json"))
    except FileNotFoundError:
        return False
    if settings != {"schema": 2, "redistribution_authorized": True} or type(settings.get("schema")) is not int or settings.get("redistribution_authorized") is not True:
        raise ValueError("Invalid editorial redistribution authorization")
    return role() == "MASTER"


def history(directory, generation=None):
    """Remember only generations that the navigation publisher authenticated."""
    from .gaming_storage import read_private
    path = directory / "editorial-history.json"
    try:
        known = c.decode(read_private(path))
    except FileNotFoundError:
        known = []
    if (not isinstance(known, list) or len(known) > HISTORY_LIMIT
            or any(not isinstance(item, str) or not c.SHA.fullmatch(item) for item in known)):
        raise ValueError("Invalid editorial generation history")
    if generation is not None and generation not in known:
        known = (known + [generation])[-HISTORY_LIMIT:]
        _replace_private(path, c.encode(known))
    return frozenset(known)


def read_local(inbox, name, maximum):
    from .gaming_catalog_runtime import read_handoff
    return read_handoff(inbox, name, maximum)


def read_ack(inbox):
    from . import gaming_navigation as nav
    path = inbox / ACK
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        raise ValueError("Unsafe editorial ACK")
    ack = c.decode(read_local(inbox, ACK, LIMIT))
    if (not isinstance(ack, dict) or set(ack) != {"schema", "sha256", "library", "generation", "games"}
            or type(ack["schema"]) is not int or ack["schema"] != 2 or ack["library"] != nav.LIBRARY
            or not nav.fullmatch(c.SHA, ack["sha256"]) or not nav.fullmatch(c.SHA, ack["generation"])
            or not isinstance(ack["games"], dict) or len(ack["games"]) > nav.MAX_ENTRIES
            or any(not re.fullmatch(r"gc-[a-f0-9]{32}", key) or not isinstance(state, str)
                   or state not in STATES for key, state in ack["games"].items())):
        raise ValueError("Invalid editorial ACK")
    return ack


class Batch:
    def __init__(self, inbox, marker, digest, document):
        self.inbox, self.marker, self.digest, self.document = inbox, marker, digest, document

    @classmethod
    def load(cls, inbox):
        from . import gaming_navigation as nav
        inbox = Path(inbox)
        try:
            _private_dir(inbox.parent)
            _private_dir(inbox)
            marker = read_local(inbox, READY, 4096)
        except FileNotFoundError:
            return None
        ready = c.decode(marker)
        if (not isinstance(ready, dict) or set(ready) != {"schema", "sha256"}
                or type(ready["schema"]) is not int or ready["schema"] != 2
                or not nav.fullmatch(c.SHA, ready["sha256"])):
            raise ValueError("Invalid editorial v2 marker")
        raw = read_local(inbox, "generations/" + ready["sha256"] + "/editorial.json", LIMIT)
        if c.digest(raw) != ready["sha256"]:
            raise ValueError("Editorial v2 digest mismatch")
        document = c.decode(raw)
        if (not isinstance(document, dict) or set(document) != {"schema", "library", "inventory_generation", "games"}
                or type(document["schema"]) is not int or document["schema"] != 2
                or document["library"] != nav.LIBRARY or not nav.fullmatch(c.SHA, document["inventory_generation"])
                or not isinstance(document["games"], dict) or not 0 < len(document["games"]) <= nav.MAX_ENTRIES
                or any(not re.fullmatch(r"gc-[a-f0-9]{32}", key) for key in document["games"])):
            raise ValueError("Invalid editorial v2 document")
        batch = cls(inbox, marker, ready["sha256"], document)
        batch.check()
        ack = read_ack(inbox)
        if ack is not None:
            if ack["sha256"] != batch.digest or ack["games"].keys() != document["games"].keys():
                raise nav.Deferred("gaming_editorial_ack_occupied")
            return None  # producer owns removal of its acknowledged marker and ACK
        return batch

    def check(self):
        from . import gaming_navigation as nav
        if read_local(self.inbox, READY, 4096) != self.marker:
            raise nav.Deferred("gaming_editorial_marker_changed")

    def merge(self, data, known, transport, guard=lambda: None, authorize=lambda: None):
        from . import gaming_navigation as nav
        if self.document["inventory_generation"] not in known:
            raise BatchRejected("gaming_editorial_generation_unrecognized")
        states = {}
        accepted = {}
        declared = {}
        entries = self.document["games"]
        # Validate distinct image descriptors before any uploads.
        for entry in entries.values():
            if not isinstance(entry, dict) or not isinstance(entry.get("images"), dict):
                continue
            for image in entry["images"].values():
                if nav.image_descriptor(image):
                    prior = declared.setdefault(image["sha256"], image)
                    if prior != image:
                        raise BatchRejected("gaming_editorial_conflicting_images")
        for identity, entry in entries.items():
            guard()
            current = data["games"].get(identity)
            if (not isinstance(entry, dict) or set(entry) != {"resource_revision", "metadata", "images"}
                    or not nav.fullmatch(c.SHA, entry["resource_revision"])):
                states[identity] = "INVALID"
                continue
            if current is None or current.get("resource_revision") != entry["resource_revision"]:
                states[identity] = "STALE"
                continue
            metadata, images = entry["metadata"], entry["images"]
            if (not isinstance(metadata, dict) or not isinstance(images, dict)
                    or not metadata.keys() <= nav.EDITORIAL | {"title", "description"}
                    or not images.keys() <= nav.MEDIA):
                states[identity] = "INVALID"
                continue
            patch = nav.editorial_fields(metadata)
            for field, maximum in (("title", 256), ("description", 4096)):
                if field in metadata and nav.text(metadata[field], maximum):
                    patch[field] = metadata[field]
            if patch.keys() != metadata.keys() or any(not nav.image_descriptor(image) for image in images.values()):
                states[identity] = "INVALID"
                continue
            pending = {}
            try:
                for image in images.values():
                    digest = image["sha256"]
                    if digest not in accepted and digest not in pending:
                        raw = read_local(self.inbox, "generations/" + self.digest + "/" + c.media_path(image), c.MEDIA_LIMIT)
                        c.check_media(raw, image)
                        pending[digest] = image
                        del raw
            except (FileNotFoundError, ValueError):
                states[identity] = "INVALID"
                continue
            # Keep descriptors only, never accumulated image payloads.
            accepted.update(pending)
            updated = {**current, **patch, "images": {**current["images"], **images}}
            states[identity] = "UNCHANGED" if updated == current else "APPLIED"
            data["games"][identity] = updated
        def publication_guard():
            guard()
            authorize()
            self.check()

        def load_image(image):
            publication_guard()
            return c.check_media(
                read_local(
                    self.inbox,
                    "generations/" + self.digest + "/" + c.media_path(image),
                    c.MEDIA_LIMIT,
                ),
                image,
            )

        publication_guard()

        if accepted:
            # No fallback to individual image commits.
            transport.put_media_grouped(
                accepted,
                load_image,
                publication_guard,
            )

        publication_guard()
        self.verified_media = dict(accepted)
        return states

    def verified_image(self, image):
        if getattr(self, "verified_media", {}).get(
            image["sha256"]
        ) != image:
            raise FileNotFoundError("Image not verified by editorial batch")

        self.check()

        return c.check_media(
            read_local(
                self.inbox,
                "generations/" + self.digest + "/" + c.media_path(image),
                c.MEDIA_LIMIT,
            ),
            image,
        )

    def acknowledge(self, view, states):
        from . import gaming_navigation as nav
        self.check()
        existing = read_ack(self.inbox)
        if existing is not None:
            if existing["sha256"] == self.digest and existing["games"].keys() == states.keys():
                return
            raise nav.Deferred("gaming_editorial_ack_occupied")
        if states.keys() != self.document["games"].keys():
            raise ValueError("Incomplete editorial result")
        content = c.encode({"schema": 2, "sha256": self.digest, "library": nav.LIBRARY,
                            "generation": view["manifest"]["generation"], "games": states})
        if len(content) > LIMIT:
            raise ValueError("Oversized editorial ACK")
        # No overwrite even if another producer races this final step.
        with NamedTemporaryFile(dir=self.inbox, prefix=".ack-", delete=False) as temp:
            path = Path(temp.name)
            try:
                os.fchmod(temp.fileno(), 0o600)
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
                self.check()
                os.link(path, self.inbox / ACK)
            finally:
                path.unlink(missing_ok=True)
                _sync(self.inbox)
