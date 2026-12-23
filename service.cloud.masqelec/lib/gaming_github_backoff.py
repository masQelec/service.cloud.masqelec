"""Persistent non-blocking Gaming GitHub backoff."""

import math
import time

from email.utils import parsedate_to_datetime
from pathlib import Path

from .gaming_github_recovery import BlobRecovery


ROOT = Path(
    "/storage/.kodi/userdata/addon_data/"
    "service.cloud.masqelec/"
    "gaming-github-backoff-v1"
)


def retry_seconds(value, now):
    if not isinstance(value, str) or not value:
        return 0

    try:
        if value.isdecimal():
            return max(0, int(value))

        date = parsedate_to_datetime(value)

        if date.tzinfo is None:
            return 0

        return max(
            0, math.ceil(date.timestamp() - now)
        )

    except (ValueError, TypeError, OverflowError):
        return 0


class PublicationBackoff:

    def __init__(self, directory=ROOT, clock=time.time):
        self.storage = BlobRecovery(directory)
        self.path = Path(directory) / "deadline.json"
        self.clock = clock

    def deadline(self):
        self.storage.prepare()

        try:
            row = self.storage.read(self.path)
        except FileNotFoundError:
            return 0

        if (
            type(row) is not dict
            or set(row) != {"schema", "until"}
            or row["schema"] != 1
            or type(row["until"]) is not int
            or row["until"] < 0
        ):
            raise ValueError("Invalid GitHub backoff record")

        return row["until"]

    def check(self):
        until = self.deadline()
        remaining = math.ceil(until - self.clock())

        if remaining > 0:
            raise OSError(
                "Gaming GitHub publication deferred: "
                + str(remaining) + " seconds"
            )

    def observe(self, status, retry="", remaining="", reset=""):
        if status not in (403, 429, 500, 502, 503, 504):
            return 0

        now = self.clock()
        delay = retry_seconds(retry, now)

        if status in (403, 429):
            delay = max(delay, 60)

            if remaining == "0" and reset.isdecimal():
                delay = max(
                    delay,
                    math.ceil(int(reset) - now),
                )

        else:
            delay = max(delay, 30)

        until = max(
            self.deadline(),
            math.ceil(now + delay),
        )

        self.storage.record(
            self.path,
            {"schema": 1, "until": until},
        )

        return until
