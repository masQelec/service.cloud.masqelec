"""Gaming-only Contents API adapter. The HTTP requester is injected."""
import base64
import re
from urllib.parse import quote, urlencode

from .cloud_version_routes import GAMING_ACTIVE_BRANCH
from . import github_write_coordinator as coordinator
from .gaming_catalog import MANIFEST, decode, encode

API = "https://api.github.com/repos/masQelec/cloud.masqelec/contents/"
CONTENT_PATH = re.compile(
    r"gaming/(?:native/v1/smg-[1-9][0-9]{0,15}-[a-f0-9]{64}\.json|download/v1/gc-[a-f0-9]{32}\.json|manifest\.json|catalogs/signatures/r[0-9]+\.json|"
    r"navigation/v1/(?:manifest\.json|(?:(?:index|resolver)-[a-f0-9]{64}|binding-(?:[1-9][0-9]{0,15}-)?[a-f0-9]{64})\.json)|"
    r"catalogs/[a-z0-9_-]+/[a-z0-9_-]+_[0-9]{8}_r[0-9]+\.zip|"
    r"ports/[A-Za-z0-9_-]{1,48}/[0-9][A-Za-z0-9._-]{0,62}/(?:ng|ne)\.json|"
    r"media/sha256/[a-f0-9]{2}/[a-f0-9]{64})"
)
NAVIGATION_MANIFEST = "gaming/navigation/v1/manifest.json"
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
            raise OSError(f"Gaming GitHub response exceeds {limit} bytes: {method} {path}")
        return status, response

    def read(self, path, maximum):
        status, data = self._call("GET", path, RAW, maximum)
        if status == 404:
            return None
        if status != 200:
            raise OSError(f"Gaming GitHub GET HTTP {status}: {path}")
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
        if visible is not None or path in (MANIFEST, NAVIGATION_MANIFEST):
            raise ValueError("Immutable Gaming object conflict")
        status = self._put(path, data)
        if status in (200, 201):
            return
        if status in (409, 422) and self.read(path, len(data)) == data:
            return
        raise OSError(f"Gaming GitHub PUT HTTP {status}: {path}")

    def put_media_grouped(self, descriptors, loader, guard=lambda: None):
        from .gaming_github_batch import GroupedMedia
        if getattr(self, "blob_recovery", None) is None:
            from .gaming_github_recovery import BlobRecovery
            self.blob_recovery = BlobRecovery(probe_existing=False)
        return GroupedMedia(
            self, guard, log=lambda message: print(message, flush=True)
        ).publish(descriptors, loader)

    def put_navigation_grouped(self, objects, guard=lambda: None):
        from .gaming_github_batch import GroupedNavigation
        if getattr(self, "blob_recovery", None) is None:
            from .gaming_github_recovery import BlobRecovery
            self.blob_recovery = BlobRecovery(probe_existing=False)
        return GroupedNavigation(
            self, guard, log=lambda message: print(message, flush=True)
        ).publish(objects)

    def compare_and_swap(self, path, expected, data):
        if not self.publish_authorized:
            raise PermissionError("Gaming publisher is disabled")
        if path not in (MANIFEST, NAVIGATION_MANIFEST):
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
            raise OSError(f"Gaming manifest PUT HTTP {status}")
        return True


def https_contents_request(*, read_token=None, publish_token=None, timeout=15):
    """Build the Contents request used by the Gaming lab channel.

    The caller supplies scoped credentials privately. The factory has no
    knowledge of Kodi, production tokens or a OneDrive profile.
    """
    from .gaming_github_backoff import PublicationBackoff
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    backoff = PublicationBackoff() if publish_token else None

    def request(method, url, headers, body, limit):
        from .gaming_github_batch import API as GIT_API

        contents = url.startswith(API) and method in ("GET", "PUT")
        git_data = False

        if url.startswith(GIT_API):
            endpoint = url[len(GIT_API):]

            git_data = (
                method == "GET" and (
                    endpoint == "ref/heads/" + GAMING_ACTIVE_BRANCH
                    or re.fullmatch(r"(?:commits|trees|blobs)/[a-f0-9]{40}", endpoint)
                    or re.fullmatch(r"trees/[a-f0-9]{40}\?recursive=1", endpoint)
                )
                or method == "POST" and endpoint in ("blobs", "trees", "commits")
                or method == "PATCH" and endpoint == "refs/heads/" + GAMING_ACTIVE_BRANCH
            )

        if not contents and not git_data:
            raise ValueError("Unexpected Gaming GitHub operation")

        if method != "GET" and not publish_token:
            raise PermissionError("Missing scoped Gaming publisher credential")

        if backoff is not None:
            backoff.check()

        token = publish_token if publish_token and (git_data or method != "GET") else read_token or publish_token
        request_headers = {**headers, "User-Agent": "masQelec-Gaming-LAB"}
        if token:
            request_headers["Authorization"] = "Bearer " + token
        message = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        try:
            operation_timeout = max(timeout, 90) if method != "GET" else timeout
            branch = LAB_BRANCH
            if contents and method == "PUT":
                branch = decode(body)["branch"]
            with coordinator.mutation(method, "masQelec/cloud.masqelec", branch):
                with opener.open(message, timeout=operation_timeout) as response:
                    return response.status, response.read(limit + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            retry = error.headers.get("Retry-After", "")
            remaining = error.headers.get("X-RateLimit-Remaining", "")
            reset = error.headers.get("X-RateLimit-Reset", "")
            try:
                error_body = error.read(8193)
            finally:
                error.close()

            operation = (
                endpoint.split("/", 1)[0]
                if git_data else "contents"
            )

            print(
                f"[GITHUB] operation={operation}; "
                f"method={method}; status={status}",
                flush=True,
            )

            if backoff is not None:
                backoff.observe(
                    status, retry, remaining, reset
                )

            retry = retry if retry.isdecimal() else "unknown"
            remaining = remaining if remaining.isdecimal() else "unknown"
            print(
                f"[GITHUB] {method} HTTP {status}; "
                f"retry_after={retry}; remaining={remaining}",
                flush=True,
            )
            if (
                status == 422
                and git_data
                and method == "POST"
                and endpoint == "trees"
                and len(error_body) <= 8192
            ):
                try:
                    document = decode(error_body)
                    message = document.get("message", "")

                    match = re.fullmatch(
                        r"tree\.sha ([a-f0-9]{40}) is not a valid blob",
                        message,
                    )

                    if match:
                        return status, encode({
                            "invalid_blob": match.group(1),
                        })

                except (ValueError, TypeError, AttributeError):
                    pass

            if status == 422 and git_data and method == "PATCH":
                # Never emit arbitrary server text, headers or credentials.
                reason = "unclassified"
                try:
                    message = decode(error_body).get("message") if len(error_body) <= 8192 else None
                    reason = {"Update is not a fast forward": "non_fast_forward",
                              "Reference does not exist": "missing_reference",
                              "Object does not exist": "missing_object",
                              "Validation Failed": "validation_failed"}.get(message, "unclassified")
                except (ValueError, TypeError, AttributeError):
                    pass
                print("[GITHUB] reference rejection=" + reason, flush=True)
                return status, encode({"reference_rejection": reason})
            return status, b""
        except (OSError, ValueError) as error:
            raise OSError(
                f"Gaming GitHub {method} transport failure: "
                + type(error).__name__
            ) from None

    return request


LAB_BRANCH = GAMING_ACTIVE_BRANCH


def lab_transport(*, read_token=None, publish_token=None):
    """Use the existing incremental catalog flow against an isolated channel."""
    client = GamingGitHub(
        branch=LAB_BRANCH,
        publish_authorized=bool(publish_token),
        request=https_contents_request(
            read_token=read_token,
            publish_token=publish_token,
        ),
    )

    if publish_token:
        from .gaming_github_recovery import BlobRecovery
        client.blob_recovery = BlobRecovery(probe_existing=False)

    return client


class PublicGamingReader:
    """Bounded public raw reads, avoiding the Contents API request quota.

    The branch and host are fixed. Every activation still requires the
    existing signed resolver, revision floor and content digests.
    """
    branch = GAMING_ACTIVE_BRANCH
    publish_authorized = False

    def __init__(self, *, timeout=15, guard=lambda: None):
        import urllib.request

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.timeout = timeout
        self.guard = guard

    def read(self, path, maximum):
        import urllib.error
        import urllib.request

        if not isinstance(path, str) or not CONTENT_PATH.fullmatch(path):
            raise ValueError("Path outside Gaming GitHub namespace")
        if type(maximum) is not int or maximum <= 0:
            raise ValueError("Invalid Gaming response limit")
        url = ("https://raw.githubusercontent.com/masQelec/cloud.masqelec/refs/heads/"
               + self.branch + "/" + quote(path, safe="/"))
        req = urllib.request.Request(url, headers={"User-Agent": "masQelec-Gaming-LAB"})
        self.guard()
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                if response.status != 200:
                    raise OSError("Unexpected Gaming raw response")
                raw = response.read(maximum + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            if status == 404:
                return None
            raise OSError("Gaming raw HTTP " + str(status)) from None
        if len(raw) > maximum:
            raise OSError("Gaming raw response exceeds limit")
        return raw


def consumer_transport(*, read_token=None, guard=lambda: None):
    if read_token:
        request = https_contents_request(read_token=read_token)
        def guarded(*args):
            guard()
            return request(*args)
        return GamingGitHub(branch=LAB_BRANCH, request=guarded,
                            publish_authorized=False)
    return PublicGamingReader(guard=guard)
