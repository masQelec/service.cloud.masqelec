import unittest
from unittest.mock import patch
from lib import gaming_catalog as c, gaming_navigation as nav, gaming_media_store as media
import test_gaming_navigation as fixtures

class ReceiptReuseTests(unittest.TestCase):
    setUp = fixtures.NavigationTests.setUp
    local_images = staticmethod(fixtures.NavigationTests.local_images)
    inventory = staticmethod(fixtures.NavigationTests.inventory)

    def test_reuse_and_repair(self):
        path = 'roms/gba/A.gba'
        raw = b'\x89PNG\r\n\x1a\nFixture'
        image = {'sha256': c.digest(raw), 'bytes': len(raw), 'type': 'image/png'}
        annotations = {path: {'media': {'cover': image}}}
        self.remote.files[c.media_path(image)] = raw
        self.master.publish(self.remote, self.inventory([path], annotations))
        with patch.object(media, 'read', side_effect=AssertionError('Redundant payload read')):
            self.master.publish(self.remote, self.inventory([path, 'roms/gba/B.gba'], annotations))
        view = self.master.read()
        self.assertTrue(self.master.media_ready(view['index']))
        obj = media.object_path(self.master.image_root(), image['sha256'])
        obj.write_bytes(raw[:-1] + b'X')
        self.master.publish(self.remote, self.inventory([path, 'roms/gba/B.gba', 'roms/gba/C.gba'], annotations))
        self.assertEqual(obj.read_bytes(), raw)
        self.assertTrue(self.master.media_ready(self.master.read()['index']))
