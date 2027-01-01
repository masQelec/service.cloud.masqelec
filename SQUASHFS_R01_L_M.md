# SquashFS R01-L / R01-M — persistent cache admission and retirement of MQPACK

Parent: ff5bda7fae2eb325db89a1d97340625c28045afc (branch 21).
K2-B–K6 Ubuntu operator validation PASS: 512 MiB verified warm preload
1.47 s, cleanup and reservation release PASS, 604 MiB allocated persistent
cache, permanent GamingCloud service active. Earlier measured cold 48.45 s
and warm 1.72 s. Not NG/NE physical measurements.

## R01-L: cache lifecycle
- Preserve the dedicated rclone VFS full sparse persistent cache. Its target
  is 6 GiB; the storage floor is at least 4 GiB plus the local verity tree.
  Admission reserves the whole image conservatively, without counting
  sparse allocation as authenticated coverage. These are policy targets,
  not a partition, disk quota or guaranteed preallocation.
- The pilot validates the existing owned slot3 process/arguments, including
  `--vfs-cache-max-age=720h` and `--vfs-cache-poll-interval=10s`,
  in addition to the signed profile and prior VFS settings.
- Over-budget authenticated images terminate before starting a projection.
  If physical free space is insufficient, under exclusive cache lock,
  wait at most 12 s for rclone's own cleaner, checking session/mount/online,
  media idle and cancellation before each wait and before admission.
  Recheck kernel absence and available space before durable lease creation.
  The cleaner is not commanded to delete particular games and may choose
  not to reclaim enough space. No manual VFS file/range-metadata deletion,
  forced eviction, unmount or slot3 restart. Existing active/recovery
  ownership is never replaced.
- If the admission still fails, return terminal CANCELLED with
  USB_REQUIRED via existing gaming-mixed/1 status. The UI should explain
  that the game needs installation on USB; it may offer the existing
  installation flow. No automatic copy or downgrade. EmuELEC retains
  responsibility for that UI and installation. No IPC schema change.
- Media/cancellation/recovery checks remain in force; session-owned
  dm-verity and SquashFS teardown is unchanged.

## R01-M: simplify the native runtime
- Remove the MQPACK experimental dispatch, memory override, cache/fence
  instantiation and special FUSE cache choice from the normal runtime.
  Old native-pack-pilot-v1 markers are inert. Existing ordinary native-tree
  still authenticates individual resources and retains its prior direct-I/O
  behavior; it is not the selected format for new native cloud ports.
  Optional native-tree diagnostics now use NATIVE_TREE_TRACE.
- Keep historical MQPACK laboratory tools/tests and existing local/remote
  artifacts for reproducibility. No migration or removal of user data.
- SquashFS stays the target for ports, with the signed initial ranges,
  progressive adaptive fill, mount proof, integrity and replay/recovery
  described in SQUASHFS_R01_K6.md. Ordinary ROMs, USB and LOCAL are unchanged.

## Validation
Development test run: 174 executed, 19 skipped, 155 passed, zero failures.
Includes new tests for cleaner wait, bounded refusal, media/cancellation
fence, residual lease, final free-space race, early oversized refusal
through framed IPC and obsolete PACK marker. Physical FUSE/kernel tests
skipped where unavailable. No claim of physical cache eviction, measured
NG performance, or general regression qualification.

Ubuntu source validation only (no sudo or real service changes):
```bash
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest test_gaming_squashfs_runtime test_gaming_squashfs_session \
  test_gaming_squashfs_volume test_gaming_squashfs_adaptive \
  test_gaming_squashfs_verity test_gaming_squashfs_foundation \
  test_gaming_cache_inventory test_r32_cloud_performance \
  test_r26_native_owner test_r26_native_activation test_r26_native_attach \
  test_r26_native_protocol test_gaming_ipc test_gaming_historical_recovery \
  test_gaming_projection test_gaming_projection_ready \
  test_gaming_transport_retirement test_pack_f2_core test_pack_f2_integration \
  test_pack_g1 test_pack_r02_cache test_gaming_pack_lab
```

Source only; no addon packaging/publication, no other repo edits, no
catalogue changes. MASTER NG physical, NE physical, general regression
and production remain HOLD.
