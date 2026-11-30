import hashlib
import io
import json
import unittest
import zipfile
import xml.etree.ElementTree as ET

from lib import settings_update as s


def make_package(target='Amlogic-ng.arm', version='21.99.29'):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        root = s.ADDON + '/'
        z.writestr(root + 'addon.xml', '<addon id="service.coreelec.settings" version="%s" />' % version)
        for name in ('service.py','default.py','resources/lib/oeWindows.py', 'resources/lib/modules/hardware.py','resources/lib/modules/storage.py'):
            z.writestr(root + name, 'pass\n')
    data = out.getvalue()
    package = {'target':target,'version':version,'path':f'system/settings/{target}/{s.ADDON}-{version}.zip','size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    return data, package


class SettingsUpdateTests(unittest.TestCase):
    def test_system_two_component_version(self):
        self.assertTrue(s.parse_version('21.99.29') > s.parse_version('21.2'))
        self.assertEqual(s.parse_version('21.2'), (21,2,0,0))

    def test_reject_bad_version(self):
        for value in ('21.2.','21.x','21.02','21.99.29-evil',''):
            with self.subTest(value=value), self.assertRaises(s.SettingsUpdateError):
                s.parse_version(value)

    def test_select_target(self):
        a, pa = make_package()
        b, pb = make_package('Amlogic-ne.aarch64')
        m = json.dumps({'schema':1,'addon_id':s.ADDON,'kodi_major':21,'packages':[pa,pb]}).encode()
        self.assertEqual(s.parse_manifest(m, '21','Amlogic-ng.arm')['target'], 'Amlogic-ng.arm')
        self.assertEqual(s.parse_manifest(m, '21','Amlogic-ne.aarch64')['target'], 'Amlogic-ne.aarch64')
        with self.assertRaises(s.SettingsUpdateError):
            s.parse_manifest(m,'22','Amlogic-ng.arm')

    def test_hash_and_zip(self):
        data, p = make_package()
        s.validate_zip(data,p)
        with self.assertRaises(s.SettingsUpdateError):
            s.validate_zip(data+b'X',p)
        modified = dict(p, sha256='0'*64)
        with self.assertRaises(s.SettingsUpdateError):
            s.validate_zip(data,modified)

    def test_no_zip_traversal(self):
        data, p = make_package()
        out = io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            z.writestr(s.ADDON+'/../escape', 'bad')
        bad = out.getvalue()
        p = dict(p, size=len(bad), sha256=hashlib.sha256(bad).hexdigest())
        with self.assertRaises(s.SettingsUpdateError):
            s.validate_zip(bad,p)

    def test_duplicate_manifest_key(self):
        raw = b'{"schema":1,"schema":1}'
        with self.assertRaises(s.SettingsUpdateError):
            s.parse_manifest(raw,'21','Amlogic-ng.arm')

    def test_no_authorization(self):
        self.assertEqual(s.run('21','invalid',authorized=False),'NOT_AUTHORIZED')

if __name__ == '__main__':
    unittest.main()



class SettingsRpcDiagnostics182Tests(unittest.TestCase):
    def test_rpc_error_exposes_method_and_code(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch

        reply = json.dumps({
            'jsonrpc': '2.0',
            'id': 1,
            'error': {'code': -32602, 'message': 'Invalid params.'}
        })

        fake_xbmc = SimpleNamespace(
            executeJSONRPC=lambda payload: reply
        )

        with patch.dict(sys.modules, {'xbmc': fake_xbmc}):
            with self.assertRaises(s.SettingsUpdateError) as caught:
                s.rpc_call(
                    'Addons.SetAddonEnabled',
                    {'addonid': s.ADDON, 'enabled': False}
                )

        message = str(caught.exception)
        self.assertIn('method=Addons.SetAddonEnabled', message)
        self.assertIn('rpc_code=-32602', message)
        self.assertIn('Invalid params.', message)

    def test_rpc_success_unchanged(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch

        fake_xbmc = SimpleNamespace(
            executeJSONRPC=lambda payload: json.dumps({
                'jsonrpc': '2.0',
                'id': 1,
                'result': 'OK'
            })
        )

        with patch.dict(sys.modules, {'xbmc': fake_xbmc}):
            self.assertEqual(
                s.rpc_call(
                    'Addons.SetAddonEnabled',
                    {'addonid': s.ADDON, 'enabled': False}
                ),
                'OK'
            )

class SettingsSafety158Tests(unittest.TestCase):
    def test_boot_marker_is_separate_from_pending(self):
        self.assertEqual(s.BOOT_MARKER.name, 'boot-recovered.json')
        self.assertEqual(s.BOOT_MARKER.parent, s.STATE)

    def test_recovery_no_state_writes_nothing(self):
        from unittest.mock import patch
        with patch.object(s, 'STATE', __import__('pathlib').Path('/tmp/never-existing-settings-test-158')):
            self.assertEqual(s.recover_before_kodi(), 'NO_PENDING')

    def test_failed_manifest_version_uses_two_components(self):
        self.assertEqual(s.parse_version('21.2'), (21, 2, 0, 0))
        self.assertLess(s.parse_version('21.2'), s.parse_version('21.99.29'))


class OfflineBootRecovery158Tests(unittest.TestCase):
    def test_recover_first_install_after_interrupted_swap(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from lib import tvheadend_boot as boot
        with tempfile.TemporaryDirectory(prefix='settings-boot158-') as folder:
            base = Path(folder)
            state, active, system = (base / x for x in ('state','active','system'))
            state.mkdir()
            active.mkdir()
            system.mkdir()
            (active / 'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (system / 'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.2"/>')
            (state / 'pending.json').write_text(json.dumps({'old':'21.2','new':'21.99.29','previous_user':False}))
            with patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active), patch.object(s,'SYSTEM',system), patch.object(s,'BOOT_MARKER',state/'boot-recovered.json'), patch.object(boot,'boot_quiescent',return_value=True):
                self.assertEqual(s.recover_before_kodi(), 'FILES_RECOVERED')
                self.assertFalse(active.exists())
                self.assertTrue((state/'failed-install').is_dir())
                self.assertFalse((state/'pending.json').exists())
                self.assertEqual(json.loads((state/'boot-recovered.json').read_text()), {'version':'21.2'})

    def test_recover_previous_user_after_swap(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from lib import tvheadend_boot as boot
        with tempfile.TemporaryDirectory(prefix='settings-old158-') as folder:
            base = Path(folder)
            state, active = base/'state',base/'active'
            state.mkdir()
            active.mkdir()
            candidate = state/'candidate'
            candidate.mkdir()
            (active/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.30"/>')
            (candidate/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (state/'pending.json').write_text(json.dumps({'old':'21.99.29','new':'21.99.30','previous_user':True}))
            def fake_exchange(left,right):
                temp = base/'exchange-temp'
                left.rename(temp)
                right.rename(left)
                temp.rename(right)
            with patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active), patch.object(s,'BOOT_MARKER',state/'boot-recovered.json'), patch.object(boot,'boot_quiescent',return_value=True), patch.object(s.transaction,'atomic_exchange',side_effect=fake_exchange):
                self.assertEqual(s.recover_before_kodi(),'FILES_RECOVERED')
                self.assertEqual(s.local_version(active),'21.99.29')
                self.assertEqual(s.local_version(candidate),'21.99.30')
                self.assertFalse((state/'pending.json').exists())

    def test_offline_recovery_requires_quiescence(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from lib import tvheadend_boot as boot
        with tempfile.TemporaryDirectory(prefix='settings-unsafe158-') as folder:
            state = Path(folder)
            (state/'pending.json').write_text(json.dumps({'old':'21.2','new':'21.99.29','previous_user':False}))
            with patch.object(s,'STATE',state), patch.object(s,'BOOT_MARKER',state/'boot-recovered.json'), patch.object(boot,'boot_quiescent',return_value=False):
                with self.assertRaisesRegex(s.SettingsUpdateError,'BOOT_NOT_QUIESCENT'):
                    s.recover_before_kodi()
                self.assertTrue((state/'pending.json').exists())

    def test_safe_window_only_panel_and_legacy_modal(self):
        import sys
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            installed = Path(folder)
            addon_xml = installed / 'addon.xml'
            panel = {'value': ''}
            modal = {'value': False}

            xbmc = SimpleNamespace(
                getCondVisibility=lambda name: modal['value']
                if name == 'System.HasModalDialog' else False
            )
            xbmcgui = SimpleNamespace(
                Window=lambda ident: SimpleNamespace(
                    getProperty=lambda name: panel['value']
                )
            )

            with patch.object(s, 'ACTIVE', installed), patch.dict(
                sys.modules, {'xbmc': xbmc, 'xbmcgui': xbmcgui}
            ):
                # Instalación legacy sin indicador compartido.
                addon_xml.write_text(
                    '<addon id="service.coreelec.settings" '
                    'version="21.3.2"/>',
                    encoding='utf-8'
                )
                self.assertTrue(s.safe_window())

                modal['value'] = True
                self.assertFalse(s.safe_window())

                # Instalación moderna con indicador compartido.
                addon_xml.write_text(
                    '<addon id="service.coreelec.settings" '
                    'version="21.99.30"/>',
                    encoding='utf-8'
                )
                (installed / 'oe.py').write_text(
                    'MasQelec.SettingsPanelOpen',
                    encoding='utf-8'
                )

                # Otros diálogos no bloquean Settings moderno.
                self.assertTrue(s.safe_window())

                panel['value'] = '1'
                self.assertFalse(s.safe_window())

                panel['value'] = ''
                self.assertTrue(s.safe_window())


class SettingsLegacy189Tests(unittest.TestCase):
    def test_legacy_without_oe_and_modern_with_signal(self):
        import sys
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch

        state = {"panel": "", "modal": False}

        fake_gui = SimpleNamespace(
            Window=lambda number: SimpleNamespace(
                getProperty=lambda name: state["panel"]
            )
        )

        fake_xbmc = SimpleNamespace(
            getCondVisibility=lambda name: (
                state["modal"]
                if name == "System.HasModalDialog"
                else False
            )
        )

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            active = root / "active"
            system = root / "system"
            active.mkdir()
            system.mkdir()

            xml = active / "addon.xml"

            with (
                patch.object(s, "ACTIVE", active),
                patch.object(s, "SYSTEM", system),
                patch.dict(sys.modules, {
                    "xbmc": fake_xbmc,
                    "xbmcgui": fake_gui,
                }),
            ):
                xml.write_text(
                    '<addon id="service.coreelec.settings" version="21.3.2"/>'
                )

                self.assertTrue(s.safe_window())

                state["modal"] = True
                self.assertFalse(s.safe_window())
                state["modal"] = False

                state["panel"] = "1"
                self.assertFalse(s.safe_window())
                state["panel"] = ""

                xml.write_text(
                    '<addon id="service.coreelec.settings" version="21.99.30"/>'
                )

                self.assertFalse(s.safe_window())

                (active / "oe.py").write_text(
                    "SIGNAL = 'MasQelec.SettingsPanelOpen'"
                )

                self.assertTrue(s.safe_window())

                state["panel"] = "1"
                self.assertFalse(s.safe_window())


class SystemAddonNoToggle193Tests(unittest.TestCase):
    def test_no_addon_toggle_in_all_update_paths(self):
        import ast
        from pathlib import Path
        source = Path(s.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.assertNotIn('Addons.SetAddonEnabled', source)
        self.assertFalse(any(isinstance(n.func, ast.Name) and
                             n.func.id == 'set_enabled' for n in calls))

    def test_recover_preswap_without_disabling(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix='settings-system-193-') as folder:
            root = Path(folder)
            state, active = root/'state', root/'active'
            state.mkdir()
            active.mkdir()
            candidate = state/'candidate'
            candidate.mkdir()
            (active/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.3.2"/>')
            (candidate/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (state/'pending.json').write_text(json.dumps({
                'old':'21.3.2','new':'21.99.29','previous_user':True}))
            with (patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active),
                  patch.object(s,'safe_window',return_value=True),
                  patch.object(s,'kodi_state',return_value=('21.3.2',True)),
                  patch.object(s,'rescan',side_effect=AssertionError('UNEXPECTED_RESCAN')),
                  patch.object(s.transaction,'atomic_exchange',side_effect=AssertionError('UNEXPECTED_SWAP'))):
                self.assertEqual(s.recover_pending(), 'ROLLED_BACK')
                self.assertEqual(s.local_version(active),'21.3.2')
                self.assertFalse((state/'pending.json').exists())
                self.assertFalse(candidate.exists())

    def test_recover_preswap_rejects_wrong_kodi_state_and_preserves_journal(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix='settings-system-mismatch193-') as folder:
            root = Path(folder)
            state, active = root/'state', root/'active'
            state.mkdir()
            active.mkdir()
            candidate = state/'candidate'
            candidate.mkdir()
            (active/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.3.2"/>')
            (candidate/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (state/'pending.json').write_text(json.dumps({
                'old':'21.3.2','new':'21.99.29','previous_user':True}))
            with (patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active),
                  patch.object(s,'safe_window',return_value=True),
                  patch.object(s,'kodi_state',return_value=('21.99.29',True))):
                with self.assertRaisesRegex(s.SettingsUpdateError, 'RECOVERY_KODI_VERSION_MISMATCH'):
                    s.recover_pending()
                self.assertTrue((state/'pending.json').exists())
                self.assertTrue(candidate.exists())

    def test_recover_postswap_uses_atomic_exchange_no_toggle(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix='settings-system-post193-') as folder:
            root = Path(folder)
            state, active = root/'state',root/'active'
            state.mkdir()
            active.mkdir()
            candidate = state/'candidate'
            candidate.mkdir()
            (active/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (candidate/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.3.2"/>')
            (state/'pending.json').write_text(json.dumps({
                'old':'21.3.2','new':'21.99.29','previous_user':True}))
            def exchange(a,b):
                temp = root/'exchange'
                a.rename(temp)
                b.rename(a)
                temp.rename(b)
            with (patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active),
                  patch.object(s,'safe_window',return_value=True),
                  patch.object(s,'kodi_state',return_value=('21.3.2',True)),
                  patch.object(s,'rescan'),patch.object(s,'wait_version'),
                  patch.object(s.transaction,'atomic_exchange',side_effect=exchange),
                  patch.object(s.transaction,'sync_directory')):
                import sys
                from types import SimpleNamespace
                from unittest.mock import patch
                fake_xbmc = SimpleNamespace(Monitor=lambda: object())
                with patch.dict(sys.modules, {'xbmc': fake_xbmc}):
                    self.assertEqual(s.recover_pending(),'ROLLED_BACK')
                self.assertEqual(s.local_version(active),'21.3.2')
                self.assertFalse((state/'pending.json').exists())

    def test_preswap_recovery_keeps_journal_when_addon_disabled(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix='settings-system-disabled193-') as folder:
            root = Path(folder)
            state, active = root/'state',root/'active'
            state.mkdir()
            active.mkdir()
            candidate = state/'candidate'
            candidate.mkdir()
            (active/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.3.2"/>')
            (candidate/'addon.xml').write_text('<addon id="service.coreelec.settings" version="21.99.29"/>')
            (state/'pending.json').write_text(json.dumps({
                'old':'21.3.2','new':'21.99.29','previous_user':True}))
            with (patch.object(s,'STATE',state), patch.object(s,'ACTIVE',active),
                  patch.object(s,'safe_window',return_value=True),
                  patch.object(s,'kodi_state',return_value=('21.3.2',False))):
                with self.assertRaisesRegex(s.SettingsUpdateError,'KODI_ADDON_DISABLED'):
                    s.recover_pending()
                self.assertTrue((state/'pending.json').exists())



class SettingsPlatform216Tests(unittest.TestCase):
    def _package(self, target, include_storage):
        import hashlib
        import io
        import zipfile

        prefix = 'service.coreelec.settings/'
        files = (
            'addon.xml',
            'service.py',
            'default.py',
            'resources/lib/oeWindows.py',
            'resources/lib/modules/hardware.py',
        )
        if include_storage:
            files += ('resources/lib/modules/storage.py',)

        stream = io.BytesIO()
        with zipfile.ZipFile(
            stream, 'w', compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for name in files:
                content = (
                    b'<addon id="service.coreelec.settings" '
                    b'version="21.99.30"/>'
                    if name == 'addon.xml' else b'# test\\n'
                )
                archive.writestr(prefix + name, content)

        data = stream.getvalue()
        return data, {
            'target': target,
            'version': '21.99.30',
            'size': len(data),
            'sha256': hashlib.sha256(data).hexdigest(),
        }

    def test_ng_without_storage_accepted(self):
        data, package = self._package(
            'Amlogic-ng.arm', include_storage=False
        )
        s.validate_zip(data, package)

    def test_ne_requires_storage(self):
        data, package = self._package(
            'Amlogic-ne.aarch64', include_storage=False
        )
        with self.assertRaisesRegex(
            s.SettingsUpdateError, 'INVALID_ZIP'
        ):
            s.validate_zip(data, package)

        data, package = self._package(
            'Amlogic-ne.aarch64', include_storage=True
        )
        s.validate_zip(data, package)
