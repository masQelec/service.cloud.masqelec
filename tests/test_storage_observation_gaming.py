"""C14-C1: Gaming topology is independent of the multimedia decision."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lib import storage_observation as observation
from lib import rclone_two_mount_plan as plan


def row(number, device, root, target, source, options="ro", kind="fuse.rclone"):
    return f"{number} 27 {device} {root} {target} {options} - {kind} {source} {options}"


BASE = row(30, "8:1", "/", "/storage", "/dev/mmcblk0", "rw", "ext4")
GAMING = row(40, "0:40", "/", plan.GAMING_ROOT, "gaming_crypt:")


def media_v2():
    roots = [row(50 + i, f"0:{50 + i}", "/", root, f"media{i}:")
             for i, root in enumerate(plan.FUSE_ROOTS)]
    binds = [row(60 + n, f"0:{50 + i}", "/" + folder, target, f"media{i}:")
             for n, (_, i, folder, target) in enumerate(plan.BIND_MAP)]
    return "\n".join(roots + binds)


class GamingObservationTests(unittest.TestCase):
    def test_only_gaming_is_not_partial_multimedia(self):
        text = BASE + "\n" + GAMING
        self.assertEqual(observation.presence(text), "ABSENT")
        self.assertEqual(observation.gaming_topology(text),
                         ("PRESENT_READ_ONLY", "UNVERIFIED"))

    def test_media_independent_of_missing_or_degraded_gaming(self):
        text = BASE + "\n" + media_v2()
        self.assertEqual(observation.presence(text), "PRESENT")
        self.assertEqual(observation.gaming_topology(text), ("ABSENT", "NOT_MOUNTED"))
        wrong = row(40, "0:40", "/", plan.GAMING_ROOT, "gaming_crypt:", "rw")
        text += "\n" + wrong
        self.assertEqual(observation.presence(text), "PRESENT")
        self.assertEqual(observation.gaming_topology(text), ("DEGRADED", "UNVERIFIED"))

    def test_partial_media_and_unrelated_mounts(self):
        unrelated = row(41, "0:41", "/", "/storage/.mnt/other", "other:")
        self.assertEqual(observation.presence(BASE + "\n" + unrelated), "ABSENT")
        partial = row(50, "0:50", "/", plan.FUSE_ROOTS[0], "media:")
        self.assertEqual(observation.presence(BASE + "\n" + GAMING + "\n" + partial), "PARTIAL")

    def test_unknown_and_stacked_topology(self):
        self.assertEqual(observation.presence("truncated"), "UNKNOWN")
        self.assertEqual(observation.gaming_topology("truncated"), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(observation.gaming_topology(BASE + "\n" + GAMING + "\n" + GAMING),
                         ("DEGRADED", "UNVERIFIED"))

    def test_legacy_media_preserved(self):
        legacy = "\n".join(row(70 + n, f"0:{70 + n}", "/", target, "legacy:")
                           for n, target in enumerate(sorted(observation.LEGACY)))
        self.assertEqual(observation.presence(BASE + "\n" + legacy + "\n" + GAMING), "PRESENT")

    def test_headless_read_uses_same_mount_snapshot_offline(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mountinfo"
            path.write_text(BASE + "\n" + GAMING)
            with patch.object(observation, "physical_link", return_value="DOWN"), \
                    patch.object(observation.storage_retry, "link_available", return_value=False), \
                    patch.object(observation.quiesce, "read_state") as state:
                result = observation.read(Path(directory), mountinfo=path)
            self.assertEqual(result["route"], "UNAVAILABLE")
            self.assertEqual(result["presence"], "ABSENT")
            self.assertEqual(result["gaming_presence"], "PRESENT_READ_ONLY")
            self.assertEqual(result["gaming_mount_health"], "UNVERIFIED")
            self.assertEqual(result["oauth"], "UNKNOWN")
            state.assert_not_called()


if __name__ == "__main__":
    unittest.main()
