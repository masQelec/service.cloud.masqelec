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

    def test_safe_window_only_kodi_home(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        def vis(name):
            return name == 'Window.IsActive(10000)'
        with patch.dict(sys.modules,{'xbmc':SimpleNamespace(getCondVisibility=vis)}):
            self.assertTrue(s.safe_window())
        with patch.dict(sys.modules,{'xbmc':SimpleNamespace(getCondVisibility=lambda name: False)}):
            self.assertFalse(s.safe_window())
