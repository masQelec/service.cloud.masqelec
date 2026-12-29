import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'service.cloud.masqelec'), str(ROOT/'tools')]
from gaming_producer import reconcile
from lib import gaming_navigation as nav

class InventoryDelta(unittest.TestCase):
    def test_delta_and_metadata(self):
        paths = ['roms/ps2/a.chd','roms/nes/b.nes','roms/nes/c.nes']
        old = nav.index(paths, versions=dict.fromkeys(paths,'a'*64), resolver=True)
        gid = nav.game_id(paths[0]); old['games'][gid]['title'] = 'Editorial title'
        resolver = {'paths': {k:v['relative_path'] for k,v in old['games'].items()}}
        newpaths = paths[:2]+['roms/newplatform/d.iso']
        live = nav.index(newpaths, versions={newpaths[0]:'a'*64,newpaths[1]:'b'*64,newpaths[2]:'a'*64}, resolver=True)
        delta = reconcile(old,resolver,live)
        self.assertEqual({k:len(v) for k,v in delta.items()},dict(added=1,missing=1,changed=1,unchanged=1))
        self.assertEqual(live['games'][gid]['title'],'Editorial title')
        self.assertIn(nav.game_id(newpaths[2]),delta['added'])
    def test_path_mismatch(self):
        p='roms/nes/a.nes'; old=nav.index([p],versions={p:'a'*64},resolver=True)
        with self.assertRaises(ValueError):
            reconcile(old,{'paths':{nav.game_id(p):'roms/nes/b.nes'}},old)

if __name__ == '__main__': unittest.main()
