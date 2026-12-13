"""Restore playlist names for channels in the managed IPTV bouquet."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from lib import pvr_config, pvr_playlist_convergence as convergence, pvr_playlist_metadata
from lib import tvheadend_transaction

UUID = re.compile(r"[0-9a-f]{32}")
TRANSITION_POLICY = Path(__file__).with_name("pvr_hls_transition_policy.json")


def index_grid(api_get, endpoint):
    rows = convergence._grid(api_get, endpoint)
    indexed = {}
    for row in rows:
        uuid = row.get("uuid")
        if not isinstance(uuid, str) or not UUID.fullmatch(uuid) or uuid in indexed:
            raise ValueError("INVALID_METADATA_GRID")
        indexed[uuid] = row
    return indexed


def inventory(api_get, playlist, network, raw):
    metadata = pvr_playlist_metadata.parse_metadata(raw)
    urls = convergence._urls(raw)
    if any(count != 1 for count in urls.values()) or len(urls) != len(metadata):
        raise ValueError("AMBIGUOUS_METADATA_PLAYLIST")
    expected = {entry.cuid: (entry, url) for entry, url in zip(metadata, urls)}

    networks = index_grid(api_get, "mpegts/network/grid")
    local = [uuid for uuid, row in networks.items() if row.get("url") == "file://" + str(playlist)]
    if local != [network] or networks[network].get("num_mux") != len(expected):
        raise ValueError("UNVERIFIED_METADATA_NETWORK")
    bouquets = index_grid(api_get, "bouquet/grid")
    owned = [uuid for uuid, row in bouquets.items()
             if row.get("source") == "iptv-network://" + network]
    if len(owned) != 1:
        raise ValueError("UNVERIFIED_METADATA_BOUQUET")
    bouquet = owned[0]

    muxes = index_grid(api_get, "mpegts/mux/grid")
    services = index_grid(api_get, "mpegts/service/grid")
    def all_channel_api(endpoint, query=None, timeout_s=12):
        query = dict(query or {})
        query["all"] = 1

        return api_get(
            endpoint, query=query, timeout_s=timeout_s
        )

    channels = index_grid(all_channel_api, "channel/grid")
    if any(not isinstance(row.get("multiplex_uuid"), str) for row in services.values()):
        raise ValueError("INCOMPLETE_METADATA_LINKS")
    by_mux = Counter(row["multiplex_uuid"] for row in services.values())
    links = Counter()
    for row in channels.values():
        members = row.get("services")
        if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
            raise ValueError("INCOMPLETE_METADATA_LINKS")
        links.update(members)

    managed = {uuid: row for uuid, row in muxes.items() if row.get("network_uuid") == network}
    seen = set()
    for mux in managed.values():
        cuid = mux.get("iptv_cuid")
        if not isinstance(cuid, str) or cuid in seen or cuid not in expected:
            raise ValueError("AMBIGUOUS_METADATA_CUID")
        seen.add(cuid)
        entry, url = expected[cuid]
        if (mux.get("iptv_url") != url or mux.get("iptv_sname") != entry.name
                or str(mux.get("channel_number")) != str(entry.number)):
            raise ValueError("UNVERIFIED_METADATA_MUX")
    if seen != expected.keys():
        raise ValueError("INCOMPLETE_METADATA_MUXES")

    counts = dict(examined=0, normalized=0, unchanged=0, excluded=0, ambiguous=0)
    candidates, identities = {}, {}
    for uuid, channel in channels.items():
        if channel.get("bouquet") != bouquet:
            continue
        counts["examined"] += 1

        # Disabled channels contribute to reverse-link
        # validation but must not be modified.
        if channel.get("enabled") is False:
            counts["excluded"] += 1
            continue

        members = channel["services"]
        if len(members) != 1 or links[members[0]] != 1:
            counts["ambiguous"] += 1
            continue
        service = services.get(members[0], {})
        mux_id = service.get("multiplex_uuid")
        if not isinstance(mux_id, str) or mux_id not in managed or by_mux[mux_id] != 1:
            counts["excluded"] += 1
            continue
        mux = managed[mux_id]
        entry, _ = expected[mux["iptv_cuid"]]
        name = channel.get("name")
        auto = channel.get("autoname")
        if (not isinstance(name, str) or type(auto) is not bool
                or str(channel.get("number")) != str(entry.number)):
            counts["excluded"] += 1
        elif name == entry.name:
            counts["unchanged"] += 1
        elif auto:
            counts["excluded"] += 1
        else:
            candidates[uuid] = (channel, mux_id, entry.name)
        identities[uuid] = (members[0], mux_id, entry.cuid)
    return counts, candidates, channels, identities


def persisted(config, channels):
    """Wait for Tvheadend's deferred idnode save before closing the receipt."""
    directory = Path(config) / "channel/config"
    try:
        for uuid in channels:
            if not isinstance(uuid, str) or not UUID.fullmatch(uuid):
                return False
            with os.fdopen(os.open(directory / uuid,
                                   os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    return False
                data = stream.read(65537)
                if len(data) > 65536:
                    return False
                saved = json.loads(data)
                # The native property is PO_NOSAVE. An empty fixed name
                # reconstructs automatic naming when the channel loads.
                if (not isinstance(saved, dict) or saved.get("name") not in (None, "")
                        or saved.get("autoname", True) is not True):
                    return False
                os.fsync(stream.fileno())
        tvheadend_transaction.sync_directory(directory)
    except (OSError, ValueError):
        return False
    return True



# Bounded batches. Native writes remain individually protected.
METADATA_BATCH_SIZE = 50

_CHANNEL_FIELDS = (
    "uuid", "name", "autoname", "bouquet",
    "services", "number", "enabled", "tags",
    "epgauto", "dvr_pre_time", "dvr_pst_time", "icon",
)


def selective_grid(api_get, uuids):

    if (
        not isinstance(uuids, list)
        or not 1 <= len(uuids) <= METADATA_BATCH_SIZE
        or len(set(uuids)) != len(uuids)
        or not all(
            isinstance(uuid, str) and UUID.fullmatch(uuid)
            for uuid in uuids
        )
    ):
        raise ValueError("INVALID_SELECTIVE_UUIDS")

    ok, code, data, _ = api_get(
        "idnode/load",
        query={
            "uuid": (
                uuids[0] if len(uuids) == 1
                else json.dumps(
                    uuids, separators=(",", ":")
                )
            ),
            "grid": 1,
        },
        timeout_s=15,
    )

    if (
        ok is not True
        or code != 200
        or not isinstance(data, dict)
        or not isinstance(data.get("entries"), list)
    ):
        raise ValueError("SELECTIVE_API_UNAVAILABLE")

    rows = data["entries"]

    if (
        len(rows) != len(uuids)
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError("SELECTIVE_RESPONSE_INCOMPLETE")

    result = {
        row.get("uuid"): row
        for row in rows
    }

    if set(result) != set(uuids):
        raise ValueError("SELECTIVE_IDENTITY_MISMATCH")

    return result


# Native TVH omits unset PT_STR properties.
# Only explicitly reviewed optional fields are accepted.
_OPTIONAL_CHANNEL_FIELDS = frozenset({"icon"})


def field_valid(channel, key):

    if key not in channel:
        return key in _OPTIONAL_CHANNEL_FIELDS

    if key == "icon":
        return isinstance(channel[key], str)

    return True


def same_fields(before, after, fields):

    for key in fields:

        if (
            not field_valid(before, key)
            or not field_valid(after, key)
        ):
            return False

        # Preserve presence independently from value.
        if (key in before) != (key in after):
            return False

        if key in before and before[key] != after[key]:
            return False

    return True



def projected_grid(api_get, endpoint, fields):

    def projected_api(path, query=None, timeout_s=12):

        query = dict(query or {})
        query["list"] = ",".join(fields)

        if path == "channel/grid":
            query["all"] = 1

        return api_get(
            path,
            query=query,
            timeout_s=timeout_s,
        )

    return index_grid(projected_api, endpoint)


def verify_global_links(api_get, uuid, identity):

    service_id, mux_id, _ = identity

    channels = projected_grid(
        api_get,
        "channel/grid",
        ("services",),
    )

    services = projected_grid(
        api_get,
        "mpegts/service/grid",
        ("multiplex_uuid",),
    )

    channel = channels.get(uuid)

    if (
        channel is None
        or channel.get("services") != [service_id]
        or services.get(service_id, {}).get(
            "multiplex_uuid"
        ) != mux_id
    ):
        raise ValueError("GLOBAL_IDENTITY_CHANGED")

    channel_links = 0

    for row in channels.values():

        members = row.get("services")

        if (
            not isinstance(members, list)
            or not all(
                isinstance(member, str)
                and UUID.fullmatch(member)
                for member in members
            )
        ):
            raise ValueError("GLOBAL_CHANNEL_LINKS_INVALID")

        channel_links += members.count(service_id)

    service_links = 0

    for row in services.values():

        parent = row.get("multiplex_uuid")

        if (
            not isinstance(parent, str)
            or not UUID.fullmatch(parent)
        ):
            raise ValueError("GLOBAL_SERVICE_LINKS_INVALID")

        service_links += int(parent == mux_id)

    if channel_links != 1 or service_links != 1:
        raise ValueError("GLOBAL_LINKS_NOT_UNIQUE")


def selective_identity(api_get, uuid, identity,
                       network, expected):

    service_id, mux_id, cuid = identity

    channel = selective_grid(api_get, [uuid])[uuid]
    service = selective_grid(api_get, [service_id])[service_id]
    mux = selective_grid(api_get, [mux_id])[mux_id]

    entry, url = expected[cuid]

    if (
        channel.get("services") != [service_id]
        or service.get("multiplex_uuid") != mux_id
        or mux.get("network_uuid") != network
        or mux.get("iptv_cuid") != cuid
        or mux.get("iptv_url") != url
        or mux.get("iptv_sname") != entry.name
        or str(mux.get("channel_number")) != str(entry.number)
    ):
        raise ValueError("SELECTIVE_LINKS_CHANGED")

    return channel


def normalized_verified(before, after, name):

    preserved = tuple(
        key for key in _CHANNEL_FIELDS
        if key not in ("name", "autoname")
    )

    if before.get("epgauto") is not True:
        preserved += ("epggrab",)

    return (
        after.get("name") == name
        and after.get("autoname") is True
        and same_fields(before, after, preserved)
    )



# Bound the durable journal independently from the playlist size.
MAX_METADATA_JOURNAL = 2048
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")


def valid_baseline(baseline):

    return (
        isinstance(baseline, dict)
        and len(baseline) <= MAX_METADATA_JOURNAL
        and all(
            isinstance(uuid, str)
            and UUID.fullmatch(uuid)
            and isinstance(proof, dict)
            and set(proof) == {"before", "after"}
            and all(
                isinstance(value, str)
                and DIGEST_PATTERN.fullmatch(value)
                for value in proof.values()
            )
            for uuid, proof in baseline.items()
        )
    )


def fingerprint(channel, identity):

    fields = _CHANNEL_FIELDS

    if channel.get("epgauto") is not True:
        fields += ("epggrab",)

    if not all(
        field_valid(channel, key)
        for key in fields
    ):
        raise ValueError("INCOMPLETE_PROTECTED_FIELDS")

    payload = {
        "identity": identity,
        "channel": {
            key: channel[key]
            for key in fields
            if key in channel
        },
    }

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")

    return hashlib.sha256(encoded).hexdigest()


def metadata_proof(before, identity, name):

    after = dict(
        before,
        name=name,
        autoname=True,
    )

    return {
        "before": fingerprint(before, identity),
        "after": fingerprint(after, identity),
    }


def verify_baseline(baseline, candidates, channels,
                    identities, *, require_after=False):

    if not valid_baseline(baseline):
        return False

    for uuid, proof in baseline.items():

        if uuid not in channels or uuid not in identities:
            return False

        observed = fingerprint(
            channels[uuid], identities[uuid]
        )

        if observed == proof["after"]:

            if uuid in candidates:
                return False

        elif (
            not require_after
            and observed == proof["before"]
            and uuid in candidates
        ):
            continue

        else:
            return False

    return True


def verify_journal(api_get, playlist, network,
                   target, baseline):

    try:

        raw = convergence._read_playlist(playlist)

        if hashlib.sha256(raw).hexdigest() != target:
            return False

        _, candidates, channels, identities = inventory(
            api_get, playlist, network, raw
        )

        return (
            not candidates
            and verify_baseline(
                baseline,
                candidates,
                channels,
                identities,
                require_after=True,
            )
            and convergence._read_playlist(playlist) == raw
        )

    except (
        OSError, ValueError, RuntimeError,
        TypeError, KeyError
    ):
        return False


def repair(api_get, post, idle, recheck, playlist, network, target, template, *, remember, baseline):
    """Under the lifecycle lock, resume from live state after any interruption."""
    counts = dict(examined=0, normalized=0, unchanged=0, excluded=0, ambiguous=0)
    status = "DEFERRED_CHANNEL_METADATA_REVIEW"

    def snapshot():
        raw = convergence._read_playlist(playlist)
        if hashlib.sha256(raw).hexdigest() != target:
            raise ValueError("METADATA_PLAYLIST_CHANGED")
        result = inventory(api_get, playlist, network, raw)
        if convergence._read_playlist(playlist) != raw:
            raise ValueError("METADATA_PLAYLIST_CHANGED")
        return result

    try:
        policy = json.loads(TRANSITION_POLICY.read_text(encoding="utf-8"))
        if template != policy["hls_template_sha256"]:
            return "SKIPPED", counts
        counts, candidates, channels, identities = snapshot()

        if not verify_baseline(
            baseline, candidates, channels, identities
        ):
            return "DEFERRED_CHANNEL_METADATA_REVIEW", counts

        if (
            len(set(baseline).union(candidates))
            > MAX_METADATA_JOURNAL
        ):
            return "DEFERRED_CHANNEL_METADATA_REVIEW", counts

        raw = convergence._read_playlist(playlist)

        if hashlib.sha256(raw).hexdigest() != target:
            return status, counts

        entries = pvr_playlist_metadata.parse_metadata(raw)
        urls = convergence._urls(raw)

        if (
            len(entries) != len(urls)
            or any(value != 1 for value in urls.values())
        ):
            return status, counts

        expected = {
            entry.cuid: (entry, url)
            for entry, url in zip(entries, urls)
        }

        ordered = list(candidates)

        current = candidates
        current_identities = identities
        verified_completed = {}

        for offset in range(
            0, len(ordered), METADATA_BATCH_SIZE
        ):

            batch = ordered[
                offset:offset + METADATA_BATCH_SIZE
            ]

            completed = {}

            for uuid in batch:

                status = "DEFERRED_CHANNEL_METADATA_REVIEW"

                before, mux, name = candidates[uuid]
                identity = identities[uuid]

                if (
                    current.get(uuid) != (before, mux, name)
                    or current_identities.get(uuid) != identity
                ):
                    return status, counts

                observed = selective_identity(
                    api_get, uuid, identity,
                    network, expected
                )

                fields = _CHANNEL_FIELDS

                if before.get("epgauto") is not True:
                    fields += ("epggrab",)

                if not same_fields(before, observed, fields):
                    return status, counts

                verify_global_links(
                    api_get, uuid, identity
                )

                recheck()

                status = "DEFERRED_CHANNEL_METADATA_ACTIVITY"

                if not idle():
                    return status, counts

                status = "DEFERRED_CHANNEL_METADATA_REVIEW"

                if hashlib.sha256(
                    convergence._read_playlist(playlist)
                ).hexdigest() != target:
                    return status, counts

                proof = metadata_proof(
                    before, identity, name
                )

                if uuid in baseline and baseline[uuid] != proof:
                    return status, counts

                status = "DEFERRED_CHANNEL_METADATA_RECOVERY"

                remember(uuid, proof)

                # No native write without a recorded baseline.
                if baseline.get(uuid) != proof:
                    return status, counts

                pvr_config.save(
                    post, "idnode/save",
                    {"uuid": uuid, "autoname": True}
                )

                after = selective_identity(
                    api_get, uuid, identity,
                    network, expected
                )

                verify_global_links(
                    api_get, uuid, identity
                )

                if not normalized_verified(
                    before, after, name
                ):
                    return status, counts

                completed[uuid] = (
                    before, identity, name
                )

            # Global verification at every batch boundary.
            _, current, channels, current_identities = snapshot()

            verified_completed.update(completed)

            for uuid, (before, identity, name) in (
                verified_completed.items()
            ):

                if (
                    current_identities.get(uuid) != identity
                    or uuid in current
                    or not normalized_verified(
                        before, channels.get(uuid, {}), name
                    )
                ):
                    return status, counts

            if not verify_baseline(
                baseline,
                current,
                channels,
                current_identities,
            ):
                return "DEFERRED_CHANNEL_METADATA_REVIEW", counts

            counts["normalized"] += len(completed)

        if current or not verify_baseline(
            baseline,
            current,
            channels,
            current_identities,
            require_after=True,
        ):
            return "DEFERRED_CHANNEL_METADATA_REVIEW", counts

        return "CHECK_KODI", counts
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return status, counts
