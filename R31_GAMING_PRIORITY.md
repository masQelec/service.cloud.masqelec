# R31 - Gaming priority over Kodi maintenance

Status: compiled and statically verified.
Physical homologation: pending.

## Objective

EmuELEC takes priority over automatic Kodi video library
scanning and cleaning.

Maintenance cancellation must be cooperative. Active database
transactions must finish safely or roll back. Maintenance
completion must not be inferred from RPC acknowledgement.

Interrupted automatic maintenance remains pending for a
subsequent scheduler cycle.

Routine Tvheadend update notifications are suppressed.
Rollback and recovery-required notifications remain enabled.

## Source revisions

Firmware base: ef46a9a829
Firmware implementation:
2770f41172d73b57b876b660e0b4a72c9c9b51e7

Cloud implementation:
8b655a016bf6485c4bb434581d590026346beba6

Cloud base:
2dda2b126e44261c630ae7c28fea3ff6266b0a67

## Firmware patch

projects/Amlogic-ce/patches/kodi/kodi-999.45-gaming-library-priority.patch

SHA256:
01f9b2b655175530de16c963a2e80c9569f53c3541c67c714175101fbd352496

Kodi NG source:
fa0aa42033b053c09e23de1d580be3cd61ad5e86

Kodi NE source:
53eeee1f688327fe2490a88df1d76ba22a911646

Both source revisions belong to the masQelec/xbmc fork.

The official KodiELEC package recipes remain authoritative
for production firmware reconstruction.

## Native contract

VideoLibrary.MasqelecMaintenance

Cloud calls the operation with the cancel parameter.

The contract was verified in both source schemas, generated
schemas and linked binaries.

Older firmware must retain the safe compatibility fallback.

## Validation

- Cloud targeted regression: 377 tests passed.
- Patch application and replay: NG and NE passed.
- Individual C++ compilation: 16 units passed.
- Complete Kodi compilation and linking: NG and NE passed.
- Dynamic dependency names identical to original binaries.
- JSON-RPC contract present in both binaries.
- Original binaries preserved.
- Bluetooth development preserved.

Experimental unstripped Kodi NG SHA256:
a2b33b4a979e64b836c0f3c44f49091fc87760335195283f261e4d068679a34f

Experimental unstripped Kodi NE SHA256:
67a0c17ff4f7418533a6a0fbaa4b2372604f1fefff95e95dc0a114e9f5ee7f98

## Physical acceptance

1. Launch EmuELEC during automatic video library scanning.
2. Launch EmuELEC during automatic video library cleaning.
3. Verify safe cancellation and database consistency.
4. Verify deferred maintenance after returning to Kodi.
5. Verify Tvheadend service and active recordings survive.
6. Verify routine Tvheadend notifications are suppressed.
7. Verify Cloud backend and protected mounts survive.
8. Verify USB and Cloud gaming remain functional.
9. Verify recovery and older-firmware compatibility.

No production release is authorized by compilation alone.
NG and NE physical acceptance remain separate.
