# Cloud 2.3.43 RC7

## Base

RC6: dbd137f9e3afae27576202dec1a0d7066e781e76

## Changes

- Autonomous catalogue scheduler correction.
- Legacy editorial refresh removed from the normal scheduler.
- Navigation v1 remains the authoritative Gaming catalogue.
- C13 schema 2 remains the editorial integration contract.
- Persistent content-addressed image storage.
- No accumulated artificial disk quota.
- Bounded individual document and media reads.
- Persistent media integrity receipts.
- Transactional catalogue activation and recovery.
- Persistent media pins with boot and process identity.
- Offline pin reconciliation.
- Native gaming-media-ro/1 IPC: pin and release.
- Existing Gaming IPC contracts preserved.
- No automatic image garbage collection in RC7.

## Media contract

Canonical storage:

/storage/.kodi/userdata/addon_data/service.cloud.masqelec/gaming-navigation-v1/images/

Sandbox destination:

/run/masqelec-retro-media

Objects: image-<sha256>

The consumer must use a read-only bind and acquire a pin
before exposing the authenticated generation to the frontend.

Pin request:
version, operation, session, generation, boot_id, pid, starttime.

Release request:
version, operation, session, pin_id, boot_id, pid, starttime.

The native Unix socket authenticates the root peer and checks
the supplied PID against its actual peer credentials.

## Regression evidence

Grouped regression: 339 tests.
Passed: 336.
Failed: 2.
Skipped: 1.

Both failures reproduced independently on the unmodified RC6
baseline using git archive.

Affected legacy schema 1 tests:

- test_exporter_real_completion_and_incremental_consumer
- test_invalid_export_keeps_marker_and_missing_reused_image_blocks_publish

These are pre-existing failures, not demonstrated RC7 regressions.
Tests remain present. Legacy schema 1 is not the target editorial
publication workflow.

## Pending physical acceptance

- MASTER NG installation.
- Actual Unix socket pin and release.
- Read-only media bind inside EmuELEC.
- Image decoding without duplicated payload storage.
- Backend restart and offline operation.
- Catalogue refresh for the new 5 TiB GamingCloud.
- Authenticated inventory mapping for RetroBat.
- C13 schema 2 editorial import.
- Real RAM and latency measurements.
- CLIENT and NE acceptance.

No physical acceptance is claimed by this document.
