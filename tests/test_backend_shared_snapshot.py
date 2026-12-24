import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

from lib.cloud_daemon import Daemon
from lib import gaming_snapshot_cache as snapshots


class SharedSnapshotTests(unittest.TestCase):

    def test_worker_reuses_dispatcher_cache(self):
        cache = snapshots.SnapshotCache()
        observed = []

        def tick(schedule, *, offline):
            observed.append(
                (snapshots.active(), schedule, offline)
            )

        daemon = SimpleNamespace(
            ipc=SimpleNamespace(cache=cache),
            catalog=SimpleNamespace(tick=tick),
        )

        schedule = object()

        with ThreadPoolExecutor(max_workers=1) as pool:
            for _ in range(3):
                pool.submit(
                    Daemon.catalog_tick,
                    daemon,
                    schedule,
                    offline=False,
                ).result()

            self.assertIsNone(
                pool.submit(snapshots.active).result()
            )

        self.assertEqual(
            observed,
            [(cache, schedule, False)] * 3,
        )
        self.assertIsNone(snapshots.active())

    def test_without_ipc(self):
        tick = Mock(return_value="OK")
        daemon = SimpleNamespace(
            ipc=None,
            catalog=SimpleNamespace(tick=tick),
        )

        schedule = object()

        self.assertEqual(
            Daemon.catalog_tick(
                daemon, schedule, offline=True
            ),
            "OK",
        )

        tick.assert_called_once_with(
            schedule, offline=True
        )

    def test_context_restored_after_exception(self):
        cache = snapshots.SnapshotCache()
        previous = snapshots.SnapshotCache()

        daemon = SimpleNamespace(
            ipc=SimpleNamespace(cache=cache),
            catalog=SimpleNamespace(
                tick=Mock(side_effect=RuntimeError)
            ),
        )

        with snapshots.using(previous):
            with self.assertRaises(RuntimeError):
                Daemon.catalog_tick(
                    daemon, object(), offline=False
                )

            self.assertIs(
                snapshots.active(), previous
            )

        self.assertIsNone(snapshots.active())


if __name__ == "__main__":
    unittest.main()
