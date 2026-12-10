import json
import tempfile
from pathlib import Path
import unittest

from unittest.mock import Mock, patch

from lib import pvr_config as config


UUID = "1" * 32
EXTERNAL = "2" * 32
USER = "3" * 32
TARGET_SOURCE = "4" * 32
LEGACY_SOURCE = "5" * 32
LINEAR = "6" * 32


class NativeConfigTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.factory = Path(temp.name) / "factory"
        self.user = Path(temp.name) / "user"
        for root in (self.factory, self.user):
            grabber = root / "bin/tv_grab_file"
            grabber.parent.mkdir(parents=True)
            grabber.write_bytes(b"#!/bin/sh\nexit 0\n")
            grabber.chmod(0o755)
        self.general = {
            "http_user_agent": "old",
        }

        self.epg = {
            "channel_rename": True,
            "channel_renumber": False,
            "channel_reicon": False,
        }

        self.internal = {
            "path": str(self.factory / "bin/tv_grab_file"),
            "enabled": False,
            "scrape_extra": False,
        }

        self.external = {
            "path": "xmltv.sock",
            "enabled": False,
            "scrape_extra": False,
        }

        self.user_module = {"path": str(self.user / "bin/tv_grab_file"), "enabled": True, "scrape_extra": True}
        self.sources = {}
        self.channels = {LINEAR: True}
        self.modules = [UUID, EXTERNAL]

        self.api_get = Mock(
            side_effect=self.get
        )

        self.api_post = Mock(
            side_effect=self.post
        )

    def get(self, endpoint, query=None, **kwargs):

        if endpoint == "epggrab/module/list":

            return True, 200, {
                "entries": [
                    {"uuid": uuid}
                    for uuid in self.modules
                ],
            }, ""

        if endpoint == "channel/grid":
            return True, 200, {"total": len(self.channels), "entries": [
                {"uuid": uid, "enabled": enabled} for uid, enabled in self.channels.items()
            ]}, ""
        if endpoint == "epggrab/channel/list":
            return True, 200, {"entries": [
                {"uuid": uid, "params": [{"id": key, "value": val} for key, val in src.items()]}
                for uid, src in self.sources.items()]}, ""
        if endpoint == "config/load":

            values = self.general
            node = {"class": "config"}

        elif endpoint == "epggrab/config/load":

            values = self.epg
            node = {"class": "epggrab"}

        elif endpoint == "idnode/load":

            uuid = query["uuid"]

            if uuid == UUID:

                values = self.internal

                node = {
                    "uuid": uuid,
                    "class": config.XMLTV_CLASS,
                }

            elif uuid == USER:
                values = self.user_module
                node = {"uuid": uuid, "class": config.XMLTV_CLASS}
            elif uuid in self.sources:
                values = self.sources[uuid]
                node = {"uuid": uuid, "class": "epggrab_channel"}
            else:

                values = self.external

                node = {
                    "uuid": uuid,
                    "class": "epggrab_mod_ext_xmltv",
                }

        else:
            raise AssertionError(endpoint)

        node["params"] = [
            {"id": key, "value": value}
            for key, value in values.items()
        ]

        return True, 200, {
            "entries": [node],
        }, ""

    def post(self, endpoint, form, **kwargs):

        payload = json.loads(form["node"])

        if endpoint == "config/save":
            self.general.update(payload)

        elif endpoint == "epggrab/config/save":
            self.epg.update(payload)

        elif endpoint == "idnode/save":

            uuid = payload.pop("uuid")

            obj = self.internal if uuid == UUID else self.user_module if uuid == USER else self.sources[uuid]
            obj.update(payload)

        else:
            raise AssertionError(endpoint)

        return True, 200, "{}"

    def ensure(self):

        return config.ensure_config(
            self.api_get,
            self.api_post,
            authorized=True, active_root=self.factory, allowed_roots=(self.factory, self.user),
            activity_allowed=lambda: True,
        )

    def test_grabber_can_change_with_the_verified_addon(self):
        grabber = self.factory / "bin/tv_grab_file"
        for text in ("#!/bin/sh\n# Old firmware\nexit 0\n", "#!/bin/sh\n# New package\nexit 0\n"):
            grabber.write_text(text)
            self.assertIn(self.ensure()["status"], ("UPDATED", "UNCHANGED"))
        grabber.unlink()
        with self.assertRaisesRegex(config.ConfigError, "XMLTV_NATIVE_GRABBER_MISSING"):
            self.ensure()

    def test_not_authorized(self):

        self.assertEqual(
            config.ensure_config(
                self.api_get,
                self.api_post,
            )["status"],
            "NOT_AUTHORIZED",
        )

        self.api_get.assert_not_called()
        self.api_post.assert_not_called()

    def test_native_configuration(self):

        self.assertEqual(
            self.ensure()["status"],
            "UPDATED",
        )

        self.assertEqual(
            self.general["http_user_agent"],
            config.USER_AGENT,
        )

        self.assertFalse(
            self.epg["channel_rename"]
        )

        self.assertTrue(
            self.internal["enabled"]
        )

        self.assertTrue(
            self.internal["scrape_extra"]
        )

        self.assertFalse(
            self.external["scrape_extra"]
        )

        self.assertEqual(
            self.api_post.call_count, 3
        )

    def test_idempotent(self):

        self.ensure()
        self.api_post.reset_mock()

        self.assertEqual(
            self.ensure()["status"],
            "UNCHANGED",
        )

        self.api_post.assert_not_called()

    def test_missing_module(self):

        self.modules = [EXTERNAL]

        with self.assertRaisesRegex(
            config.ConfigError,
            "XMLTV_EFFECTIVE_MODULE_MISSING",
        ):
            self.ensure()

        self.api_post.assert_not_called()

    def test_missing_property(self):

        del self.internal["scrape_extra"]

        with self.assertRaises(
            config.ConfigError
        ):
            self.ensure()

        self.api_post.assert_not_called()

    def test_http_write_failure(self):

        self.api_post.side_effect = None

        self.api_post.return_value = (
            False, 403, ""
        )

        with self.assertRaisesRegex(
            config.ConfigError,
            "API_SAVE_FAILED",
        ):
            self.ensure()

    def test_readback_required(self):

        self.api_post.side_effect = None

        self.api_post.return_value = (
            True, 200, "{}"
        )

        with self.assertRaisesRegex(
            config.ConfigError,
            "CONFIG_WRITE_NOT_CONFIRMED",
        ):
            self.ensure()

    def with_legacy(self, target=True):
        self.modules.append(USER)
        self.sources[LEGACY_SOURCE] = {"id": "test.id", "path": self.user_module["path"],
                                       "channels": [LINEAR], "enabled": True}
        if target:
            self.sources[TARGET_SOURCE] = {"id": "test.id", "path": self.internal["path"],
                                           "channels": [], "enabled": True}

    def test_associations_copied_before_duplicate_disabled(self):
        self.with_legacy()
        self.assertEqual(self.ensure()["status"], "UPDATED")
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [LINEAR])
        self.assertEqual(self.sources[LEGACY_SOURCE]["channels"], [LINEAR])
        self.assertFalse(self.user_module["enabled"])
        self.assertEqual(self.ensure()["status"], "UNCHANGED")

    def test_discovery_can_resume_after_restart_without_disabling_old_source(self):
        self.with_legacy(target=False)
        self.assertEqual(self.ensure()["status"], "DEFERRED_XMLTV_DISCOVERY")
        self.assertTrue(self.user_module["enabled"])
        self.assertTrue(self.internal["enabled"])
        self.assertEqual(self.ensure()["status"], "DEFERRED_XMLTV_DISCOVERY")
        self.sources[TARGET_SOURCE] = {"id": "test.id", "path": self.internal["path"],
                                       "channels": [], "enabled": True}
        self.assertEqual(self.ensure()["status"], "UPDATED")

    def test_rejected_duplicate_disable_rolls_back_target_links(self):
        self.with_legacy()
        def fail(endpoint, form, **options):
            node = json.loads(form["node"])
            if node.get("uuid") == USER:
                return False, 403, ""
            return self.post(endpoint, form, **options)
        self.api_post.side_effect = fail
        with self.assertRaisesRegex(config.ConfigError, "API_SAVE_FAILED"):
            self.ensure()
        self.assertTrue(self.user_module["enabled"])
        self.assertFalse(self.internal["enabled"])
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [])
        self.assertEqual(self.sources[LEGACY_SOURCE]["channels"], [LINEAR])

    def test_duplicate_matches_effective_root_only(self):
        self.with_legacy()
        self.user_module["path"] = self.internal["path"]
        with self.assertRaisesRegex(config.ConfigError, "XMLTV_MODULE_NOT_UNIQUE"):
            self.ensure()
        self.api_post.assert_not_called()

    def test_blocked_activity_prevents_all_writes(self):
        self.with_legacy()
        status = config.ensure_config(self.api_get, self.api_post, authorized=True,
                                      active_root=self.factory, allowed_roots=(self.factory, self.user),
                                      activity_allowed=lambda: False)
        self.assertEqual(status["status"], "DEFERRED_ACTIVITY")
        self.api_post.assert_not_called()

    def test_donor_remains_enabled_until_receiver_links_are_on_disk(self):
        self.with_legacy()
        persisted = self.factory / "configuration"
        epg = persisted / "epggrab"
        channels = epg / "xmltv/channels"
        channels.mkdir(parents=True)
        args = dict(authorized=True, active_root=self.factory, allowed_roots=(self.factory, self.user),
                    activity_allowed=lambda: True, config_root=persisted)
        self.assertEqual(config.ensure_config(self.api_get, self.api_post, **args)["status"],
                         "DEFERRED_XMLTV_PERSISTENCE")
        self.assertTrue(self.user_module["enabled"])
        (channels / TARGET_SOURCE).write_text(json.dumps({
            "modid": self.internal["path"], "id": "test.id", "channels": [LINEAR],
        }))
        self.assertEqual(config.ensure_config(self.api_get, self.api_post, **args)["status"],
                         "DEFERRED_XMLTV_PERSISTENCE")
        self.assertFalse(self.user_module["enabled"])
        (epg / "config").write_text(json.dumps({
            "channel_rename": False, "modules": {self.internal["path"]: self.internal,
                                                  self.user_module["path"]: self.user_module},
        }))
        self.assertEqual(config.ensure_config(self.api_get, self.api_post, **args)["status"], "UNCHANGED")

    def test_saved_donor_links_migrate_even_when_old_module_is_not_registered(self):
        self.with_legacy()
        self.modules.remove(USER)
        old = self.sources.pop(LEGACY_SOURCE)
        persisted = self.factory / "configuration"
        channel_dir = persisted / "epggrab/xmltv/channels"
        channel_dir.mkdir(parents=True)
        old["modid"] = old.pop("path")
        origin = channel_dir / LEGACY_SOURCE
        origin.write_text(json.dumps(old))
        result = config.ensure_config(self.api_get, self.api_post, authorized=True,
                                      active_root=self.factory, allowed_roots=(self.factory, self.user),
                                      activity_allowed=lambda: True, config_root=persisted)
        self.assertEqual(result["status"], "DEFERRED_XMLTV_PERSISTENCE")
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [LINEAR])
        self.assertEqual(json.loads(origin.read_text()), old)

    def test_multi_channel_links_are_unordered(self):
        self.with_legacy()
        other = "7" * 32
        self.channels[other] = True
        self.sources[LEGACY_SOURCE]["channels"].append(other)

        def prepend_links(endpoint, form, **options):
            result = self.post(endpoint, form, **options)
            if json.loads(form["node"]).get("uuid") == TARGET_SOURCE:
                self.sources[TARGET_SOURCE]["channels"].reverse()
            return result

        self.api_post.side_effect = prepend_links
        self.assertEqual(self.ensure()["status"], "UPDATED")
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [other, LINEAR])
        self.assertFalse(self.user_module["enabled"])
        self.assertEqual(self.ensure()["status"], "UNCHANGED")

    def test_missing_channel_uuid_is_not_migrated(self):
        self.with_legacy()
        orphan = "7" * 32
        self.sources[LEGACY_SOURCE]["channels"].append(orphan)
        self.assertEqual(self.ensure()["status"], "UPDATED")
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [LINEAR])
        self.assertEqual(self.sources[LEGACY_SOURCE]["channels"], [LINEAR, orphan])

    def test_disabled_channel_defers_migration_without_unlinking(self):
        self.with_legacy()
        self.channels[LINEAR] = False
        self.assertEqual(self.ensure()["status"], "DEFERRED_XMLTV_CHANNEL_DISABLED")
        self.assertTrue(self.user_module["enabled"])
        self.api_post.assert_not_called()

    def test_partial_save_rolls_back_without_removing_original_links(self):
        self.with_legacy()
        other, last = "7" * 32, "8" * 32
        self.channels.update({other: True, last: True})
        self.sources[LEGACY_SOURCE]["channels"].extend((other, last))
        self.sources[TARGET_SOURCE]["channels"] = [LINEAR]

        def only_first_link(endpoint, form, **options):
            node = json.loads(form["node"])
            if node.get("uuid") == TARGET_SOURCE and len(node["channels"]) == 3:
                node["channels"] = [other, LINEAR]
                form = {"node": json.dumps(node)}
            return self.post(endpoint, form, **options)

        self.api_post.side_effect = only_first_link
        with self.assertRaisesRegex(config.ConfigError, "^CONFIG_WRITE_NOT_CONFIRMED$"):
            self.ensure()
        self.assertEqual(self.sources[TARGET_SOURCE]["channels"], [LINEAR])
        self.assertTrue(self.user_module["enabled"])
        self.assertFalse(self.internal["enabled"])

    def test_native_arguments_are_cleared_when_configured(self):
        self.internal["args"] = "--description"
        self.assertEqual(self.ensure()["status"], "UPDATED")
        self.assertEqual(self.internal["args"], "")
        self.assertEqual(config.property_value({"args": {"id": "args"}}, "args", str), "")
        self.assertEqual(self.ensure()["status"], "UNCHANGED")

    def test_only_owned_settings_written(self):

        self.ensure()

        written = [
            json.loads(
                call.args[1]["node"]
            )
            for call in self.api_post.call_args_list
        ]

        self.assertEqual(
            written,
            [
                {"http_user_agent": config.USER_AGENT},
                {"channel_rename": False},
                {
                    "uuid": UUID,
                    "enabled": True,
                    "scrape_extra": True,
                },
            ],
        )


if __name__ == "__main__":
    unittest.main()
