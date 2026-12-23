"""Bounded-memory, immutable Gaming media publication via Git Data API."""

import hashlib
import base64
import time
import re
from urllib.parse import quote

from .cloud_version_routes import GAMING_ACTIVE_BRANCH
from . import gaming_catalog as c
from .gaming_github_recovery import BlobRecovery

API = "https://api.github.com/repos/masQelec/cloud.masqelec/git/"
META = "application/vnd.github+json"

SHA = re.compile(r"[0-9a-f]{40}")
MEDIA = re.compile(
    r"gaming/media/sha256/([a-f0-9]{2})/([a-f0-9]{64})"
)

RESPONSE_LIMIT = 4 * 1024 * 1024


def git_blob_sha(raw):
    header = ("blob " + str(len(raw)) + "\0").encode("ascii")
    digest = hashlib.sha1()
    digest.update(header)
    digest.update(raw)
    return digest.hexdigest()


def checked_sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Invalid Git object SHA")
    return value


class MissingGitObject(OSError):
    """An immutable object is no longer available remotely."""


class InvalidTreeBlob(OSError):
    """GitHub rejected a specific blob during tree creation."""

    def __init__(self, sha):
        self.sha = checked_sha(sha)
        super().__init__(
            "Git tree rejected blob: " + self.sha
        )


class GroupedMedia:
    def __init__(self, transport, guard=lambda: None, log=print):
        if not transport.publish_authorized:
            raise PermissionError("Gaming publisher disabled")

        if transport.branch != GAMING_ACTIVE_BRANCH:
            raise PermissionError("Unexpected Gaming publication branch")

        self.transport = transport
        self.guard = guard
        self.log = log
        self.pending_receipts = {}
        self.transfer_counts = {
            "recovered": 0,
            "uploaded": 0,
            "repaired": 0,
        }
        self.recovery = getattr(
            transport, "blob_recovery", None
        )
        if self.recovery is None:
            raise RuntimeError(
                "Persistent Gaming blob recovery required"
            )

    def record_transfer(self, kind):
        if kind not in self.transfer_counts:
            raise ValueError("Unknown Git transfer kind")
        self.transfer_counts[kind] += 1

    def remember_receipt(self, raw, expected):
        if self.recovery is not None:
            self.pending_receipts[
                hashlib.sha256(raw).hexdigest()
            ] = expected

    def retire_receipts(self):
        if self.recovery is None:
            return

        self.guard()

        for digest, expected in self.pending_receipts.items():
            self.guard()
            self.recovery.retire(digest, expected)

        self.pending_receipts.clear()

    def ensure_blob(self, raw):
        expected = git_blob_sha(raw)
        return self.recovery.ensure(
            self, raw, expected
        )

    def call(self, method, path, expected, payload=None):
        self.guard()

        headers = {"Accept": META}
        body = None

        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = c.encode(payload)

        status, raw = self.transport.request(
            method,
            API + path,
            headers,
            body,
            RESPONSE_LIMIT,
        )

        if status not in expected:
            if status == 404 and method == "GET" and path.startswith(("trees/", "commits/")):
                raise MissingGitObject(path)
            if (
                status == 422
                and method == "POST"
                and path == "trees"
                and type(raw) is bytes
                and len(raw) <= 8192
            ):
                try:
                    error = c.decode(raw)
                except (ValueError, TypeError):
                    error = None

                if (
                    type(error) is dict
                    and set(error) == {"invalid_blob"}
                ):
                    raise InvalidTreeBlob(
                        error["invalid_blob"]
                    )

            raise OSError(
                "Gaming Git Data API: "
                + method + " HTTP " + str(status)
                + " endpoint=" + path
            )

        if type(raw) is not bytes or len(raw) > RESPONSE_LIMIT:
            raise ValueError("Invalid Git Data response size")

        return c.decode(raw)

    def create_tree(self, root, changes, loader):
        """Repair only explicitly rejected immutable blobs."""

        by_sha = {}

        for item in changes:
            expected = checked_sha(item["sha"])
            by_sha.setdefault(expected, item)

        repaired = set()

        payload = {
            "base_tree": checked_sha(root),
            "tree": changes,
        }

        while True:
            self.guard()

            try:
                result = self.call(
                    "POST", "trees", (201,), payload
                )

            except InvalidTreeBlob as error:
                rejected = error.sha

            else:
                self.log(
                    "[EDITORIAL] Tree recovery complete: repaired="
                    + str(len(repaired))
                )

                return result

            if rejected not in by_sha:
                raise ValueError(
                    "Rejected blob outside current transaction"
                )

            if rejected in repaired:
                raise OSError(
                    "Git tree rejected an already repaired blob"
                )

            self.guard()

            item = by_sha[rejected]
            content = loader(item["path"])

            if (
                type(content) is not bytes
                or not 0 < len(content) <= 8 * 1024**2
                or git_blob_sha(content) != rejected
            ):
                raise ValueError(
                    "Rejected blob local integrity mismatch"
                )

            self.log(
                "[EDITORIAL] Repairing rejected Git blob: "
                + rejected
            )

            result = self.call(
                "POST", "blobs", (201,),
                {
                    "content": base64.b64encode(
                        content
                    ).decode("ascii"),
                    "encoding": "base64",
                },
            )

            if result.get("sha") != rejected:
                raise ValueError(
                    "Repaired Git blob SHA mismatch"
                )

            self.guard()

            repaired.add(rejected)
            self.record_transfer("repaired")
            del content

    def retire_obsolete_transactions(self, head):
        """Discard stale checkpoints, never immutable blob receipts."""
        self.guard()
        self.recovery.prepare()
        if self.head() != head:
            raise BlockingIOError("Gaming publication branch changed")
        for path in self.recovery.directory.glob("transaction-*.json"):
            self.guard()
            try:
                receipt = self.recovery.read(path)
                identity = receipt["identity"]
                if (set(receipt) != {"identity", "tree", "commit"}
                        or set(identity) != {"schema", "branch", "head", "root", "changes", "message"}
                        or identity["schema"] != 1
                        or identity["branch"] != self.transport.branch
                        or path.name != "transaction-" + c.digest(c.encode(identity)) + ".json"
                        or checked_sha(identity["head"]) == head):
                    continue
                if self.head() != head:
                    raise BlockingIOError("Gaming publication branch changed")
                path.unlink()
                self.recovery.sync_directory()
            except (FileNotFoundError, ValueError, KeyError, TypeError):
                continue

    def transaction(self, head, root, changes, loader, verify, message):
        """Resume an exact immutable transaction; never force a reference."""
        self.guard()
        identity = {"schema": 1, "branch": self.transport.branch,
                    "head": head, "root": root,
                    "changes": c.digest(c.encode(changes)), "message": message}
        self.recovery.prepare()
        path = self.recovery.directory / (
            "transaction-" + c.digest(c.encode(identity)) + ".json")
        try:
            receipt = self.recovery.read(path)
        except FileNotFoundError:
            receipt = {"identity": identity, "tree": None, "commit": None}
        if (set(receipt) != {"identity", "tree", "commit"}
                or receipt["identity"] != identity):
            raise ValueError("Git transaction receipt conflict")
        tree = receipt["tree"]
        if tree is not None:
            try:
                verify(checked_sha(tree))
            except MissingGitObject:
                receipt.update(tree=None, commit=None)
                self.recovery.record(path, receipt)
                tree = None
        if tree is None:
            for item in changes:
                self.guard()
                raw = loader(item["path"])
                if self.ensure_blob(raw) != item["sha"]:
                    raise ValueError("Git transaction blob mismatch")
                del raw
            result = self.create_tree(root, changes, loader)
            if result.get("truncated") is True:
                raise ValueError("Incomplete grouped Git tree")
            tree = checked_sha(result["sha"])
            verify(tree)
            receipt["tree"] = tree
            self.recovery.record(path, receipt)
        else:
            tree = checked_sha(tree)
            self.log("[EDITORIAL] Recovered verified Git tree: " + tree)
        commit = receipt["commit"]
        if commit is not None:
            try:
                self.verify_commit(self.call("GET", "commits/" + checked_sha(commit), (200,)), commit, tree, head)
            except MissingGitObject:
                receipt["commit"] = commit = None
                self.recovery.record(path, receipt)
        if commit is None:
            result = self.call("POST", "commits", (201,), {
                "message": message, "tree": tree, "parents": [head]})
            commit = checked_sha(result["sha"])
            self.verify_commit(result, commit, tree, head)
            receipt["commit"] = commit
            self.recovery.record(path, receipt)
        commit = checked_sha(commit)
        self.verify_commit(self.call("GET", "commits/" + commit, (200,)),
                           commit, tree, head)
        self.guard()
        current = self.head()
        if current != commit:
            if current != head:
                raise BlockingIOError("Gaming publication branch changed")
            try:
                updated = self.call("PATCH", "refs/heads/" + quote(
                    self.transport.branch, safe="/"), (200,),
                    {"sha": commit, "force": False})
                if updated["object"]["sha"] != commit:
                    raise ValueError("Git reference response mismatch")
            except OSError:
                if self.head() != commit:
                    raise
            if self.head() != commit:
                raise BlockingIOError("Git reference not confirmed")
        self.retire_receipts()
        path.unlink()
        self.recovery.sync_directory()
        return commit

    @staticmethod
    def verify_commit(result, commit, tree, head):
        if (result.get("sha") != commit or result["tree"]["sha"] != tree
                or [item["sha"] for item in result["parents"]] != [head]):
            raise ValueError("Unexpected grouped Git commit")

    def head(self):
        path = "ref/heads/" + quote(
            self.transport.branch, safe="/"
        )
        result = self.call("GET", path, (200,))

        if result.get("ref") != "refs/heads/" + self.transport.branch:
            raise ValueError("Unexpected Gaming Git reference")

        obj = result["object"]

        if obj.get("type") != "commit":
            raise ValueError("Invalid Gaming Git reference")

        return checked_sha(obj["sha"])

    def commit_tree(self, commit):
        result = self.call(
            "GET", "commits/" + checked_sha(commit), (200,)
        )

        if result.get("sha") != commit:
            raise ValueError("Unexpected Git commit")

        return checked_sha(result["tree"]["sha"])

    def tree(self, sha):
        result = self.call(
            "GET", "trees/" + checked_sha(sha), (200,)
        )

        if result.get("sha") != sha:
            raise ValueError("Unexpected Git tree")

        if result.get("truncated") is not False:
            raise ValueError("Incomplete Gaming Git tree")

        entries = {}

        for item in result["tree"]:
            name = item["path"]

            if (
                not isinstance(name, str)
                or not name
                or "/" in name
                or name in entries
            ):
                raise ValueError("Invalid Git tree entry")

            entries[name] = item

        return entries

    def media_root_sha(self, root):
        current = root
        for name in ("gaming", "media", "sha256"):
            entry = self.tree(current).get(name)
            if entry is None:
                return None
            if entry.get("type") != "tree":
                raise ValueError("Gaming media directory conflict")
            current = checked_sha(entry["sha"])
        return current

    def media_snapshot(self, root):
        current = self.media_root_sha(root)
        if current is None:
            return {}, {}

        self.guard()
        status, raw = self.transport.request(
            "GET",
            API + "trees/" + current + "?recursive=1",
            {"Accept": META},
            None,
            RESPONSE_LIMIT,
        )

        if status != 200:
            raise OSError(
                "Gaming recursive tree HTTP " + str(status)
            )

        if type(raw) is not bytes:
            raise ValueError("Invalid recursive tree response")

        if len(raw) > RESPONSE_LIMIT:
            self.log("[EDITORIAL] Recursive tree oversized; using prefixes")
            return self.tree(current), None

        document = c.decode(raw)

        if document.get("sha") != current:
            raise ValueError("Unexpected recursive media tree")

        if document.get("truncated") is not False:
            self.log("[EDITORIAL] Recursive tree truncated; using prefixes")
            return self.tree(current), None

        directories = {}
        prefixes = {}
        seen = set()

        for item in document["tree"]:
            self.guard()
            path = item["path"]

            if not isinstance(path, str) or path in seen:
                raise ValueError("Invalid recursive media path")

            seen.add(path)

            if "/" not in path:
                directories[path] = item
                if re.fullmatch(r"[a-f0-9]{2}", path):
                    if item.get("type") != "tree":
                        raise ValueError("Invalid media prefix")
                    checked_sha(item["sha"])
                    prefixes.setdefault(path, {})
                continue

            parts = path.split("/")

            if len(parts) != 2:
                continue

            prefix, digest = parts

            if (
                re.fullmatch(r"[a-f0-9]{64}", digest)
                and prefix == digest[:2]
            ):
                checked_sha(item["sha"])
                prefixes.setdefault(prefix, {})[digest] = item

        for prefix in prefixes:
            if prefix not in directories:
                raise ValueError("Missing recursive media prefix")

        self.log(
            "[EDITORIAL] Recursive media snapshot: "
            + str(sum(len(v) for v in prefixes.values()))
            + " objects"
        )

        return directories, prefixes

    def media_directory(self, root):
        current = root

        for name in ("gaming", "media", "sha256"):
            entry = self.tree(current).get(name)

            if entry is None:
                return {}

            if entry.get("type") != "tree":
                raise ValueError("Gaming media directory conflict")

            current = checked_sha(entry["sha"])

        return self.tree(current)

    def publish(self, descriptors, loader):
        if not descriptors:
            return {"existing": 0, "uploaded": 0, "commits": 0}

        started = time.monotonic()
        self.log(
            "[EDITORIAL] Media publication: inspecting remote tree"
        )

        head = self.head()
        root = self.commit_tree(head)
        self.retire_obsolete_transactions(head)
        directories, snapshot = self.media_snapshot(root)

        self.log(
            "[EDITORIAL] Remote tree ready: "
            + str(round(time.monotonic() - started, 2))
            + " seconds"
        )

        prefixes = snapshot if snapshot is not None else {}
        changes = []

        existing = 0
        uploaded = 0
        total = len(descriptors)

        self.log(
            "[EDITORIAL] Inicio publicación agrupada: "
            + str(total) + " imágenes"
        )

        for digest, descriptor in sorted(descriptors.items()):
            self.guard()

            path = c.media_path(descriptor)
            match = MEDIA.fullmatch(path)

            if (
                match is None
                or digest != match.group(2)
                or match.group(1) != digest[:2]
            ):
                raise ValueError("Invalid Gaming media path")

            prefix = digest[:2]

            if prefix not in prefixes:
                directory = directories.get(prefix)

                if directory is None:
                    prefixes[prefix] = {}
                else:
                    if directory.get("type") != "tree":
                        raise ValueError("Gaming media prefix conflict")

                    prefixes[prefix] = self.tree(
                        checked_sha(directory["sha"])
                    )

            raw = c.check_media(loader(descriptor), descriptor)
            expected_sha = git_blob_sha(raw)
            self.remember_receipt(raw, expected_sha)

            prior = prefixes[prefix].get(digest)

            if prior is not None:
                if (
                    prior.get("type") != "blob"
                    or prior.get("mode") != "100644"
                    or prior.get("sha") != expected_sha
                ):
                    raise ValueError(
                        "Immutable Gaming media conflict: " + digest
                    )

                existing += 1
            else:
                changes.append({
                    "path": path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": expected_sha,
                })

                uploaded += 1

            del raw

            done = existing + uploaded

            if done % 25 == 0 or done == total:
                self.log(
                    "[EDITORIAL] Progreso "
                    + str(done) + "/" + str(total)
                    + " existentes=" + str(existing)
                    + " pendientes_commit=" + str(uploaded)
                    + " recuperadas="
                    + str(self.transfer_counts["recovered"])
                    + " transferidas="
                    + str(self.transfer_counts["uploaded"])
                )

        self.guard()

        if self.head() != head:
            raise BlockingIOError("Gaming publication branch changed")

        if not changes:
            self.retire_receipts()
            self.log("[EDITORIAL] Todas las imágenes ya existen")

            return {
                "existing": existing,
                "uploaded": 0,
                "commits": 0,
            }

        def reload_media(path):
            match = MEDIA.fullmatch(path)

            if match is None:
                raise ValueError("Invalid repair media path")

            descriptor = descriptors[match.group(2)]

            if c.media_path(descriptor) != path:
                raise ValueError("Repair media path mismatch")

            return c.check_media(
                loader(descriptor), descriptor
            )

        def verify(tree_sha):
            generated, snapshot = self.media_snapshot(tree_sha)
            verified = snapshot if snapshot is not None else {}

            for item in changes:
                digest = item["path"].rsplit("/", 1)[-1]
                prefix = digest[:2]

                if prefix not in verified:
                    directory = generated[prefix]

                    if directory.get("type") != "tree":
                        raise ValueError("Invalid generated media tree")

                    verified[prefix] = self.tree(
                        checked_sha(directory["sha"])
                    )

                entry = verified[prefix].get(digest)

                if (
                    entry is None
                    or entry.get("type") != "blob"
                    or entry.get("mode") != "100644"
                    or entry.get("sha") != item["sha"]
                ):
                    raise ValueError("Grouped Git tree verification failed")

        commit_sha = self.transaction(
            head, root, changes, reload_media, verify,
            "Gaming editorial: publish " + str(uploaded) + " immutable images")

        self.log(
            "[EDITORIAL] Commit agrupado publicado: "
            + commit_sha
            + " imágenes=" + str(uploaded)
            + " recuperadas="
            + str(self.transfer_counts["recovered"])
            + " transferidas="
            + str(self.transfer_counts["uploaded"])
            + " reparadas="
            + str(self.transfer_counts["repaired"])
            + " elapsed=" + str(
                round(time.monotonic() - started, 2)
            ) + "s"
        )

        return {
            "existing": existing,
            "uploaded": uploaded,
            "commits": 1,
        }


NAVIGATION_OBJECT = re.compile(
    r"gaming/navigation/v1/"
    r"(?:(?:index|resolver)-[a-f0-9]{64}"
    r"|binding-[1-9][0-9]{0,15}-[a-f0-9]{64})"
    r"\.json"
)


class GroupedNavigation(GroupedMedia):
    """Publish immutable navigation objects in one Git commit."""

    def navigation_directory(self, root):
        current = root

        for name in ("gaming", "navigation", "v1"):
            entry = self.tree(current).get(name)

            if entry is None:
                return {}

            if entry.get("type") != "tree":
                raise ValueError("Navigation directory conflict")

            current = checked_sha(entry["sha"])

        return self.tree(current)

    def publish(self, objects):
        if not objects:
            return 0

        head = self.head()
        root = self.commit_tree(head)
        self.retire_obsolete_transactions(head)
        existing = self.navigation_directory(root)
        changes = []

        for path, raw in sorted(objects.items()):
            self.guard()

            if not NAVIGATION_OBJECT.fullmatch(path):
                raise ValueError("Invalid navigation object path")

            if type(raw) is not bytes or not 0 < len(raw) <= 8 * 1024**2:
                raise ValueError("Invalid navigation object size")

            expected = git_blob_sha(raw)
            self.remember_receipt(raw, expected)
            name = path.rsplit("/", 1)[-1]
            prior = existing.get(name)

            if prior is not None:
                if (
                    prior.get("type") != "blob"
                    or prior.get("mode") != "100644"
                    or prior.get("sha") != expected
                ):
                    raise ValueError("Immutable navigation object conflict")

                continue

            changes.append({
                "path": path,
                "mode": "100644",
                "type": "blob",
                "sha": expected,
            })

        self.guard()

        if self.head() != head:
            raise BlockingIOError("Navigation branch changed")

        if not changes:
            self.retire_receipts()
            self.log("[EDITORIAL] Navigation objects already present")
            return 0

        def verify(tree_sha):
            generated = self.navigation_directory(tree_sha)

            for item in changes:
                name = item["path"].rsplit("/", 1)[-1]
                entry = generated.get(name)

                if (
                    entry is None
                    or entry.get("type") != "blob"
                    or entry.get("mode") != "100644"
                    or entry.get("sha") != item["sha"]
                ):
                    raise ValueError("Navigation tree verification failed")

        commit_sha = self.transaction(
            head, root, changes, lambda path: objects[path], verify,
            "Gaming: publish immutable navigation objects")

        self.log(
            "[EDITORIAL] Navigation commit published: "
            + commit_sha
            + " objects=" + str(len(changes))
        )

        return len(changes)
