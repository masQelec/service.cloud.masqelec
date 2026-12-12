# Cloud masQelec 2.3.36 — R37–R39 checkpoint

Date: 2026-12-12
Branch: 21
Previous checkpoint: 910537f807c9783f5fd6f4e2c795cc08db1de6f7

## Status

Development checkpoint only.
Not authorized for distribution.

## Implemented

- Durable legacy normalization and canonical configuration recovery.
- Persistent normalization phases and archive receipt.
- Common cooperative writer fence.
- Storage startup retry after writer contention.
- Early boot and periodic worker coordination.
- Serialized native rclone transfers.
- Bounded selected-file copy and process cleanup.
- Native process inventory, PID and cgroup verification.
- Effective systemd ExecStart verification.
- Normalization recovery routing.
- Kodi and Tvheadend activity guards.
- Legacy mount topology verification.
- Automatic normalization scheduler with independent release gate.

## Software evidence

- R39-F2: 2997 unittest tests passed.
- Failures: 0.
- Errors: 0.
- Full suite duration: 253.450 seconds.
- R32 additional regressions: 132 passed.
- Report retry regression corrected in the test fixture.
- Original report retry and alert assertions preserved.
- No physical device mutations performed by this validation.

## Release gate

RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED = False

Automatic normalization remains disabled pending physical acceptance.

## Known limitations and release blockers

1. A verified legacy rollback retaining its private recovery
   configuration can block ordinary maintenance while automatic
   normalization is disabled.

2. Native writer inventory is observational. Persistent exclusion
   of competing systemd starts has not yet been established.

3. NG and NE effective ExecStart output and mount source strings
   require physical verification.

4. Structural mount health does not prove remote media readability.

5. Interrupted normalization and cold-boot recovery require
   physical acceptance.

6. Serialized long transfers can defer other storage workers.
   Consumer retry and fairness still require validation.

7. PVR reconnection requires physical acceptance without restarting
   Kodi or unnecessarily interrupting Tvheadend.

8. Firmware runtime and MASTER/CLIENT compatibility remain pending.

## Distribution restrictions

- No distribution ZIP.
- No release or tag.
- No automatic update publication.
- No deployment to physical clients.
- No change to firmware runtime policy.

## Next stages

R40: PVR reconnection acceptance.
R41: MASTER/CLIENT and NG/NE physical acceptance.
R42: Firmware runtime acceptance.
R43: Final distribution approval after all blockers are resolved.
