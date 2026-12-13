"""Ordinary local playlist refresh. No full scans, resets or direct TVH edits."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import re
import time
from pathlib import Path

from lib import log_utils, pvr_config, pvr_iptv_limit, pvr_playlist, pvr_playlist_metadata
from lib import pvr_playlist_convergence as convergence
from lib import pvr_native_playlist as native
from lib import tvheadend_transaction, tvheadend_version

PERIOD = 60
RECEIPT = native.ROOT / "playlist-refetch-pending.json"
WAIT = "DEFERRED_PLAYLIST_CONVERGENCE"
UUID = re.compile(r"[0-9a-f]{32}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def supported(branch, verified):
    return branch == "21" and tvheadend_version.parse_version(verified[1]["version"]) >= (21, 3, 23, 0)


def pending():
    return os.path.lexists(RECEIPT)


def require(value, reason):
    if not value:
        raise pvr_iptv_limit.LimitError(reason)


def digest(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def raw_playlist(path=pvr_playlist.PLAYLIST):
    try:
        return convergence._read_playlist(path)
    except FileNotFoundError:
        return None


def network(api_get):
    rows = convergence._grid(api_get, "mpegts/network/grid")
    found = [r for r in rows if r.get("url") == convergence.PLAYLIST_URL]
    if not found:
        return None
    require(len(found) == 1 and UUID.fullmatch(found[0].get("uuid") or ""),
            "DEFERRED_PLAYLIST_NETWORK_UNKNOWN")
    uuid = found[0]["uuid"]
    node = pvr_config.single_node(api_get, "idnode/load", {"uuid": uuid})
    props = pvr_config.properties(node)
    require(node.get("uuid") == uuid and node.get("class") == pvr_iptv_limit.CLASS
            and pvr_config.property_value(props, "url", str) == convergence.PLAYLIST_URL,
            "DEFERRED_PLAYLIST_NETWORK_UNKNOWN")
    return uuid, pvr_config.property_value(props, "refetch_period", int), pvr_config.property_value(props, "enabled", bool)


def ensure_hour(api_get, post, idle, recheck):
    """Native setting readback; saving it may cause one native refetch."""
    current = network(api_get)
    if current is None:
        return
    uuid, period, enabled = current
    require(enabled, "DEFERRED_PLAYLIST_NETWORK_DISABLED")
    if period != PERIOD:
        require(idle(), "DEFERRED_PLAYLIST_ACTIVITY")
        recheck()
        require(network(api_get) == current and idle(), "DEFERRED_PLAYLIST_ACTIVITY")
        pvr_config.save(post, "idnode/save", {"uuid": uuid, "refetch_period": PERIOD})
    require(network(api_get) == (uuid, PERIOD, True), "DEFERRED_PLAYLIST_REFETCH_PERIOD")
    # Native save is debounced. Do not edit the live file directly.
    disk = pvr_iptv_limit.managed(pvr_iptv_limit.boot.ACTIVE_CONFIG)
    require(uuid in disk and disk[uuid][2].get("refetch_period", PERIOD) == PERIOD,
            "DEFERRED_PLAYLIST_REFETCH_PERIOD")
    log_utils.state("iptv-refetch-period", "Relectura automática IPTV: cada 60 minutos.", module="PVR")


def write(state):
    RECEIPT.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    native.write_receipt(RECEIPT, state)


def clear():
    RECEIPT.unlink()
    tvheadend_transaction.sync_directory(RECEIPT.parent)


def prepare(path, data, api_get, idle, recheck):
    require(Path(path) == pvr_playlist.PLAYLIST and not pending() and not native.busy(),
            "DEFERRED_PLAYLIST_REFETCH_PENDING")
    require(idle(), "DEFERRED_PLAYLIST_ACTIVITY")
    before = raw_playlist(path)
    current = network(api_get)
    # A newly provisioned client may not have its network yet.
    require(current is not None or before is None, "DEFERRED_PLAYLIST_NETWORK_UNKNOWN")
    if current is not None:
        require(current[1:] == (PERIOD, True), "DEFERRED_PLAYLIST_REFETCH_PERIOD")
    # Validate metadata needed for post-install verification before writing.
    pvr_playlist_metadata.parse_metadata(data)
    recheck()
    require(idle() and raw_playlist(path) == before, "DEFERRED_PLAYLIST_ACTIVITY")
    write({"schema": 1, "old": digest(before), "target": digest(data),
           "network": current[0] if current else None, "phase": "prepared", "requested_at": 0})


def read():
    state = native.read_private(RECEIPT)
    require(isinstance(state, dict) and set(state) == {"schema", "old", "target", "network", "phase", "requested_at"}
            and state["schema"] == 1 and isinstance(state["target"], str) and DIGEST.fullmatch(state["target"])
            and (state["old"] is None or isinstance(state["old"], str) and DIGEST.fullmatch(state["old"]))
            and (state["network"] is None or isinstance(state["network"], str) and UUID.fullmatch(state["network"]))
            and state["phase"] in ("prepared", "requested", "bouquet_attempted")
            and type(state["requested_at"]) is int and state["requested_at"] >= 0,
            "DEFERRED_PLAYLIST_REFETCH_REVIEW")
    return state


def groups(value):
    return {x.strip() for x in re.split(r"[,|\n]", value or "") if x.strip()}


def number_matches(value, expected):
    try:
        return Decimal(str(value)) == Decimal(expected)
    except (InvalidOperation, ValueError, TypeError):
        return False


def inventory(api_get, uuid, raw):
    """Verify target mux identity and owned channel mappings, never edit them."""
    entries = pvr_playlist_metadata.parse_metadata(raw)
    urls = convergence._urls(raw)
    require(len(entries) == len(urls) and all(v == 1 for v in urls.values()), WAIT)
    expected = dict(zip((e.cuid for e in entries), zip(entries, urls)))
    muxes = [m for m in convergence._grid(api_get, "mpegts/mux/grid") if m.get("network_uuid") == uuid]
    if len(muxes) != len(expected):
        return None, False
    by_mux = {}
    seen = set()
    for m in muxes:
        cuid = m.get("iptv_cuid")
        if cuid not in expected or cuid in seen or not UUID.fullmatch(m.get("uuid") or ""):
            return None, False
        e, url = expected[cuid]
        if (m.get("iptv_url") != url or m.get("iptv_sname") != e.name
                or not number_matches(m.get("channel_number"), e.number)):
            return None, False
        seen.add(cuid)
        by_mux[m["uuid"]] = e
    if len(by_mux) != len(expected):
        return None, False
    services = defaultdict(list)
    for s in convergence._grid(api_get, "mpegts/service/grid"):
        if s.get("multiplex_uuid") in by_mux:
            if not UUID.fullmatch(s.get("uuid") or ""):
                return None, False
            services[s["multiplex_uuid"]].append(s["uuid"])
    if any(len(services[m]) != 1 for m in by_mux):
        return None, False
    bouquets = [b for b in convergence._grid(api_get, "bouquet/grid") if b.get("source") == "iptv-network://" + uuid]
    if len(bouquets) != 1 or not UUID.fullmatch(bouquets[0].get("uuid") or "") or bouquets[0].get("enabled") is not True:
        return None, False
    bq = bouquets[0]["uuid"]
    tags = {t["uuid"]: t.get("name") for t in convergence._grid(api_get, "channeltag/grid") if UUID.fullmatch(t.get("uuid") or "")}
    mapped = defaultdict(list)
    for ch in convergence._grid(api_get, "channel/grid"):
        if ch.get("bouquet") == bq:
            members = ch.get("services")
            if not isinstance(members, list):
                return None, False
            if len(members) == 1:
                mapped[members[0]].append(ch)
    for m, e in by_mux.items():
        candidates = mapped[services[m][0]]
        if len(candidates) != 1:
            return bq, False
        ch = candidates[0]
        if (ch.get("name") != e.name or not number_matches(ch.get("number"), e.number)
                or not isinstance(ch.get("tags"), list)
                or not groups(e.group) <= {tags.get(t) for t in ch["tags"]}):
            return bq, False
    return bq, True


def kodi_ready(rpc, raw):
    """Positive membership witness, preserving extra manually managed groups."""
    expected = pvr_playlist_metadata.parse_metadata(raw)
    def rows(method, params, key):
        ok, result, _ = rpc(method, params=dict(params, limits={"start": 0, "end": 20000}), retries=0, log_on_error=False)
        if not ok or not isinstance(result, dict):
            raise ValueError("KODI_GRID")
        items, limits = result.get(key), result.get("limits")
        if (not isinstance(items, list) or not isinstance(limits, dict) or limits.get("start") != 0
                or limits.get("end") != len(items) or limits.get("total") != len(items)
                or not all(isinstance(x, dict) and isinstance(x.get("label"), str) for x in items)):
            raise ValueError("KODI_GRID")
        return items
    names = Counter(e.name for e in expected)
    actual = Counter(x["label"] for x in rows("PVR.GetChannels", {"channelgroupid":"alltv"}, "channels"))
    if not all(actual[n] >= k for n,k in names.items()):
        return False
    wanted = defaultdict(Counter)
    for e in expected:
        for g in groups(e.group):
            wanted[g][e.name] += 1
    observed = rows("PVR.GetChannelGroups", {"channeltype":"tv"}, "channelgroups")
    for group, members in wanted.items():
        ids = [x.get("channelgroupid") for x in observed if x["label"] == group]
        if len(ids) != 1 or type(ids[0]) is not int:
            return False
        present = Counter(x["label"] for x in rows("PVR.GetChannels", {"channelgroupid":ids[0]}, "channels"))
        if not all(present[n] >= k for n,k in members.items()):
            return False
    return True


def resume(api_get, post, rpc, idle, recheck):
    """At most one explicit refetch and one targeted bouquet request per digest.

    If interrupted at the dispatch boundary, the native hourly refresh is the
    safe fallback. No blind request replay, no edits to DVR or channel records.
    """
    if not pending():
        return None
    try:
        state = read()
        raw = raw_playlist()
        current_hash = digest(raw)
        if state["phase"] == "prepared" and current_hash == state["old"]:
            clear()  # Interrupted before atomic replacement.
            return None
        require(raw is not None and current_hash == state["target"] and not native.busy(),
                "DEFERRED_PLAYLIST_REFETCH_REVIEW")
        current = network(api_get)
        if current is None:
            return {"status": WAIT}
        uuid, period, enabled = current
        require(period == PERIOD and enabled and state["network"] in (None, uuid),
                "DEFERRED_PLAYLIST_REFETCH_REVIEW")
        if state["phase"] == "prepared":
            require(idle(), "DEFERRED_PLAYLIST_ACTIVITY")
            recheck()
            require(idle() and digest(raw_playlist()) == current_hash and network(api_get) == current,
                    "DEFERRED_PLAYLIST_ACTIVITY")
            state = dict(state, network=uuid, phase="requested", requested_at=int(time.time()))
            write(state)  # Durable dispatch fence: do not replay ambiguously.
            ok, code, body = post("mpegts/network/refetch", {"uuid": uuid})
            if ok is not True or code != 200 or json.loads(body).get("requested") != 1:
                return {"status": WAIT}
            log_utils.state("iptv-refetch", "Playlist modificada: relectura inmediata solicitada.", module="PVR")
            return {"status": WAIT}  # asynchronous; next cycle verifies
        if convergence.check(api_get) != convergence.CONVERGED:
            return {"status": WAIT}
        bouquet, mapped = inventory(api_get, uuid, raw)
        if not mapped:
            if (bouquet and state["phase"] == "requested" and time.time() - state["requested_at"] >= 30
                    and idle()):
                recheck()
                require(idle() and digest(raw_playlist()) == current_hash and network(api_get) == current,
                        "DEFERRED_PLAYLIST_ACTIVITY")
                write(dict(state, phase="bouquet_attempted"))
                ok, code, _ = post("bouquet/scan", {"uuid": bouquet})
                if ok is True and 200 <= code < 300:
                    log_utils.state("iptv-bouquet", "Actualización específica del bouquet solicitada.", module="PVR")
            return {"status": WAIT}
        if not kodi_ready(rpc, raw):
            return {"status": "DEFERRED_KODI_CONVERGENCE"}
        recheck()
        require(digest(raw_playlist()) == current_hash and not native.busy() and network(api_get) == current,
                "DEFERRED_PLAYLIST_REFETCH_REVIEW")
        clear()
        log_utils.state("iptv-refetch", "Playlist actualizada; canales y grupos esperados verificados.", module="PVR")
        return {"status": "UPDATED"}
    except pvr_iptv_limit.LimitError as exc:
        return {"status": exc.args[0]}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
        return {"status": "DEFERRED_PLAYLIST_REFETCH_REVIEW"}
