#!/usr/bin/env python3
"""Lab only: synthetic signed catalogue, local files, no network/device access."""
import os, time, statistics, tempfile
from pathlib import Path
from unittest.mock import patch
from lib import gaming_navigation as nav, gaming_catalog as c, gaming_media_store as media
from lib.gaming_snapshot_cache import SnapshotCache, using
from lib.rclone_two_mount_journal import _replace_private
import test_gaming_navigation as fixture
t=fixture.NavigationTests('test_inventory_contains_all_platforms_without_payloads_or_personal_data')
t.setUp()
try:
    paths=[f'roms/gba/Game{i:04}.gba' for i in range(3490)]
    annotations={}
    for i, path in enumerate(paths):
        entries={}
        for label in ('cover','logo','screenshot'):
            raw=b'\x89PNG\r\n\x1a\n'+f'{path}:{label}'.encode()
            d={'sha256':c.digest(raw),'bytes':len(raw),'type':'image/png'}
            entries[label]=d
        annotations[path]={'media':entries}
    data=t.inventory(paths,annotations)
    indexed,resolver_paths=nav.split_index(data)
    raw=c.encode(indexed)
    m={'schema':nav.VERSION,'library':nav.LIBRARY,'generation':c.digest(raw),'revision':1,'bytes':len(raw)}
    resolver=nav.resolver_object(m,resolver_paths)
    binding=nav.sign_binding(m,resolver,t.master.directory)
    t.master.activate(m,indexed,resolver,binding)
    root=t.master.image_root()
    items=media.descriptors(indexed)
    receipt={}
    for path in paths:
        for label,d in annotations[path]['media'].items():
            f=media.object_path(root,d['sha256'])
            f.write_bytes(b'\x89PNG\r\n\x1a\n'+f'{path}:{label}'.encode())
            f.chmod(0o644)
            receipt[d['sha256']]=media.identity(f,d)
    _replace_private(t.master.media_receipt_path(indexed), c.encode(receipt))
    key=t.master.directory/'navigation-public.pem'; key.write_bytes(nav.navigation_key());key.chmod(0o600)
    def bench(fn):
        samples=[]
        for i in range(5):
            s=time.monotonic(); fn(); samples.append((time.monotonic()-s)*1000)
        return round(statistics.median(samples),3)
    def old():
        view=t.master._read_uncached()
        rec=c.decode(media.read_private_document(t.master.media_receipt_path(view['index']),2*nav.LIMIT))
        for digest, im in media.descriptors(view['index']).items():
            assert rec[digest]==media.identity(media.object_path(root,digest),im)
    with patch.object(nav,'PROFILE',t.master.root):
        cache=SnapshotCache()
        with using(cache):
            view=t.master.read(); assert t.master.media_ready_view(view)
            print('GAMES',len(indexed['games']),'IMAGES',len(items))
            print('COLD_AUTH_MS',bench(t.master._read_uncached))
            print('HOT_STATUS_MS',bench(lambda: nav.handle_request({'operation':'status'})))
            print('HOT_UNCHANGED_MS',bench(lambda: nav.handle_request({'operation':'view','generation':m['generation']})))
            print('OLD_PIN_PATH_MS',bench(old))
            print('NEW_PIN_PATH_MS',bench(lambda: t.master.media_ready_view(t.master.read())))
finally:
    t.doCleanups()
