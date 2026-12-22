"""Known Gaming resource paths shared by the inventory and the client cache."""
from dataclasses import dataclass
import re

ROOTS = frozenset(("roms", "bios", "ports", "ports_scripts"))
SHA256 = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,48}")


def relative_path(path):
    if (not isinstance(path, str) or not path or len(path) > 1024
            or any(ord(char) < 32 or ord(char) == 127 or char in "\\:?#" for char in path)):
        raise ValueError("Invalid Gaming resource path")
    # Literal percent signs are valid filesystem names.
    # Reject encoded octets to prevent ambiguous path decoding.
    if re.search(r"%[0-9A-Fa-f]{2}", path):
        raise ValueError("Encoded Gaming resource path")
    components = path.split("/")
    if (components[0] not in ROOTS or len(components) < (3 if components[0] == "roms" else 2)
            or any(part in ("", ".", "..") for part in components)):
        raise ValueError("Invalid Gaming resource path")
    return path


@dataclass(frozen=True)
class Resource:
    path: str
    size: int
    sha256: str

    def __post_init__(self):
        relative_path(self.path)
        if (type(self.size) is not int or self.size <= 0 or not isinstance(self.sha256, str)
                or not SHA256.fullmatch(self.sha256)):
            raise ValueError("Invalid Gaming resource integrity")
