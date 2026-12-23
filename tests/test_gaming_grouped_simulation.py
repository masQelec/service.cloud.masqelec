"""Integration transport simulation: grouped publication is atomic."""

import unittest

from lib import gaming_catalog as c
from test_gaming_catalog_v2 import GitHubSimulation


def sample(count):
    descriptors = {}
    payloads = {}

    for index in range(count):
        raw = b"\x89PNG\r\n\x1a\n" + str(index).encode()
        digest = c.digest(raw)

        descriptors[digest] = {
            "sha256": digest,
            "bytes": len(raw),
            "type": "image/png",
        }

        payloads[digest] = raw

    return descriptors, payloads


class GroupedSimulationTests(unittest.TestCase):

    def test_grouped_visibility_and_idempotency(self):
        remote = GitHubSimulation()
        descriptors, payloads = sample(10)

        def loader(image):
            return payloads[image["sha256"]]

        first = remote.put_media_grouped(descriptors, loader)

        self.assertEqual(first, {
            "existing": 0,
            "uploaded": 10,
            "commits": 1,
        })

        self.assertEqual(len(remote.grouped_commits), 1)
        self.assertEqual(len(remote.files), 10)

        second = remote.put_media_grouped(descriptors, loader)

        self.assertEqual(second, {
            "existing": 10,
            "uploaded": 0,
            "commits": 0,
        })

        self.assertEqual(len(remote.grouped_commits), 1)

    def test_interruption_preserves_previous_remote_state(self):
        remote = GitHubSimulation()
        descriptors, payloads = sample(10)

        last = sorted(descriptors)[-1]
        remote.fail_path = c.media_path(descriptors[last])

        with self.assertRaises(OSError):
            remote.put_media_grouped(
                descriptors,
                lambda image: payloads[image["sha256"]],
            )

        self.assertEqual(remote.files, {})
        self.assertEqual(remote.grouped_commits, [])
        self.assertEqual(remote.puts, [])

        remote.fail_path = None

        result = remote.put_media_grouped(
            descriptors,
            lambda image: payloads[image["sha256"]],
        )

        self.assertEqual(result["uploaded"], 10)
        self.assertEqual(result["commits"], 1)

    def test_authorization_withdrawal_before_visibility(self):
        remote = GitHubSimulation()
        descriptors, payloads = sample(5)
        checks = 0

        def guard():
            nonlocal checks
            checks += 1

            if checks > len(descriptors):
                raise PermissionError("Authorization withdrawn")

        with self.assertRaises(PermissionError):
            remote.put_media_grouped(
                descriptors,
                lambda image: payloads[image["sha256"]],
                guard,
            )

        self.assertEqual(remote.files, {})
        self.assertEqual(remote.grouped_commits, [])
