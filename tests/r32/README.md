# Cloud 2.3.36 — R32 development candidate

**SOURCE ONLY — DO NOT BUILD OR PUBLISH THE DISTRIBUTION ZIP UNTIL VALIDATION IS COMPLETE.**

## Baseline and evidence

- Base: Cloud 2.3.35, commit be05a5c3ab1cb9d55cf4ca19135c157ef12f47d5.
- R32 archive SHA256: 8e4a7430ed20036912bc5c3c12eedbcde4075734eeb49276d352e90f6ae56008.
- All 19 changed Python files and six regression scripts are transferred byte-for-byte.
- Physical NG client: Cloud 2.3.35 with ten R19 patches; 171 installed files verified at R19-E.
- R31/R32: 126 regression cases rerun; 129 cumulative reported (including three separate R28 routing checks, not included in the six scripts).
- Real Kodi read-only API verified: 716 channels, 30 groups, single enabled PVR client.
- Kodi, Tvheadend and rclone process continuity preserved.
- The 2.3.36 combined candidate has not been installed on the physical client.
- The temporary firmware pause used on the physical client is deliberately excluded.

## Reproduce the supplied laboratory scripts

Run in an isolated compatible test environment with the addon directory on PYTHONPATH. These scripts use assertions, synthetic data and mocked adapters; do not run them against a production installation. Some existing imports require Kodi stubs on Ubuntu, and several tests expect root inside the isolated environment.

## Pending before distribution

- Real systemd normalization adapter, coordination of all canonical configuration writers, and boot/runtime normalization wiring.
- Cold boot and partial rollback recovery; verify early-boot timeout and crash windows.
- Real protected PVR reconnection and lifecycle checks.
- Full regression suite and MASTER/CLIENT, NG/NE integration.
- Firmware runtime validation.
- Separate approval and creation of the distribution ZIP and repository index.

No real OAuth credentials, runtime configuration, client database, or distribution artifacts are included.


## R36 Ubuntu validation

- Original 2.3.35 baseline: 2809 tests, zero failures.
- Initial R32 candidate: 59 unique failing identifiers.
- Corrected candidate: 2814 tests, zero failures and errors.
- Targeted suite: 107 tests passed.
- Additional R32 suite: all six scripts passed (126 cases).
- Python source compilation: 361 files.
- Tests executed in isolated Docker containers without network access,
  host storage mounts or additional Linux capabilities.

Corrections:
- Lazy creation of the legacy rollback adapter.
- Explicit transaction directory injection for isolated tests.
- Accurate Kodi addon identity and profile fixtures.
- PVR recovery priority and invalid receipt integration tests.
- Early boot recovery state fixtures and overlapping transaction checks.
- Proper cleanup of temporary PVR test resources.

This checkpoint validates automated regressions, not physical deployment.
Systemd normalization, writer coordination and hardware integration
remain pending.

SOURCE ONLY. NO DISTRIBUTION ZIP.
