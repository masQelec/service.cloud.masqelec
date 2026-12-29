import tempfile
import unittest
from pathlib import Path
from gaming_import import plan

class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.source=Path(self.tmp.name)/'source'; self.source.mkdir()
        self.mount=Path(self.tmp.name)/'mount'; self.mount.mkdir()
    def test_new_platform(self):
        p=self.source/'ps2'; p.mkdir(); (p/'Game.chd').write_bytes(b'rom')
        r=plan(self.source,self.mount); self.assertEqual(r['files'][0]['state'],'NEW'); self.assertFalse(r['transfer_authorized'])
    def test_conflict_and_duplicate(self):
        p=self.source/'Game.gba'; p.write_bytes(b'rom'); d=self.mount/'roms/gba'; d.mkdir(parents=True); q=d/p.name; q.write_bytes(b'rom')
        self.assertEqual(plan(self.source,self.mount,'gba')['files'][0]['state'],'IDENTICAL')
        q.write_bytes(b'other'); self.assertEqual(plan(self.source,self.mount,'gba')['files'][0]['state'],'CONFLICT')
    def test_flat_requires_platform(self):
        (self.source/'Game.iso').write_bytes(b'rom')
        with self.assertRaises(ValueError): plan(self.source,self.mount)
    def test_dependencies(self):
        (self.source/'Game.cue').write_bytes(b'cue')
        self.assertEqual(plan(self.source,self.mount,'psx')['files'][0]['state'],'REVIEW_DEPENDENCIES')
    def test_symlink(self):
        (self.source/'link').symlink_to(self.mount)
        with self.assertRaises(ValueError): plan(self.source,self.mount,'gba')
if __name__=='__main__': unittest.main()
