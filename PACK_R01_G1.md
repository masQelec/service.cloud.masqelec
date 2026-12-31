# PACK-R01-G1 — experimental runtime (MASTER NG only)

Base: branch 21, 03db0e69f735993e3c022a6fff6a6ed4753eb3b8 (includes Manager GM-R04-C).
The F2 physical local PACK result was slow despite a confirmed local marker; the
USB engine was smooth. G1 is a hypothesis test, not a physical performance pass.

## Changes
- PACK only: keep the exact signed file hash before any byte is returned;
  subsequent reads use the same authenticated index and SHA256-verified blocks.
  Remove the redundant anonymous whole-file copy/LRU. No kernel data cache,
  direct I/O and metadata-only readiness remain unchanged.
- Journals (GAME, session, retirement, quiesce, pinned generation/native identity,
  phase and lease) are still checked synchronously on request boundaries,
  including cache hits and the final reply check.
- Expensive route/mount receipt proof: first synchronous proof, then independent
  250 ms supervisor. A failed or >1 s old proof is sticky and fails closed.
  Consequently a transport-only change during a wholly cached read is discovered
  by the supervisor within the bounded proof window, not synchronously on each
  cached byte. New range I/O still uses the original full proof before and after;
  mount/source identity and cryptographic verification remain mandatory.
- Local descriptor lazily opened after RUNNING and checked against its pathname;
  remote descriptor uses existing safe openat remote_stream, validates mount ID
  and identity before/after pread; path identity is freshly checked on each range.
  Two parallel preads maximum; partial reads handled without serving truncation.
- Retain 128 MiB verified RAM cache, 512 MiB persistent block cache for remote,
  adaptive 4–32 MiB requests and existing free-space headroom, with O(1) LRU
  byte accounting. No additional cache service or changes to catalogue/IPC.
- Bounded initial traces and 5-second aggregate metrics during projection:
  MQPACK_MODE, MQPACK_G1, MQPACK_G1_LIVE, MQPACK_FUSE_METRICS,
  MQPACK_G1_METRICS, MQPACK_METRICS. Timings are nanoseconds. Local reads were
  historically labeled remote_ranges/remote_bytes; mode disambiguates.

## Reproduction
Use the existing Ubuntu venv and source branch, run tools/benchmark_pack_g1.py
with PYTHONPATH=service.cloud.masqelec:tools:tests. The benchmark simulates a
2 ms transport proof; it is not OneDrive or a kernel FUSE benchmark.
Run test_pack_g1 plus F2, native, mixed/IPC, ordinary projection/download and
Manager regressions. Real FUSE requires /dev/fuse and appropriate permission;
run test_pack_g1.PhysicalPack in the same root lab environment as F2.

The existing boot-bound F2 marker is still used. No new pilot is enabled by
installing G1. Local pack and index remain in the existing private directory;
no need to retransmit them. Do not remove active journals or mount by hand.
Exit EmuELEC to Kodi before installing the ZIP. Check no GAME and no projection,
then install with Kodi and wait for controlled backend reload. Test local first,
then remote only after local passes. Keep F2 ZIP for rollback; catalogue rev17
is not changed; never downgrade to a rev17-incompatible Cloud.
No NE physical validation, no client rollout, no production distribution.
