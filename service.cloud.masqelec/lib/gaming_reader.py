"""Bounded Microsoft Graph reader for a dedicated personal-account grant."""
from dataclasses import dataclass
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

GRAPH = "https://graph.microsoft.com/v1.0"
IDENTIFIER = re.compile(r"[A-Za-z0-9!_-]{1,256}")
ALLOWED_SCOPES = frozenset(("files.read", "offline_access", "openid", "profile", "email"))
MAX_LIST_BYTES = 128 * 1024
MAX_ENTRIES = 100


@dataclass(frozen=True, repr=False)
class ReaderGrant:
    account: str
    scopes: frozenset[str]
    token: str


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ReaderAccessDenied(PermissionError):
    pass


def _download_url(value):
    if not isinstance(value, str) or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        raise ValueError("Invalid Gaming download location")
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.username is not None or parts.password is not None
            or parts.port is not None or not parts.hostname or parts.fragment
            or not parts.hostname.endswith(".files.1drv.com")):
        raise ValueError("Unexpected Gaming download host")
    return value


class GraphReader:
    """Use only GET against a pinned grant and one explicitly shared folder."""
    def __init__(self, *, account, drive, folder, authorize, opener=None):
        if not account or not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in (drive, folder)):
            raise ValueError("Invalid Gaming reader binding")
        self.account, self.drive, self.folder = account, drive, folder
        self.authorize = authorize
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        self._listed = {}

    def _graph(self, path):
        for refresh in (False, True):
            grant = self.authorize(force_refresh=refresh)
            scopes = {scope.lower() for scope in grant.scopes}
            if (grant.account != self.account or "files.read" not in scopes or not scopes <= ALLOWED_SCOPES
                    or not grant.token or any(ord(char) <= 32 or ord(char) >= 127 for char in grant.token)):
                raise PermissionError("Unverified Gaming reader grant")
            request = Request(GRAPH + path, headers={"Authorization": "Bearer " + grant.token}, method="GET")
            try:
                return self.opener.open(request, timeout=15)
            except HTTPError as error:
                code = error.code
                if code == 302 and path.endswith("/content"):
                    return error
                error.close()
                if code == 401 and not refresh:
                    continue
                if code in (403, 404):
                    raise ReaderAccessDenied("Gaming shared folder access unavailable") from None
                if code == 401:
                    raise PermissionError("Gaming reader permission unavailable") from None
                raise OSError("Gaming reader provider error") from None
            except OSError:
                raise OSError("Gaming reader connection unavailable") from None

    def list_authorized(self):
        self._listed = {}
        url = f"/drives/{self.drive}/items/{self.folder}/children?$select=id,name,file,size&$top={MAX_ENTRIES}"
        with self._graph(url) as response:
            raw = response.read(MAX_LIST_BYTES + 1)
        if len(raw) > MAX_LIST_BYTES:
            raise ValueError("Oversized Gaming reader listing")
        data = json.loads(raw)
        if data.get("@odata.nextLink") or len(data["value"]) > MAX_ENTRIES:
            raise ValueError("Gaming reader fixture exceeds one authorised page")
        self._listed = {item["id"]: item["size"] for item in data["value"]
                        if item.get("file") is not None and IDENTIFIER.fullmatch(item["id"])
                        and type(item["size"]) is int and item["size"] > 0}
        return dict(self._listed)

    def read_fixture(self, item, *, max_bytes):
        """Read a bounded encrypted fixture without sending the bearer to the CDN."""
        if (not isinstance(item, str) or not IDENTIFIER.fullmatch(item) or type(max_bytes) is not int
                or not 1 <= max_bytes <= 1024 * 1024 or not 0 < self._listed.get(item, 0) <= max_bytes):
            raise ValueError("Gaming fixture outside the authorised read set")
        with self._graph(f"/drives/{self.drive}/items/{item}/content") as response:
            if response.code != 302:
                raise ValueError("Unexpected Gaming content response")
            location = _download_url(response.headers.get("Location"))
        try:
            with self.opener.open(Request(location, method="GET"), timeout=15) as response:
                raw = response.read(max_bytes + 1)
        except OSError:
            raise OSError("Gaming fixture download unavailable") from None
        if len(raw) != self._listed[item]:
            raise ValueError("Gaming encrypted fixture size changed")
        return raw
