"""Existing account-scoped MQC2 v2 maintenance, with no Kodi dependency.

Only a route attested by this boot's Kodi service and the existing verified
device identity authorize access. No legacy endpoint, implicit branch, or
credential output. The native mount remains the live OAuth writer.
"""
import json
import urllib.error
import urllib.request
from functools import partial

from . import github_write_coordinator as coordinator
from . import cloud_version_routes as routes, constants, persistent_scheduler
from . import rclone_runtime_update as runtime, quiesce
from . import rclone_two_mount_rollout as rollout
from . import rclone_two_mount_writer_fence as fence

ROUTE = "cloud-route-v1"
TASK = "rclone_v2_oauth"
SUCCESS = {"unchanged", "created_verified", "updated_verified", "OAUTH_HEALTHY",
           "RECOVERED_VERIFIED"}
API = "https://api.github.com/repos/masQelec/cloud.masqelec/"
LIMIT = 8 * 1024 * 1024


def attest_route(schedule, config):
    branch = config.CLOUD_BRANCH
    if routes.rclone_transport_base_matches(branch, config.CLOUD_RAW_BASE):
        schedule.checkpoint(ROUTE, {"branch": branch})


def bind_route(schedule, config=constants):
    saved = schedule.checkpoint(ROUTE)
    if saved.get("boot") != schedule.boot or saved.get("version") != schedule.version:
        return False
    value = saved.get("value")
    if not isinstance(value, dict) or set(value) != {"branch"}:
        return False
    branch = value["branch"]
    if (getattr(config, "CLOUD_VERSION_ROUTING_ENABLED", False) is not True
            or not routes.rclone_transport_branch_allowed(branch)):
        return False
    target = (branch, routes.raw_base_for_branch(branch))
    if (config.CLOUD_BRANCH, config.CLOUD_RAW_BASE) not in ((None, None), target):
        return False
    config.CLOUD_BRANCH, config.CLOUD_RAW_BASE = target
    return True


def schedule_tick(schedule, action):
    return schedule.run(TASK, 3600, ("account-v2", constants.CLOUD_BRANCH),
                        action, cooldown=0, retry_min=300, independent=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_factory(allowed):
    from .rclone_two_mount_config_routes import V2_REMOTE_PATH
    branch = constants.CLOUD_BRANCH
    endpoint = API + "contents/" + V2_REMOTE_PATH
    get_urls = {API + "branches/" + branch, endpoint + "?ref=" + branch}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(method, url, token, payload=None):
        # The existing GitHubV2Transport further restricts the MQC2 v2 path
        # and the configured ref. Recheck admission/role before each request.
        if allowed() is not True:
            raise PermissionError("OAuth maintenance deferred")
        if not ((method == "GET" and url in get_urls and payload is None)
                or (method == "PUT" and url == endpoint and isinstance(payload, dict)
                    and payload.get("branch") == branch)):
            raise ValueError("Invalid OAuth transport")
        raw = json.dumps(payload).encode() if payload is not None else None
        headers = {"Authorization": "Bearer " + token,
                   "Accept": "application/vnd.github+json",
                   "User-Agent": "masQelec-cloud-backend"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        message = urllib.request.Request(url, data=raw, headers=headers, method=method)
        try:
            with coordinator.mutation(method, "masQelec/cloud.masqelec", branch):
                if allowed() is not True:
                    raise PermissionError("OAuth maintenance deferred")
                with opener.open(message, timeout=15) as result:
                    data = result.read(LIMIT + 1)
                    return (result.status, data) if len(data) <= LIMIT else (None, None)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            return status, b""
    return request


def credentials():
    from . import chacha_pure, device_utils
    key = device_utils.get_key_from_authorized_keys()
    if not key:
        raise ValueError("Missing OAuth identity")
    token = chacha_pure.decrypt_v2(constants.GITHUB_TOKEN_B64, key).decode("utf-8").strip()
    if not token:
        raise ValueError("Missing OAuth transport credential")
    return key, token


class OAuthMaintenance:
    def __init__(self, media, role_reader, *, secret_reader=credentials):
        self.media = media
        self.role_reader = role_reader
        self.secret_reader = secret_reader

    def eligible(self):
        return self.media.eligible() and self.role_reader() in ("MASTER", "CLIENT")

    def _cycle(self):
        result = "DEFERRED_MAINTENANCE"

        def operate():
            nonlocal result
            from . import rclone_probe, rclone_two_mount_master_runtime as master
            from . import rclone_two_mount_client_worker as client, storage_observation

            if not self.eligible():
                return
            role = self.role_reader()
            if role == "MASTER":
                if (constants.RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED is not True
                        or constants.RCLONE_TWO_MOUNT_DEV_CLIENT_OAUTH_ON_MASTER is True):
                    return
            elif role == "CLIENT":
                if constants.RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED is not True:
                    return
            else:
                return

            def allowed():
                return self.media.normal() and self.media.absent() is True and self.role_reader() == role

            def current_role():
                return role if allowed() else "UNKNOWN"

            def token_probe(name, path):
                if not allowed():
                    return "unavailable"
                return rclone_probe.probe(name, path, lambda: str(runtime.BINARY))

            def absent_rpc(raw):
                # Match only Player.GetActivePlayers, with fresh positive
                # absence and TVH proof (same pattern as boot recovery).
                query = json.loads(raw)
                if (query.get("method") != "Player.GetActivePlayers" or query.get("id") != 1
                        or not allowed() or not self.media.idle()):
                    raise ValueError("Activity unverified")
                return '{"jsonrpc":"2.0","id":1,"result":[]}'

            if not allowed() or not self.media.idle():
                return
            key, token = self.secret_reader()
            request = request_factory(allowed)
            if role == "MASTER":
                result = master.run_once(release_authorized=True, key=key, token=token,
                                         request=request, role_reader=current_role,
                                         probe=partial(master._probe_candidate, token_probe=token_probe))
            else:
                def observe(status):
                    observed = storage_observation.oauth(status)
                    if observed is not None:
                        storage_observation.report(quiesce.ROOT, "oauth-network-v1", observed)
                probe = partial(client._probe_private, token_probe=token_probe)
                result = client.tick(absent_rpc, authorized=True, key=key,
                                     transport=master.GitHubV2Transport(token, request=request),
                                     probe=probe, auth_probe=lambda i, data: probe(i, data)[0],
                                     role=role, role_reader=current_role, observe=observe)

        try:
            if not self.eligible():
                return persistent_scheduler.Deferred("oauth_activity")
            dispatch = fence.run_serialized(operate, feature_allowed=True)
            if dispatch != "EXECUTED":
                return persistent_scheduler.Deferred("oauth_writer")
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError):
            return persistent_scheduler.Deferred("oauth_unverified")
        return True if result in SUCCESS else persistent_scheduler.Deferred("oauth_pending")

    def tick(self, schedule, *, offline=False):
        if offline or schedule.path is None or not self.eligible() or not bind_route(schedule):
            return
        return schedule_tick(schedule, self._cycle)
