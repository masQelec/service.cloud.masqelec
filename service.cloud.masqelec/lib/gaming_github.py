"""Gaming-only Contents API adapter. The HTTP requester is injected."""
import base64
import re
from urllib.parse import quote, urlencode

from .gaming_catalog import MANIFEST, decode, encode

API = "https://api.github.com/repos/masQelec/cloud.masqelec/contents/"
CONTENT_PATH = re.compile(
    r"gaming/(?:manifest\.json|catalogs/signatures/r[0-9]+\.json|"
    r"catalogs/[a-z0-9_-]+/[a-z0-9_-]+_[0-9]{8}_r[0-9]+\.zip|"
    r"media/sha256/[a-f0-9]{2}/[a-f0-9]{64})"
)
RAW = "application/vnd.github.raw+json"
META = "application/vnd.github+json"


class GamingGitHub:
    """The requester accepts method, URL, headers, body and max response bytes.

    Authentication, timeouts, redirects and network retries belong to that
    requester. A read-only instance cannot issue any mutating request.
    """
    def __init__(self, *, branch, request, publish_authorized=False):
        if not isinstance(branch, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9/_-]{0,80}", branch):
            raise ValueError("Invalid Gaming distribution branch")
        self.branch = branch
        self.request = request
        self.publish_authorized = publish_authorized is True

    def _call(self, method, path, accept, limit, data=None):
        if not isinstance(path, str) or not CONTENT_PATH.fullmatch(path):
            raise ValueError("Path outside Gaming GitHub namespace")
        url = API + quote(path, safe="/")
        if method == "GET":
            url += "?" + urlencode({"ref": self.branch})
        else:
            if not self.publish_authorized:
                raise PermissionError("Gaming publisher is disabled")
            if self.branch in ("21", "develop", "master", "main"):
                raise PermissionError("Multimedia and production refs are outside this adapter")
        headers = {"Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/json"
        status, response = self.request(method, url, headers, data, limit)
        if type(response) is not bytes or len(response) > limit:
            raise OSError("Invalid GitHub response size")
        return status, response

    def read(self, path, maximum):
        status, data = self._call("GET", path, RAW, maximum)
        if status == 404:
            return None
        if status != 200:
            raise OSError("Gaming GitHub read failed")
        return data

    def _put(self, path, data, sha=None):
        payload = {"branch": self.branch, "message": f"Update {path}",
                   "content": base64.b64encode(data).decode("ascii")}
        if sha is not None:
            payload["sha"] = sha
        status, _ = self._call("PUT", path, META, 131072, encode(payload))
        return status

    def put_immutable(self, path, data):
        if not self.publish_authorized:
            raise PermissionError("Gaming publisher is disabled")
        visible = self.read(path, len(data))
        if visible == data:
            return
        if visible is not None or path == MANIFEST:
            raise ValueError("Immutable Gaming object conflict")
        status = self._put(path, data)
        if status in (200, 201):
            return
        if status in (409, 422) and self.read(path, len(data)) == data:
            return
        raise OSError("Cannot publish immutable Gaming object")

    def compare_and_swap(self, path, expected, data):
        if not self.publish_authorized:
            raise PermissionError("Gaming publisher is disabled")
        if path != MANIFEST:
            raise ValueError("Only the Gaming manifest may be replaced")
        status, raw = self._call("GET", path, META, 131072)
        sha = None
        if status == 200:
            if expected is None:
                return False
            metadata = decode(raw)
            sha = metadata.get("sha")
            if (metadata.get("type") != "file" or metadata.get("encoding") != "base64"
                    or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha)):
                raise OSError("Invalid GitHub manifest metadata")
            content = base64.b64decode("".join(metadata["content"].split()), validate=True)
            if content != expected:
                return False
        elif status == 404:
            if expected is not None:
                return False
        else:
            raise OSError("Cannot verify Gaming manifest revision")
        status = self._put(path, data, sha)
        if status in (409, 422):
            return False
        if status not in (200, 201):
            raise OSError("Cannot commit Gaming manifest")
        return True
