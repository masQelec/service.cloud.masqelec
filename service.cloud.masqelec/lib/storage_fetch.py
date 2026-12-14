"""Isolated and deadline-bounded legacy configuration download."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urljoin
import sys


NAMES = ("rclone/rclone.conf.crypt", "system.d/rclone_tvshows_1.service",
         "system.d/rclone_tvshows_2.service", "system.d/rclone_videos_1.service",
         "system.d/rclone_videos_2.service", "system.d/zerotier.service")


def retry_after(value, now=None):
    if not value:
        return 0
    try:
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            seconds = int(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - (now or datetime.now(timezone.utc))).total_seconds()
        return max(0, seconds)
    except (ValueError, OverflowError, TypeError):
        return 0


class SameOrigin(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new_url):
        source, target = map(urllib.parse.urlsplit, (req.full_url, new_url))
        if (target.scheme, target.netloc) != ("https", source.netloc):
            raise urllib.error.URLError("disallowed redirect")
        return super().redirect_request(req, fp, code, msg, headers, new_url)


def fetch(base, opener=None):
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return {"code": "INVALID_ENDPOINT"}
    if opener is None:
        opener = urllib.request.build_opener(SameOrigin()).open
    files = {}
    for name in NAMES:
        size = 2 * 1024 * 1024 if name == NAMES[0] else 64 * 1024
        try:
            req = urllib.request.Request(urljoin(base.rstrip("/") + "/", name),
                                         headers={"User-Agent": "masQelec/1.0"})
            with opener(req, timeout=5) as reply:
                effective = urllib.parse.urlsplit(reply.geturl())
                if (effective.scheme, effective.netloc) != ("https", parsed.netloc):
                    return {"code": "INVALID_ENDPOINT"}
                data = reply.read(size + 1)
            if not 0 < len(data) <= size:
                return {"code": "INVALID_REMOTE_DATA"}
        except urllib.error.HTTPError as error:
            if error.code == 404 and name == NAMES[-1]:
                continue  # optional, absent from some historical profiles
            if error.code == 429:
                return {"code": "HTTP_429", "retry_after": retry_after((error.headers or {}).get("Retry-After"))}
            if error.code == 503:
                return {"code": "HTTP_503", "retry_after": retry_after((error.headers or {}).get("Retry-After"))}
            return {"code": "HTTPS_REJECTED"}
        except urllib.error.URLError as error:
            return {"code": "DNS_UNAVAILABLE" if isinstance(error.reason, socket.gaierror) else "HTTPS_UNAVAILABLE"}
        except OSError:
            return {"code": "HTTPS_UNAVAILABLE"}
        files[name] = base64.b64encode(data).decode("ascii")
    return {"code": "FETCHED", "files": files}


if __name__ == "__main__":
    try:
        print(json.dumps(fetch(json.loads(sys.stdin.buffer.read(8193))["base"])))
    except (ValueError, TypeError, KeyError, OSError):
        print(json.dumps({"code": "INVALID_ENDPOINT"}))
