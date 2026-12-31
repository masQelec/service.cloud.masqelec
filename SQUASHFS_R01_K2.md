# R01-K2-A — session-bound admission and mount proof (runtime HOLD)

Parent 97c0ade4db2dd38dc761fd6808d76e45766f3ec1. K1 Ubuntu PASS
(49 tests, 512 MiB warm preload 1.52 s, no residual lab lease/mount).

Changes:
- Internal bound descriptor uses the existing native Selection and request
  identity. Requires trusted exact descriptor digest, native sidecar digest
  and generation. A different signed profile still needs explicit pin.
- Authenticate once; immutable canonical body and session identity carried
  to the existing durable cache reservation. Caller provides the live
  NativeOwner guard and trusted roots. No new cache or service.
- Distinct dm-verity SquashFS mount proof and exact RO gamedata/embedded
  bindings in one game namespace lane. Reject aliases, replacements,
  overmounts and nested mounts; unchanged FUSE proof.
- Shared preload helper invokes owner and volume guards, verified read and
  progress; cancellation or failed guard prevents readiness. Existing
  privileged laboratory exercises the same helper.
- Seven new tests, including actual ephemeral descriptor and sidecar
  signatures, stale profile, wrong target, session replacement, tamper,
  reservation reuse, prefetch guard and mount proof. 77 targeted tests PASS
  including 21 existing native-owner regressions. Synthetic mount proof is
  not physical namespace qualification.

## Ubuntu
```bash
cd "$HOME/GitHub/service.cloud.masqelec"
git pull --ff-only origin 21
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_session test_gaming_squashfs_volume test_gaming_squashfs_adaptive test_gaming_squashfs_verity test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance test_r26_native_owner
```

No new IPC operations are advertised. K2-A is an internal foundation:
worker ownership/ready progress, negotiated protocol and dispatch, live
multimedia observer, platform tools and historical cleanup must still be
integrated into existing backend. No production, EmuELEC, Manager or
catalogue changes; no device activation.
