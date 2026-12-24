import unittest
import test_gaming_navigation as fixtures
from lib import gaming_navigation as nav

class NavigationReuseTests(unittest.TestCase):
    setUp = fixtures.NavigationTests.setUp
    local_images = staticmethod(fixtures.NavigationTests.local_images)
    inventory = staticmethod(fixtures.NavigationTests.inventory)

    def test_unchanged_authenticated_view_avoids_remote_objects(self):
        paths = ['roms/gba/A.gba']
        self.master.publish(self.remote, self.inventory(paths))
        m = self.master.read()['manifest']
        self.remote.reads.clear()
        self.assertEqual(self.master.publish(self.remote, self.inventory(paths), editorial_mode=True), 'UNCHANGED')
        for path in (nav.object_path(m), nav.resolver_path(m), nav.binding_path(m)):
            self.assertNotIn(path, self.remote.reads)
        self.assertIn(nav.MANIFEST, self.remote.reads)

    def test_missing_local_view_fetches_remote_objects(self):
        paths = ['roms/gba/A.gba']
        self.master.publish(self.remote, self.inventory(paths))
        m = self.master.read()['manifest']
        self.master.path.unlink()
        self.remote.reads.clear()
        self.master.publish(self.remote, self.inventory(paths), editorial_mode=True)
        for path in (nav.object_path(m), nav.resolver_path(m), nav.binding_path(m)):
            self.assertIn(path, self.remote.reads)
