# -*- coding: utf-8 -*-
"""Configuracion idempotente mediante la API nativa TVH."""

import hashlib
import json
import re

from pathlib import Path

from lib.pvr_http import (
    _tvh_api_get_json,
    _tvh_api_post_form,
)


USER_AGENT = "samsung-agent/1.1"

XMLTV_CLASS = "epggrab_mod_int_xmltv"
NATIVE_GRABBER_SHA256 = "1d92cc8a180caa536b0aed23879240dda5af9b0decc588f990affa3d8f7e4a60"

UUID_PATTERN = re.compile(r"[0-9a-f]{32}")


class ConfigError(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise ConfigError(code)


def entries(api_get, endpoint, query=None):

    ok, code, data, _ = api_get(
        endpoint,
        query=query,
        timeout_s=10,
    )

    require(
        ok is True
        and code == 200
        and isinstance(data, dict)
        and isinstance(data.get("entries"), list),
        "API_LOAD_FAILED:" + endpoint,
    )

    return data["entries"]


def single_node(api_get, endpoint, query=None):

    rows = entries(
        api_get, endpoint, query
    )

    require(
        len(rows) == 1
        and isinstance(rows[0], dict),
        "INVALID_NODE:" + endpoint,
    )

    return rows[0]


def properties(node):

    result = {}

    params = node.get("params")

    require(
        isinstance(params, list),
        "INVALID_NODE_PROPERTIES",
    )

    for prop in params:

        require(
            isinstance(prop, dict)
            and isinstance(prop.get("id"), str)
            and prop["id"] not in result,
            "INVALID_PROPERTY",
        )

        result[prop["id"]] = prop

    return result


def property_value(props, key, expected_type):

    require(
        key in props
        and "value" in props[key],
        "PROPERTY_MISSING:" + key,
    )

    value = props[key]["value"]

    require(
        type(value) is expected_type,
        "PROPERTY_TYPE_MISMATCH:" + key,
    )

    return value


def load_module(api_get, uuid):

    node = single_node(
        api_get,
        "idnode/load",
        {"uuid": uuid, "meta": 1},
    )

    require(
        node.get("uuid") == uuid,
        "MODULE_IDENTITY_MISMATCH",
    )

    return node


def changes_for(node, desired):

    props = properties(node)

    changes = {}

    for key, value in desired.items():

        observed = property_value(
            props, key, type(value)
        )

        if observed == value:
            continue

        require(
            not props[key].get("rdonly")
            and not props[key].get("readonly"),
            "PROPERTY_READ_ONLY:" + key,
        )

        changes[key] = value

    return changes


def save(api_post, endpoint, payload):

    ok, code, _ = api_post(
        endpoint,
        {"node": json.dumps(payload)},
        timeout_s=15,
    )

    require(
        ok is True
        and 200 <= code < 300,
        "API_SAVE_FAILED:" + endpoint,
    )


def reconcile(
    api_post,
    load,
    save_endpoint,
    desired,
    uuid=None,
):

    before = load()

    changes = changes_for(
        before, desired
    )

    if not changes:
        return "UNCHANGED"

    payload = dict(changes)

    if uuid is not None:
        payload["uuid"] = uuid

    save(
        api_post,
        save_endpoint,
        payload,
    )

    require(
        not changes_for(load(), desired),
        "CONFIG_WRITE_NOT_CONFIRMED",
    )

    return "UPDATED"


def native_modules(api_get, active_root, allowed_roots):
    paths = {str(root / "bin/tv_grab_file") for root in (*allowed_roots, active_root)}
    active = str(active_root / "bin/tv_grab_file")
    candidates = {}
    seen = set()
    rows = entries(api_get, "epggrab/module/list")
    require(len(rows) <= 128, "INVALID_MODULE_COUNT")
    for row in rows:
        uuid = row.get("uuid") if isinstance(row, dict) else None
        require(isinstance(uuid, str) and UUID_PATTERN.fullmatch(uuid) and uuid not in seen,
                "INVALID_MODULE_UUID")
        seen.add(uuid)
        node = load_module(api_get, uuid)
        if node.get("class") != XMLTV_CLASS:
            continue
        path = property_value(properties(node), "path", str)
        if path not in paths:
            continue
        # A symlink or an alias of the executable is not a second package.
        require(Path(path).resolve() == Path(path), "XMLTV_MODULE_PATH_UNVERIFIED")
        candidates[uuid] = path

    selected = [uuid for uuid, path in candidates.items() if path == active]
    require(len(selected) == 1, "XMLTV_MODULE_NOT_UNIQUE" if len(selected) > 1
            else "XMLTV_EFFECTIVE_MODULE_MISSING")
    return selected[0], candidates


def checked_node(api_get, uuid, node_class, path):
    node = load_module(api_get, uuid)
    require(node.get("class") == node_class and property_value(properties(node), "path", str) == path,
            "XMLTV_MODULE_IDENTITY_CHANGED")
    return node


def xmltv_links(api_get, target, others):
    rows = entries(api_get, "epggrab/channel/list")
    require(len(rows) <= 12000, "XMLTV_SOURCE_LIMIT")
    sources = {}
    for row in rows:
        require(isinstance(row, dict), "INVALID_XMLTV_SOURCE")
        props = properties(row)
        path = property_value(props, "path", str)
        if path not in (*others, target):
            continue
        identity = property_value(props, "id", str)
        uuid = row.get("uuid")
        links = property_value(props, "channels", list)
        require(isinstance(uuid, str) and UUID_PATTERN.fullmatch(uuid) and identity
                and all(isinstance(link, str) and UUID_PATTERN.fullmatch(link) for link in links),
                "INVALID_XMLTV_SOURCE")
        key = (path, identity)
        require(key not in sources, "XMLTV_SOURCE_NOT_UNIQUE")
        sources[key] = (uuid, links, property_value(props, "enabled", bool))

    required = {}
    for (path, identity), (_, links, _) in sources.items():
        if path != target and links:
            required.setdefault(identity, set()).update(links)
    missing = False
    plan = []
    for identity, links in required.items():
        effective = sources.get((target, identity))
        if effective is None:
            missing = True
            continue
        uuid, observed, enabled = effective
        require(enabled, "XMLTV_EFFECTIVE_SOURCE_DISABLED")
        desired = observed + sorted(links.difference(observed))
        if desired != observed:
            def load(uuid=uuid, identity=identity):
                node = checked_node(api_get, uuid, "epggrab_channel", target)
                require(property_value(properties(node), "id", str) == identity,
                        "XMLTV_SOURCE_IDENTITY_CHANGED")
                return node
            plan.append(("idnode/save", uuid, load, {"channels": desired}))
    return missing, plan


def apply_verified(api_post, plan, writable, verify):
    changed = []
    try:
        for endpoint, uuid, load, desired in plan:
            node = load()
            modifications = changes_for(node, desired)
            if not modifications:
                continue
            require(writable(), "XMLTV_ACTIVITY_CHANGED")
            original = {key: property_value(properties(node), key, type(desired[key]))
                        for key in modifications}
            changed.append((endpoint, uuid, load, original, modifications))
            reconcile(api_post, load, endpoint, modifications, uuid=uuid)
        verify()
    except Exception:
        restored = True
        for endpoint, uuid, load, original, intended in reversed(changed):
            try:
                props = properties(load())
                require(all(property_value(props, key, type(value)) in (value, intended[key])
                            for key, value in original.items()), "XMLTV_CONCURRENT_CHANGE")
                reconcile(api_post, load, endpoint, original, uuid=uuid)
            except Exception:
                restored = False
        require(restored, "XMLTV_ROLLBACK_NOT_CONFIRMED")
        raise
    return bool(changed)


def unexposed_links(config, registered, allowed_roots):
    """Tvheadend skips stored source rows when their module path is undiscovered."""
    folder = config / "epggrab/xmltv/channels"
    expected = {str(root / "bin/tv_grab_file") for root in allowed_roots}
    if not expected.difference(registered) or not folder.exists():
        return False
    if folder.resolve() != folder:
        raise ConfigError("XMLTV_SOURCE_STORE_UNVERIFIED")
    for path in folder.iterdir():
        if not UUID_PATTERN.fullmatch(path.name):
            continue
        require(not path.is_symlink() and path.is_file(), "XMLTV_SOURCE_STORE_UNVERIFIED")
        with path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        require(len(raw) <= 1024 * 1024, "XMLTV_SOURCE_STORE_UNVERIFIED")
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError) as error:
            raise ConfigError("XMLTV_SOURCE_STORE_UNVERIFIED") from error
        require(isinstance(row, dict), "XMLTV_SOURCE_STORE_UNVERIFIED")
        if row.get("modid") in expected.difference(registered) and row.get("channels"):
            return True
    return False


def ensure_config(api_get=_tvh_api_get_json, api_post=_tvh_api_post_form, *,
                  authorized=False, active_root=None, activity_allowed=lambda: False,
                  allowed_roots=None, config_root=None):
    if authorized is not True:
        return {"status": "NOT_AUTHORIZED"}
    if active_root is None:
        from lib import tvheadend_boot as boot, tvheadend_selection as selection
        try:
            active_root = selection.running_root(boot.ACTIVE_ADDON)
            config_root = boot.ACTIVE_CONFIG
        except (OSError, ValueError, RuntimeError) as error:
            raise ConfigError("XMLTV_EFFECTIVE_ADDON_UNVERIFIED") from error
    if allowed_roots is None:
        from lib import tvheadend_boot as boot, tvheadend_selection as selection
        allowed_roots = (selection.FACTORY, boot.ACTIVE_ADDON)
    active_root = Path(active_root)
    active, modules = native_modules(api_get, active_root, allowed_roots)
    if config_root is not None and unexposed_links(config_root, set(modules.values()), allowed_roots):
        return {"status": "DEFERRED_XMLTV_SOURCE_NOT_VISIBLE"}
    grabber = active_root / "bin/tv_grab_file"
    # The validated R29/R31 NG and NE packages ship the same native script.
    require(grabber.is_file() and grabber.stat().st_size <= 128 * 1024
            and hashlib.sha256(grabber.read_bytes()).hexdigest() == NATIVE_GRABBER_SHA256,
            "XMLTV_NATIVE_GRABBER_UNVERIFIED")

    def general():
        return single_node(api_get, "config/load")

    def epg():
        return single_node(api_get, "epggrab/config/load")

    def module(uuid):
        return lambda: checked_node(api_get, uuid, XMLTV_CLASS, modules[uuid])

    general_plan = ("config/save", None, general, {"http_user_agent": USER_AGENT})
    epg_plan = ("epggrab/config/save", None, epg, {"channel_rename": False})
    target_settings = {"enabled": True, "scrape_extra": True}
    if "args" in properties(module(active)()):
        # The native script fetches the guide only when invoked without args.
        target_settings["args"] = ""
    target_plan = ("idnode/save", active, module(active), target_settings)
    duplicates = {uuid: path for uuid, path in modules.items() if uuid != active}
    missing, links = xmltv_links(api_get, modules[active], set(duplicates.values())) if duplicates else (False, [])
    disable = [("idnode/save", uuid, module(uuid), {"enabled": False}) for uuid in duplicates]

    if missing or links:
        props = properties(epg())
        if any(property_value(props, key, bool) for key in ("channel_renumber", "channel_reicon")):
            return {"status": "DEFERRED_XMLTV_CHANNEL_UPDATE_POLICY"}

    plan = [general_plan, epg_plan, target_plan]
    if not missing:
        plan = [general_plan, epg_plan, *links, target_plan, *disable]
    # Validate all properties, including read-only fields, before writing.
    changes = [changes_for(load(), desired) for _, _, load, desired in plan]
    if not any(changes):
        return {"status": "DEFERRED_XMLTV_DISCOVERY" if missing else "UNCHANGED"}
    if activity_allowed() is not True:
        return {"status": "DEFERRED_ACTIVITY"}
    def verify():
        if duplicates and not missing:
            pending, remaining = xmltv_links(api_get, modules[active], set(duplicates.values()))
            require(not pending and not remaining, "XMLTV_LINKS_NOT_CONFIRMED")

    try:
        apply_verified(api_post, plan, activity_allowed, verify)
    except ConfigError as error:
        if str(error) == "XMLTV_ACTIVITY_CHANGED":
            return {"status": "DEFERRED_ACTIVITY"}
        raise
    # While the effective source IDs are still being discovered, keep the old
    # grabbers enabled. The native schedule can retry after outages or restarts.
    if missing:
        return {"status": "DEFERRED_XMLTV_DISCOVERY"}
    return {"status": "UPDATED"}
