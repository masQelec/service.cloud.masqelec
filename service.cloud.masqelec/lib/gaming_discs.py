"""Signed optical-disc dependencies and validation of descriptor references."""
from pathlib import PurePosixPath
import re
import unicodedata

from .gaming_resources import relative_path

SELF_CONTAINED = frozenset((".chd", ".iso", ".pbp"))
DESCRIPTORS = frozenset((".cue", ".gdi"))
TRACK_FILES = frozenset((".bin", ".img", ".raw", ".wav", ".aiff", ".aif", ".mp3", ".flac", ".cdt"))
IMPLICIT_FILES = frozenset((".sbi", ".sub"))
MAX_DESCRIPTOR_BYTES = 256 * 1024
CUE_FILE = re.compile(r'(?:"([^"]+)"|(\S+))\s+(?:BINARY|MOTOROLA|AIFF|WAVE|MP3|FLAC)', re.I)
CUE_TEXT = re.compile(r'"([^"]+)"|(\S+)')
CUE_METADATA = frozenset(("REM", "TITLE", "PERFORMER", "SONGWRITER", "CATALOG", "FLAGS", "ISRC",
                          "TRACK", "INDEX", "PREGAP", "POSTGAP"))
GDI_TRACK = re.compile(r'(\d+)\s+(\d+)\s+([04])\s+(\d+)\s+(?:"([^"]+)"|([^\s"]+))\s+(\d+)')


def disc_dependencies(launch, resources):
    """Return the signed descriptor/sidecar paths in disk order."""
    discs = launch.get("discs", (launch["primary"],) if "primary" in launch else ())
    declared = launch.get("disc_files", {})
    if not set(declared).issubset(discs):
        raise ValueError("Gaming sidecars refer to an unselected disc")
    result = {}
    for key in discs:
        disc = resources.get(key, {})
        path = PurePosixPath(disc["path"]) if "path" in disc else None
        if path is None or path.suffix.lower() not in DESCRIPTORS:
            if key in declared:
                raise ValueError("Sidecars require a CUE/GDI descriptor")
            continue
        files = declared.get(key, ())
        if disc.get("kind") != "disc" or not files or disc["bytes"] > MAX_DESCRIPTOR_BYTES:
            raise ValueError("Missing or oversized signed disc descriptor")
        sidecars = []
        for item in files:
            entry = resources.get(item, {})
            if entry.get("kind") != "disc_file":
                raise ValueError("Unknown Gaming disc sidecar")
            candidate = PurePosixPath(relative_path(entry["path"]))
            extension = candidate.suffix.lower()
            implicit = extension in IMPLICIT_FILES and candidate.with_suffix("") == path.with_suffix("")
            if not candidate.is_relative_to(path.parent) or (extension not in TRACK_FILES and not implicit):
                raise ValueError("Gaming disc sidecar outside its authorised directory")
            sidecars.append(str(candidate))
        if len(set(sidecars)) != len(sidecars):
            raise ValueError("Duplicate signed sidecar path")
        result[str(path)] = tuple(sidecars)
    return result


def _references(path, text):
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if path.suffix.lower() == ".cue":
        names = []
        for line in lines:
            fields = line.split(maxsplit=1)
            directive = fields[0].upper()
            if directive in CUE_METADATA:
                continue
            pattern = {"FILE": CUE_FILE, "CDTEXTFILE": CUE_TEXT}.get(directive)
            match = pattern.fullmatch(fields[1]) if pattern is not None and len(fields) == 2 else None
            if match is None:
                raise ValueError("Unsupported CUE directive or filename")
            names.append(match[1] or match[2])
        return names

    if not lines or not re.fullmatch(r"[0-9]{1,6}", lines[0]) or int(lines[0]) != len(lines) - 1:
        raise ValueError("Invalid GDI track count")
    names = []
    for index, line in enumerate(lines[1:], 1):
        match = GDI_TRACK.fullmatch(line)
        if match is None or match[1] != str(index):
            raise ValueError("Invalid GDI track order")
        names.append(match[5] or match[6])
    return names


def verify_descriptors(tree, descriptions):
    """Validate verified bytes before publishing the local session tree."""
    for path, signed in descriptions.items():
        with (tree / path).open("rb") as stream:
            raw = stream.read(MAX_DESCRIPTOR_BYTES + 1)
        verify_descriptor(path, signed, raw)


def verify_descriptor(path, signed, raw):
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    if len(raw) > MAX_DESCRIPTOR_BYTES or any(char not in "\t\n" and
            unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in text):
        raise ValueError("Invalid Gaming disc descriptor text")
    descriptor = PurePosixPath(path)
    names = _references(descriptor, text)
    resolved = []
    for name in names:
        if any(part in ("", "..") for part in name.split("/")):
            raise ValueError("Unsafe relative disc reference")
        resolved.append(relative_path(str(descriptor.parent / PurePosixPath(name))))
    explicit = tuple(name for name in signed if PurePosixPath(name).suffix.lower() not in IMPLICIT_FILES)
    if not resolved or tuple(dict.fromkeys(resolved)) != explicit:
        raise ValueError("Disc descriptor differs from the signed references")
