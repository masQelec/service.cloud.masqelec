#!/usr/bin/env python3
"""Operator-only MASTER NG pilot configuration (run on device, game stopped)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ADDON=Path('/storage/.kodi/addons/service.cloud.masqelec')
sys.path.insert(0,str(ADDON))
from lib import gaming_pack_pilot as pilot, gaming_native_provider as native, quiesce as q
from lib import gaming_navigation as nav, gaming_mixed as mixed, gaming, gaming_pack_index as index

SHA='09159cd5528ea12061e721877868eec1914bc2cc7b5b290b9ade75b6249e51f2'
PACK='78d743b6fcedf9839c9ddef4e44b0be7ff44a30cad2c3b338f9ef8fdfda097ff'
IDENTITY=dict(port_id='super-mario-galaxy',variant='RMGE01-r0-s1',
              resource_revision='6302d6ab76848111b40352672a1530a6511d5eee944dfb920b7d56c45d68d9ce',
              manifest_digest='234f2e3b1d5be009db88a303a92fca131e993e6ec7a6a4251722fa7f6831a4ff')


def safe():
    if os.geteuid()!=0 or not ADDON.is_dir():
        raise SystemExit('MASTER_ROOT_REQUIRED')
    boot=gaming.BOOT.read_text().strip()
    if not native.enabled(boot):
        raise SystemExit('NATIVE_NG_MASTER_PILOT_REQUIRED')
    game=subprocess.check_output(['systemctl','show','masqelec-retro-game.service','-p','ActiveState','--value'],text=True).strip()
    if game!='inactive' or q.read_state(q.ROOT,mixed.GAME) is not None or 'masqelec-cloud-projection-' in Path('/proc/self/mountinfo').read_text():
        raise SystemExit('STOP_GAME_AND_WAIT_FOR_NORMAL_RECOVERY')
    return boot


def install_index(path,base):
    data=Path(path).read_bytes()
    doc=index.load_index(data,SHA)
    if doc['pack_sha256']!=PACK or doc['resource_revision']!=IDENTITY['resource_revision']:
        raise SystemExit('INDEX_IDENTITY')
    fd,tmp=tempfile.mkstemp(prefix='.index-',dir=base)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,base/'index.json')
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['remote','local','loose','off'])
    parser.add_argument('--index')
    args=parser.parse_args()
    boot=safe()
    base=nav.PROFILE/pilot.PILOT_DIR
    if args.mode in ('remote','local'):
        pilot.private_dir(base)
        if args.index:
            install_index(args.index,base)
        with os.fdopen(pilot.private_file(base/'index.json'),'rb') as stream:
            doc=index.load_index(stream.read(index.INDEX_LIMIT+1),SHA)
        if doc['pack_sha256']!=PACK or doc['resource_revision']!=IDENTITY['resource_revision']:
            raise SystemExit('INDEX_IDENTITY')
        if args.mode=='local':
            with os.fdopen(pilot.private_file(base/'local.mqpack'),'rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=PACK:
                    raise SystemExit('LOCAL_PACK_HASH')
            print('LOCAL_PACK_HASH=PASS')
        q.write_state(q.ROOT,pilot.MARKER,dict(boot=boot,native=IDENTITY,mode=args.mode,
                     slug='smg',filename='galaxy.mqpack',index_sha256=SHA,pack_sha256=PACK))
    else:
        (q.ROOT/pilot.MARKER).unlink(missing_ok=True)
    if args.mode=='loose':
        q.write_state(q.ROOT,'native-trace-v1',dict(boot=boot,native=IDENTITY))
    else:
        (q.ROOT/'native-trace-v1').unlink(missing_ok=True)
    print('PACK_MODE='+args.mode+'; CATALOG_MODIFIED=NO; PRODUCTION=HOLD')


if __name__=='__main__':
    main()
