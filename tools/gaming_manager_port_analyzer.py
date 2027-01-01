#!/usr/bin/env python3
"""GM-R07-P1: deterministic, unsigned analysis of a local builder bundle."""
import argparse
from pathlib import Path, PurePosixPath
import re
import stat

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
import gaming_manager_squashfs_build as gb

SCHEMA = "gaming-manager-port-analysis/1"
REFERENCE_LINK_BPS = 100000000
CATEGORIES = {
    "video": {".mp4", ".mkv", ".avi", ".webm", ".mov", ".ogv", ".bik", ".bk2", ".thp", ".sfd", ".wmv"},
    "audio": {".wav", ".ogg", ".opus", ".mp3", ".flac", ".aac", ".m4a", ".brstm", ".adx", ".wem"},
    "texture": {".png", ".jpg", ".jpeg", ".dds", ".ktx", ".ktx2", ".tga", ".bmp", ".webp", ".tpl", ".astc"},
    "archive": {".zip", ".7z", ".rar", ".gz", ".xz", ".zst", ".pak", ".arc", ".szs", ".lz", ".bundle"},
    "text": {".txt", ".json", ".xml", ".csv", ".yaml", ".yml", ".ini", ".cfg", ".lang"},
    "model": {".obj", ".fbx", ".gltf", ".glb", ".dae", ".bmd", ".bdl"},
}
STARTUP_TOKENS = {"boot", "startup", "init", "intro", "splash", "menu", "title", "loading"}


def require(ok, reason):
    native.require(ok, "ANALYZER_" + reason)


def classify(path):
    name = PurePosixPath(path)
    suffix = name.suffix.casefold()
    category = next((k for k, values in CATEGORIES.items() if suffix in values), "unknown")
    tokens = set(re.split(r"[^a-z0-9]+", path.casefold()))
    return category, bool(tokens & STARTUP_TOKENS)


def analyze(port, report, *, reference_link_bps=REFERENCE_LINK_BPS):
    """Pure analysis; the caller must establish provenance of the build report."""
    native.validate_structure(port)
    require(type(reference_link_bps) is int and 0 < reference_link_bps <= 10**12, "LINK")
    require(isinstance(report, dict) and report.get("schema") == "gaming-manager-squashfs-build/1"
            and report.get("signed") is False and report.get("published") is False, "BUILD_REPORT")
    entries = port["entries"]
    files = [r for r in entries if r["kind"] == "file"]
    dirs = len(entries) - len(files)
    require(report.get("resource_revision") == port["revision"]
            and report.get("data_bytes") == port["data_bytes"]
            and report.get("files") == len(files) and report.get("directories") == dirs, "INVENTORY_BINDING")
    require(port["data_bytes"] <= gb.MAX_IMAGE, "DATA_LIMIT")
    image = report.get("image")
    require(isinstance(image, dict) and set(image) == {"bytes", "sha256", "block_bytes", "blocks"}, "IMAGE")
    size = image["bytes"]
    require(type(size) is int and 0 < size <= gb.MAX_IMAGE and size % 4096 == 0
            and native.valid_hash(image["sha256"]) and image["block_bytes"] == sq.BLOCK
            and isinstance(image["blocks"], list) and len(image["blocks"]) == (size+sq.BLOCK-1)//sq.BLOCK
            and all(native.valid_hash(x) for x in image["blocks"]), "IMAGE")
    v = sq.verity(report.get("verity"), size)
    groups = {k: {"files": 0, "bytes": 0} for k in sorted([*CATEGORIES, "unknown"])}
    hints = []
    for row in files:
        category, startup = classify(row["path"])
        group = groups[category]
        group["files"] += 1
        group["bytes"] += row["bytes"]
        if startup:
            hints.append(row["path"])
    # These are physical image geometry, not a file-to-block map.
    count = len(image["blocks"])
    targets = {}
    for target in sorted(port["runtime_targets"]):
        targets[target] = {
            "engine_abi": port["engine"]["abi"],
            "declared": True,
            "hardware_validation": "PENDING",
            "storage_budget_bytes": None,
            "minimum_image_and_tree_bytes": size + v["tree_bytes"],
        }
    return {
        "schema": SCHEMA,
        "identity": {"port_id": port["port_id"], "variant": port["variant"],
                     "resource_revision": port["revision"],
                     "port_digest": native.sha(native.canonical(port)),
                     "engine": dict(port["engine"]), "image_sha256": image["sha256"],
                     "tree_sha256": v["tree_sha256"], "verity_root_hash": v["root_hash"]},
        "inventory": {"files": len(files), "directories": dirs, "data_bytes": port["data_bytes"],
                      "largest_file_bytes": max(r["bytes"] for r in files),
                      "empty_files": sum(r["bytes"] == 0 for r in files), "categories": groups},
        "image": {"bytes": size, "block_bytes": sq.BLOCK, "block_count": count,
                  "final_block_bytes": size - (count-1)*sq.BLOCK,
                  "tree_bytes": v["tree_bytes"], "physical_file_mapping": "PENDING_P2"},
        "startup": {"method": "PATH_TOKEN_HEURISTIC", "candidate_paths": hints,
                    "physical_priority_blocks": None, "observed": False},
        "network": {"reference_link_bps": reference_link_bps,
                    "nominal_image_transfer_lower_bound_ms": (size*8000+reference_link_bps-1)//reference_link_bps,
                    "effective_throughput_bytes_s": None, "measured": False},
        "targets": targets,
        "editorial_state": "GENERATED", "validated": False,
        "signed": False, "published": False,
    }


def regular(path):
    path = gb.canonical_path(path)
    require(stat.S_ISREG(path.stat().st_mode), "REGULAR_FILE")
    return path


def read_json(path):
    path = regular(path)
    with path.open("rb") as stream:
        return native.decode(stream.read(native.LIMIT+1))


def analyze_bundle(port, directory, *, reference_link_bps=REFERENCE_LINK_BPS):
    """Read only a local build bundle. Recheck exact image/tree bytes against metadata."""
    directory = gb.canonical_path(directory)
    cloud = (Path.home()/"GamingCloud").resolve()
    require(directory.is_dir() and not directory.is_relative_to(cloud), "LOCAL_ONLY")
    report = read_json(directory/"report.json")
    result = analyze(port, report, reference_link_bps=reference_link_bps)
    require(read_json(directory/"inventory.json") == port["entries"], "INVENTORY_FILE")
    image = regular(directory/"game.squashfs")
    before = gb.signature(image.stat())
    size, digest, blocks = sq.image_index(image)
    require(gb.signature(image.stat()) == before, "IMAGE_CHANGED")
    require((size, digest, blocks) == (report["image"]["bytes"], report["image"]["sha256"],
                                      report["image"]["blocks"]), "IMAGE_BYTES")
    dv.tree_check(regular(directory/"hash.verity"), report["verity"])
    # Hash comparison is not signature authentication or independent extraction.
    result["bundle_check"] = "IMAGE_AND_TREE_HASHES_MATCH_LOCAL_REPORT"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=Path, required=True, help="Unsigned native port draft JSON")
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--reference-link-bps", type=int, default=REFERENCE_LINK_BPS)
    args = parser.parse_args()
    port = read_json(args.port)
    result = analyze_bundle(port, args.build_dir, reference_link_bps=args.reference_link_bps)
    print(native.canonical(result).decode("utf-8"))


if __name__ == "__main__":
    main()
