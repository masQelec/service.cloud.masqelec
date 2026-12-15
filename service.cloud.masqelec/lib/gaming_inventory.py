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

    def confirm(self, identifier, intent, *, quiet, probe):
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
            del state["pending"][identifier]
            state["revision"] += 1
            state["confirmed"].append({**pending, "id": identifier, "revision": state["revision"]})
            self.write(state)
            return True

    def confirmed_since(self, revision):
        with locked(str(self.root / "transaction")):
            state = self.read()
        if type(revision) is not int or not 0 <= revision <= state["revision"]:
            raise ValueError("Invalid Gaming inventory cursor")
        return {"schema": 1, "revision": state["revision"],
                "operations": [change for change in state["confirmed"] if change["revision"] > revision]}
