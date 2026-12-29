# R26-N17-E — Ubuntu GamingCloud transport qualification

Source baseline: `7096cc723a73f4a87db8bc54eb3c639c5034645b`.
Only the development branch is changed; no deployment or catalogue publication.

## Important transport correction

The installed rclone 1.60.1-DEV local backend can overwrite a destination using
single-file copyto or moveto with --immutable alone. The R26-N17-D precheck
protects observed conflicts, but that flag is not an independent no-overwrite
guarantee. Add --ignore-existing to both operations and retain direct SHA-256
readback. Neither flag is a distributed atomic create-if-absent. Production
transfer remains disabled; require the exclusive Ubuntu writer and a verified
account before implementing the live importer.

## Read-only qualification

With the Cloud source and tools on PYTHONPATH:

```sh
python3 tools/gaming_remote_qualification.py preflight
```

It locates the actual same-user rclone process backing ~/GamingCloud,
requires the exact users_gaming_1: OneDrive remote and private explicit
configuration, and compares all visible resource paths and sizes in the
four Gaming roots to direct remote listings. It never outputs credentials,
account IDs, ROM paths or rclone error bodies. OAuth renewal may be performed
by rclone as part of normal read access. Local VFS dirty metadata is an
observation, not a drain proof; a matching inventory is not payload integrity
or a single-writer guarantee.

The CLI deliberately blocks different remotes, encrypted/alias configurations,
unqualified backend overrides and configurations not explicitly bound to the
live mount. If an actual installation differs, review that topology rather
than guessing credentials. No service is stopped or restarted.

## Synthetic remote test (separate explicit approval only)

Use a random fixed job ID, retain it for recovery. The probe creates at most
three synthetic 1 MiB files under one random hidden namespace at the remote
root, never in the ROM/BIOS/ports folders. The payloads are generated locally,
not obtained from real games.

```sh
JOB="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
echo "PROBE_JOB=$JOB"
python3 tools/gaming_remote_qualification.py probe-prepare \
    --job "$JOB" --authorize-synthetic-probe
# Separate invocation verifies durable stage, resumes and promotes it.
python3 tools/gaming_remote_qualification.py probe-resume \
    --job "$JOB" --authorize-synthetic-probe
```

Prepare verifies direct readback including a same-size different-content copy
collision. Resume repeats collision protection, promotes, verifies direct
readback, tests a same-size different-content move collision and verifies
both files. Cleanup deletes only generated objects with exact expected SHA-256
and removes only the empty probe directory; no recursive purge. Interrupted
runs reuse the same job ID; the local receipt stays under
~/.config/masqelec/gaming-producer/qualification. A corrupt or unexpected
object blocks cleanup for manual review. Failure is not permission to start
another probe or real import.

The probe writes only with the explicit authorization flag. It does not
grant permission to import ROMs or publish. The production importer will
remain disabled until the direct account, remote behavior, and single-writer
exclusion are accredited. To achieve exclusive Ubuntu write authority, a
read-only FUSE mount while imports use the direct backend is recommended;
a migration must be coordinated without discarding queued VFS writes.
