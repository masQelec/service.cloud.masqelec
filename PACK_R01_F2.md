# PACK-R01-F2 — experimental transport (31 December 2026)

Base 75426a8, plus Gaming Manager R02 changes at aed7a4c. Uses the supplied
F1/F2 core snapshot. Source only; no automatic update release. No change to
catalogue revision 17, native IPC, engine, EmuELEC, PVR or mount ownership.

The existing native projection owner uses the PACK only when an exact
boot/port/revision/manifest identity has been explicitly authorized through
the root-only native-pack-pilot-v1 file in the existing quiesce directory.
The separately granted native-tree/1 MASTER NG capability is still required.
Without the marker the loose source and ordinary ROMs work as before.
Index bytes are pinned by the operator's SHA256, checked against every
entry of the authenticated signed manifest, and each 1 MiB block checked.
The signed full-file SHA256 check remains mandatory before FUSE open/read.
No new signing key, catalogue revision or general executable grant.

RAM block LRU 128 MiB (payload, not total process RSS), persistent verified
blocks globally 512 MiB in a private Cloud profile directory, exclusive
lock, atomic writes, stale temporary-file retirement, digest recheck on reads,
and 2 GiB minimum filesystem reserve plus existing policy. A separate
anonymous verified-file LRU retains the existing 512 MiB maximum. Adaptive
forward grouping 4–32 MiB; only two independent range streams for groups
>=8 MiB. File verification and FUSE requests remain serialized by the
existing adapter; no new downloader, mount or service. The experimental
projection cgroup receives a 384 MiB limit, which is not an RSS guarantee.
No speculative full-tree transfer. Local diagnostic mode uses a privately
staged pack, with RAM cache only, to avoid warming remote persistent cache.
Session and mount/route fences apply to both modes. Index parsing and mount
metadata do not read payload before attach. Disabling the marker affects
subsequent reservations, not currently running reservations.

F1 diagnostic is boot/identity opt-in, bounded at 8192 events. PACK mode
automatically enables trace. Logs distinguish fetch, first read, FUSE open,
slow FUSE read, and summary of ranges/cache on worker exit. No file contents
or credentials logged.

Limit: real SMG index has a 411760608-byte file. Cold full-file verification
can remain slow; range caching is not proof of smooth gameplay. The
existing watchdog still fails closed, not an unlimited retry. Local mode
requires a full local copy only for the explicit comparison. No production
authorization or physical NG/NE evidence in this stage. No claim of
improved cold throughput without the actual MASTER test.
