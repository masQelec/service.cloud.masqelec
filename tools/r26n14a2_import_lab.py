"""Offline R26-N14-A2: verify the eight pinned C13/2 deliveries in a scratch inbox.

Run on the Ubuntu producer with PYTHONPATH pointing at the Cloud addon.
No network transport, live profile, authorization marker or publication.
"""
import argparse
from collections import Counter
import hashlib
from pathlib import Path
import shutil
import tempfile

from lib import gaming_catalog as c
from lib import gaming_editorial as editorial
from lib import gaming_navigation as nav

SUMMARY_SHA = "70991d4d9ab3db98e23d802f05e71163b1ab452db4b421a6384ee8c21a99c934"
GENERATION = "f7bdec348cac149f247f4daf82620f54d60829509f2036a2f5d2cc9f302ce73e"
BATCHES = (
    ("41479d6efc6ccc58d140f9885b08c976db6608e4859bfed343a8f4f10291b013", 481),
    ("7c9fc040590045d44dc94703e74944908c035543ddf80b80db7a54c19761e3e4", 490),
    ("f3bc33d4b7e8346bc2b30fa83c6c4c0d16717a40c3d01b00e97d5aea80abc847", 467),
    ("6a069afab5156a564031bafda68d6afa1fcb9148c44ba68fa971a3b1f9c310a8", 489),
    ("f4dd70c6615d9fbd2ef3c4491a520a706713b4aeb4c3f92f662100eca1d5ceb6", 488),
    ("382c11bb76c2c47e7b96bd808c9ade03fbb0754fc50459de781741731b59781b", 483),
    ("2595c2d6ae9da4188cee002727656fa348576416addf8ff6839bee4f1c6c8945", 498),
    ("9b082701b451416961f14ebe9713de5262825f4661fc638d4548f96b806820ca", 39),
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class LocalTransport:
    """Verify descriptors and discard payloads. Never contact a remote."""
    def __init__(self):
        self.objects = {}

    def put_media_grouped(self, descriptors, loader, guard):
        for digest, image in sorted(descriptors.items()):
            guard()
            raw = loader(image)
            require(hashlib.sha256(raw).hexdigest() == digest, "MEDIA_DIGEST")
            require(len(raw) == image["bytes"], "MEDIA_LENGTH")
            require(self.objects.setdefault(digest, dict(image)) == image,
                    "MEDIA_DESCRIPTOR_CONFLICT")


def validate_batches(mapping, output, batches, staging, *, log=print):
    """Use actual importer and ACK with a baseline reconstructed from mapping."""
    generation = mapping["generation"]
    require(mapping["library"] == nav.LIBRARY, "LIBRARY_MISMATCH")
    require(nav.fullmatch(c.SHA, generation), "GENERATION_INVALID")
    data = {"games": {}}
    for path, item in mapping["games"].items():
        identity = item["gc_id"]
        require(identity == nav.game_id(path), "GAME_ID_MISMATCH")
        require(identity not in data["games"], "DUPLICATE_MAPPING")
        require(nav.fullmatch(c.SHA, item["resource_revision"]), "REVISION_INVALID")
        data["games"][identity] = {
            "resource_revision": item["resource_revision"],
            "title": Path(path).stem, "description": "", "images": {},
        }
    original = {key: row["resource_revision"] for key, row in data["games"].items()}
    transport = LocalTransport()
    seen, totals, repeated_totals = set(), Counter(), Counter()
    with tempfile.TemporaryDirectory(prefix="r26n14a2-", dir=staging) as tmp:
        inbox = Path(tmp) / "inbox"
        generations = inbox / "generations"
        inbox.mkdir(mode=0o700)
        generations.mkdir(mode=0o700)
        for sha, expected in batches:
            require(nav.fullmatch(c.SHA, sha), "BATCH_DIGEST_INVALID")
            source, target = output / sha, generations / sha
            require(source.is_dir() and not source.is_symlink(), "BATCH_DIRECTORY")
            shutil.copytree(source, target, symlinks=True)
            marker = inbox / editorial.READY
            marker.write_bytes(c.encode({"schema": 2, "sha256": sha}))
            marker.chmod(0o600)
            batch = editorial.Batch.load(inbox)
            require(batch is not None and batch.digest == sha, "BATCH_LOAD")
            entries = batch.document["games"]
            require(batch.document["inventory_generation"] == generation, "BATCH_GENERATION")
            require(len(entries) == expected and not seen.intersection(entries), "BATCH_GAMES")
            states = batch.merge(data, frozenset({generation}), transport)
            counts = Counter(states.values())
            require(states.keys() == entries.keys() and set(counts) <= {"APPLIED", "UNCHANGED"},
                    "IMPORT_STATES=" + str(dict(counts)))
            for identity, entry in entries.items():
                current = data["games"][identity]
                require(current["resource_revision"] == entry["resource_revision"], "RESOURCE_REVISION_CHANGED")
                require(all(current.get(k) == v for k, v in entry["metadata"].items()), "METADATA_MISMATCH")
                require(all(current["images"].get(k) == v for k, v in entry["images"].items()), "IMAGE_MISMATCH")
            # Exercise the provider's verified local image reader on every distinct object.
            descriptors = {image["sha256"]: image for entry in entries.values()
                           for image in entry["images"].values()}
            for digest, image in descriptors.items():
                require(hashlib.sha256(batch.verified_image(image)).hexdigest() == digest,
                        "VERIFIED_IMAGE_MISMATCH")
            repeated = batch.merge(data, frozenset({generation}), transport)
            require(repeated.keys() == entries.keys() and set(repeated.values()) == {"UNCHANGED"}, "REPLAY_CHANGED")
            batch.acknowledge({"manifest": {"generation": generation}}, states)
            ack = editorial.read_ack(inbox)
            require(ack == {"schema": 2, "sha256": sha, "library": nav.LIBRARY,
                            "generation": generation, "games": states}, "ACK_MISMATCH")
            require(editorial.Batch.load(inbox) is None, "ACK_REPLAY_NOT_SUPPRESSED")
            seen.update(entries)
            totals.update(counts)
            repeated_totals.update(repeated.values())
            log(f"BATCH={sha} GAMES={expected} APPLIED={counts['APPLIED']} "
                f"UNCHANGED={counts['UNCHANGED']} ACK=PASS REPLAY=PASS IMAGES=PASS")
            marker.unlink()
            (inbox / editorial.ACK).unlink()
            shutil.rmtree(target)
    require(original == {key: row["resource_revision"] for key, row in data["games"].items()},
            "MAPPING_REVISIONS_CHANGED")
    roles = Counter(role for row in data["games"].values() for role in row["images"])
    return {
        "CATALOG_GAMES": len(data["games"]), "EDITORIAL_GAMES": len(seen),
        "APPLIED": totals["APPLIED"], "UNCHANGED": totals["UNCHANGED"],
        "STALE": totals["STALE"], "INVALID": totals["INVALID"],
        "REPLAY_UNCHANGED": repeated_totals["UNCHANGED"],
        "UNIQUE_MEDIA_OBJECTS": len(transport.objects),
        "UNIQUE_MEDIA_BYTES": sum(image["bytes"] for image in transport.objects.values()),
        "IMAGE_REFERENCES": sum(roles.values()), "COVERS": roles["cover"],
        "LOGOS": roles["logo"], "SCREENSHOTS": roles["screenshot"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path.home() / "GitHub/gamingcloud-scraper/skyscraper")
    parser.add_argument("--batches-dir", type=Path, help="Relocated original batches (summary hash remains pinned)")
    args = parser.parse_args()
    base = args.base.resolve(strict=True)
    raw = (base / "reports/r26n13e-consolidation.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SUMMARY_SHA, "SUMMARY_SHA_MISMATCH")
    summary = c.decode(raw)
    require(summary["generation"] == GENERATION, "SUMMARY_GENERATION")
    require(tuple((item["sha256"], item["games"]) for item in summary["batches"]) == BATCHES,
            "BATCH_SET_MISMATCH")
    mapping = c.decode((base / "reports/r26n13d-master-mapping.json").read_bytes())
    require(mapping["generation"] == GENERATION and len(mapping["games"]) == 3489, "MAPPING_GENERATION_OR_SIZE")
    output = (args.batches_dir or Path(summary["output"])).resolve(strict=True)
    staging = (base / "staging").resolve(strict=True)
    # Test exclusively inside a fresh temporary directory. No production transport.
    print("===== R26-N14-A2 OFFLINE IMPORT LAB =====")
    stats = validate_batches(mapping, output, BATCHES, staging)
    expected = {"CATALOG_GAMES": 3489, "EDITORIAL_GAMES": 3435, "STALE": 0, "INVALID": 0,
                "REPLAY_UNCHANGED": 3435, "UNIQUE_MEDIA_OBJECTS": 9722,
                "UNIQUE_MEDIA_BYTES": 449373203, "IMAGE_REFERENCES": 10271,
                "COVERS": 3404, "LOGOS": 3432, "SCREENSHOTS": 3435}
    require(all(stats[k] == v for k, v in expected.items()), "FINAL_COUNTS_MISMATCH")
    require(stats["APPLIED"] + stats["UNCHANGED"] == 3435, "FINAL_STATES_MISMATCH")
    for key, value in stats.items():
        print(f"{key}={value}")
    for line in ("RESOURCE_REVISIONS_PRESERVED=PASS", "REAL_C13_MERGE=PASS", "REAL_C13_ACK=PASS",
                 "BASELINE=RECONSTRUCTED_MAPPING", "MASTER_MODIFIED=NO", "REMOTE_TRANSPORT=NO",
                 "SCREENSCRAPER_REQUESTS=0", "GAMINGCLOUD_WRITE=NO", "PUBLICATION=NO", "R26N14A2=PASS"):
        print(line)


if __name__ == "__main__":
    main()
