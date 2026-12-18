"""LAB cache for exact known paths. No discovery, launch or gaming-v1 entrypoint."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .gaming_discs import verify_descriptors
from .gaming_resources import IDENTIFIER, Resource, SHA256
from .rclone_two_mount_journal import _private_dir, _sync, locked


class CacheSpaceError(OSError):
    pass


DISC_PLAYLIST = "launch.m3u"


class GamingCache:
    def __init__(self, cache_parent, personal_root, *, max_bytes, reserve_bytes):
        base, personal = Path(cache_parent).resolve(), Path(personal_root).resolve()
        self.root = base / "gaming-resources-v1"
        if self.root.is_relative_to(personal) or personal.is_relative_to(self.root):
            raise ValueError("Gaming cache and personal storage must be disjoint")
        if type(max_bytes) is not int or max_bytes <= 0 or type(reserve_bytes) is not int or reserve_bytes < 0:
            raise ValueError("Invalid Gaming cache budget")
        self.personal_root = personal
        self.max_bytes, self.reserve_bytes = max_bytes, reserve_bytes
        self.root.mkdir(mode=0o700, exist_ok=True)
        _private_dir(self.root)
        self.objects, self.sessions = self.root / "objects", self.root / "sessions"
        for path in (self.objects, self.sessions):
            path.mkdir(mode=0o700, exist_ok=True)
            _private_dir(path)

    def lock(self):
        return locked(str(self.root / "transaction"))

    @staticmethod
    def _identity(boot, session):
        if not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in (boot, session)):
            raise ValueError("Invalid Gaming cache session")

    @staticmethod
    def _manifest(folder):
        return json.loads((folder / "lease.json").read_bytes())

    def _pins(self):
        pins = set()
        for folder in self.sessions.iterdir():
            if folder.name.startswith(".stage-"):
                continue
            _private_dir(folder)
            pins.update(item["sha256"] for item in self._manifest(folder)["resources"])
        return pins

    @staticmethod
    def _verified(path, resource):
        try:
            result = path.lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(result.st_mode) or result.st_size != resource.size:
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == resource.sha256

    def _ensure_space(self, missing, protected):
        candidates = []
        used = 0
        for path in self.objects.iterdir():
            if not SHA256.fullmatch(path.name):
                continue
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Unexpected Gaming object type")
            used += info.st_size
            if path.name not in protected:
                candidates.append((info.st_mtime_ns, path, info.st_size))
        free = shutil.disk_usage(self.objects).free
        reclaim = max(0, used + missing - self.max_bytes, self.reserve_bytes + missing - free)
        if sum(item[2] for item in candidates) < reclaim:
            raise CacheSpaceError("Gaming cache budget or reserve exhausted")
        deleted = []
        for _, path, size in sorted(candidates):
            if reclaim <= 0:
                break
            path.unlink()
            deleted.append(path.name)
            reclaim -= size
        if deleted:
            _sync(self.objects)
        return deleted

    def _download(self, resource, fetch):
        total = 0
        hashobj = hashlib.sha256()
        temp = None
        try:
            with NamedTemporaryFile(dir=self.objects, prefix=".download-", delete=False) as stream:
                temp = Path(stream.name)
                for chunk in fetch(resource.path):
                    if type(chunk) is not bytes:
                        raise ValueError("Invalid Gaming resource chunk")
                    total += len(chunk)
                    if total > resource.size:
                        raise ValueError("Gaming object exceeded declared size")
                    stream.write(chunk)
                    hashobj.update(chunk)
                if total != resource.size or hashobj.hexdigest() != resource.sha256:
                    raise ValueError("Gaming object integrity")
                stream.flush()
                os.fchmod(stream.fileno(), 0o400)
                os.fsync(stream.fileno())
            os.replace(temp, self.objects / resource.sha256)
            _sync(self.objects)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def _discard_interrupted(self):
        for path in self.objects.glob(".download-*"):
            path.unlink()
        for path in self.sessions.glob(".stage-*"):
            _private_dir(path)
            shutil.rmtree(path)

    def prepare(self, boot, session, resources, fetch, *, discs=(), descriptors=None, generation=None):
        """Return a complete immutable view. Only fetch the listed exact paths."""
        self._identity(boot, session)
        if generation is not None and (not isinstance(generation, str) or not SHA256.fullmatch(generation)):
            raise ValueError("Invalid Gaming cache generation")
        resources = tuple(resources)
        if (not resources or not all(isinstance(item, Resource) for item in resources)
                or len({item.path for item in resources}) != len(resources)):
            raise ValueError("Invalid Gaming dependency set")
        discs = tuple(discs)
        if discs and (len(discs) < 2 or len(set(discs)) != len(discs)
                      or not set(discs).issubset(item.path for item in resources)):
            raise ValueError("Invalid Gaming playlist")
        playlist = "".join(f"./{path}\n" for path in discs).encode("utf-8")
        descriptors = {key: list(paths) for key, paths in (descriptors or {}).items()}
        paths = {item.path for item in resources}
        if any(key not in paths or not set(files).issubset(paths) for key, files in descriptors.items()):
            raise ValueError("Gaming descriptor outside the verified dependency set")
        unique = {}
        for item in resources:
            previous = unique.setdefault(item.sha256, item)
            if previous.size != item.size:
                raise ValueError("Inconsistent Gaming object length")
        folder = self.sessions / session
        desired = {"boot": boot, "session": session, "resources": [asdict(item) for item in resources]}
        if generation is not None:
            desired["generation"] = generation
        if playlist:
            desired["discs"] = list(discs)
        if descriptors:
            desired["descriptors"] = descriptors
        with self.lock():
            self._discard_interrupted()
            if folder.exists():
                _private_dir(folder)
                if self._manifest(folder) != desired or not all(
                    self._verified(self.objects / item.sha256, item) for item in unique.values()
                ):
                    raise ValueError("Gaming session collision or damaged object")
                tree = folder / "tree"
                tree_info = tree.lstat()
                if (not stat.S_ISDIR(tree_info.st_mode) or tree_info.st_uid != os.geteuid()
                        or tree_info.st_mode & 0o022):
                    raise ValueError("Unsafe Gaming session tree")
                for item in resources:
                    link = tree / item.path
                    if not link.is_symlink() or link.readlink() != self.objects / item.sha256:
                        raise ValueError("Damaged Gaming session resource link")
                if playlist:
                    entry = tree / DISC_PLAYLIST
                    if not stat.S_ISREG(entry.lstat().st_mode) or entry.read_bytes() != playlist:
                        raise ValueError("Damaged Gaming playlist")
                verify_descriptors(tree, descriptors)
                return tree
            pins = self._pins()
            missing = []
            for item in unique.values():
                path = self.objects / item.sha256
                if not self._verified(path, item):
                    if item.sha256 in pins:
                        raise ValueError("Pinned Gaming object damaged")
                    if path.exists() or path.is_symlink():
                        path.unlink()
                    missing.append(item)
            self._ensure_space(sum(item.size for item in missing), pins | unique.keys())
            for item in missing:
                self._download(item, fetch)
            for item in unique.values():
                os.utime(self.objects / item.sha256, None)
            with TemporaryDirectory(dir=self.sessions, prefix=".stage-") as directory:
                pending = Path(directory)
                (pending / "tree").mkdir(mode=0o700)
                for item in resources:
                    link = pending / "tree" / item.path
                    link.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    link.symlink_to(self.objects / item.sha256)
                verify_descriptors(pending / "tree", descriptors)
                if playlist:
                    with (pending / "tree" / DISC_PLAYLIST).open("xb") as stream:
                        stream.write(playlist)
                        stream.flush()
                        os.fchmod(stream.fileno(), 0o400)
                        os.fsync(stream.fileno())
                manifest = pending / "lease.json"
                with manifest.open("x", encoding="utf-8") as stream:
                    json.dump(desired, stream, sort_keys=True)
                    stream.flush()
                    os.fsync(stream.fileno())
                for base, _, _ in os.walk(pending, topdown=False):
                    _sync(base)
                os.rename(pending, folder)
                _sync(self.sessions)
            return folder / "tree"

    def release(self, boot, session):
        """Caller must already have proved the game and its descendants exited."""
        self._identity(boot, session)
        folder = self.sessions / session
        with self.lock():
            if not folder.exists():
                return False
            _private_dir(folder)
            if self._manifest(folder)["boot"] != boot:
                raise ValueError("Gaming cache session owner mismatch")
            shutil.rmtree(folder)
            _sync(self.sessions)
            return True

    def port_workspace(self, consumer_path):
        """Use a persistent path assigned by the consumer, outside the cache."""
        target = Path(consumer_path).resolve()
        if target == self.personal_root or not target.is_relative_to(self.personal_root):
            raise ValueError("Port data must stay inside the personal Gaming root")
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private_dir(target)
        return target

    def clean(self):
        with self.lock():
            return self._ensure_space(0, self._pins())
