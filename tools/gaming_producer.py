"""Ubuntu inventory delta and editorial planner handoff; no remote writes."""
import argparse
import json
from pathlib import Path
import os
import tempfile
from lib import gaming_navigation as nav, gaming_catalog as c
from gaming_ubuntu_stage import GitBaseline, validate_baseline, ordinary_index


def reconcile(previous, resolver, live):
    old = previous['games']
    new = live['games']
    added = sorted(new.keys() - old.keys())
    missing = sorted(old.keys() - new.keys())
    changed, unchanged = [], []
    for gid in sorted(old.keys() & new.keys()):
        row = new[gid]
        if row['relative_path'] != resolver['paths'][gid]:
            raise ValueError('Identity path mismatch')
        if row['resource_revision'] != old[gid]['resource_revision']:
            changed.append(gid)
        else:
            unchanged.append(gid)
            for field in ('title', 'description', 'images'):
                row[field] = old[gid][field]
            row.update(nav.editorial_fields(old[gid]))
    return dict(added=added, missing=missing, changed=changed, unchanged=unchanged)


def scan(mount):
    if not mount.is_mount():
        raise ValueError('GamingCloud mount required')
    versions = {}
    result = nav.index(nav.walk_slot(mount, versions=versions), versions=versions, resolver=True)
    if not mount.is_mount():
        raise ValueError('GamingCloud mount lost')
    return result


def prepare(baseline, public, mount):
    manifest, old, resolver = validate_baseline(baseline, public)
    live = scan(mount)
    delta = reconcile(ordinary_index(old), resolver, live)
    observed = scan(mount)
    def identity(data):
        return {gid: (row['relative_path'], row['resource_revision']) for gid, row in data['games'].items()}
    if identity(live) != identity(observed):
        raise ValueError('Inventory changed during scan')
    indexed, _ = nav.split_index(live)
    raw = c.encode(indexed)
    nav.validate_index(raw)
    generation = c.digest(raw)
    mapping = {'library': nav.LIBRARY, 'generation': generation, 'games': {
        row['relative_path']: {'gc_id': gid, 'resource_revision': row['resource_revision']}
        for gid, row in live['games'].items()}}
    report = {'baseline': manifest['generation'], 'candidate': generation,
              'counts': {key: len(value) for key, value in delta.items()},
              'delta': delta, 'publication_blocked': True,
              'missing_requires_confirmation': bool(delta['missing'])}
    return mapping, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('dist', 'public-key', 'mount', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--ref', required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    for root in (args.mount.resolve(), args.dist.resolve()):
        if output == root or root in output.parents:
            raise ValueError('Output must be outside source trees')
    mapping, report = prepare(GitBaseline(args.dist, args.ref), args.public_key.read_bytes(), args.mount)
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, value in [('mapping.json', mapping), ('report.json', report)]:
        with tempfile.NamedTemporaryFile(dir=output, delete=False) as handle:
            handle.write(c.encode(value)); handle.flush(); os.fsync(handle.fileno())
        os.replace(handle.name, output / name)
    print(json.dumps(report['counts'], sort_keys=True))
    print('PUBLICATION=DISABLED')


if __name__ == '__main__':
    main()
