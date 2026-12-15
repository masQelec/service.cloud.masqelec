"""Local Ubuntu journal. Only confirmed exact-path changes are exportable."""
from dataclasses import asdict, dataclass
from pathlib import Path
import json

from .gaming_resources import IDENTIFIER, Resource, relative_path
from .rclone_two_mount_journal import _private_dir, _replace_private, locked


@dataclass(frozen=True)
class RemoteProof:
    state: str
    size: int | None = None
    sha256: str | None = None


class InventoryJournal:
    def __init__(self, state_root):
        self.root = Path(state_root) / "gaming-inventory-v1"
        self.root.mkdir(mode=0o700, exist_ok=True)
        _private_dir(self.root)
        self.file = self.root / "state.json"

    def read(self):
        try:
            value = json.loads(self.file.read_bytes())
        except FileNotFoundError:
            return {"schema": 1, "intent": 0, "revision": 0, "pending": {}, "confirmed": []}
        if value.get("schema") != 1:
            raise ValueError("Unknown Gaming inventory version")
        return value

    def write(self, data):
        _replace_private(self.file, (json.dumps(data, sort_keys=True) + "\n").encode())

    def current(self, identifier):
        for item in reversed(self.read()["confirmed"]):
            if item["id"] == identifier:
                return item if item["operation"] != "remove" else None
        return None

    def observe(self, events):
        if not events:
            return
        with locked(str(self.root / "transaction")):
            state = self.read()
            observed = state.setdefault("observed", {})
            for path, action in events.items():
                relative_path(path)
                if action not in ("write", "remove"):
                    raise ValueError("Invalid Gaming observation")
                state["intent"] += 1
                observed[path] = {"intent": state["intent"], "action": action}
            self.write(state)

    def complete_observation(self, path, expected):
        with locked(str(self.root / "transaction")):
            state = self.read()
            observations = state.get("observed", {})
            if observations.get(path) == expected:
                del observations[path]
                self.write(state)

    def record(self, identifier, operation, path, *, size=None, sha256=None):
        """Record a local action; do not treat VFS acceptance as remote commit."""
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise ValueError("Invalid Gaming inventory ID")
        relative_path(path)
        if operation in ("add", "modify"):
            resource = asdict(Resource(path, size, sha256))
        elif operation == "remove" and size is None and sha256 is None:
            resource = {"path": path}
        else:
            raise ValueError("Invalid Gaming inventory operation")
        with locked(str(self.root / "transaction")):
            state = self.read()
            state["intent"] += 1
            intent = state["intent"]
            state["pending"][identifier] = {"intent": intent, "operation": operation, **resource}
            self.write(state)
            return intent

    def confirm(self, identifier, intent, *, quiet, probe, observation=None):
        """Check one exact remote path through an injected authenticated reader."""
        if quiet is not True:
            return False
        with locked(str(self.root / "transaction")):
            pending = self.read()["pending"].get(identifier)
        if pending is None or pending["intent"] != intent:
            return False
        proof = probe(pending["path"])
        if not isinstance(proof, RemoteProof):
            return False
        if pending["operation"] == "remove":
            matches = proof.state == "absent"
        else:
            matches = (proof.state == "present" and proof.size == pending["size"]
                       and proof.sha256 == pending["sha256"])
        if not matches:
            return False
        with locked(str(self.root / "transaction")):
            state = self.read()
            if state["pending"].get(identifier) != pending:
                return False
            observations = state.get("observed", {})
            if observation is not None:
                if observations.get(pending["path"]) != observation:
                    return False
                del observations[pending["path"]]
            del state["pending"][identifier]
            state["revision"] += 1
            parts = pending["path"].split("/")
            system = parts[1] if parts[0] == "roms" else parts[0]
            state["confirmed"].append({**pending, "id": identifier, "revision": state["revision"],
                                       "platform": system})
            self.write(state)
            return True

    def confirmed_since(self, revision):
        with locked(str(self.root / "transaction")):
            state = self.read()
        if type(revision) is not int or not 0 <= revision <= state["revision"]:
            raise ValueError("Invalid Gaming inventory cursor")
        return {"schema": 1, "revision": state["revision"],
                "operations": [change for change in state["confirmed"] if change["revision"] > revision]}
