# R01-O12-E7: simpler profiles and local cache candidate

Base 0910530709e319d842f1f6ea16f24a119f11d425. No new signed descriptor format.
Manager owns the three existing strategies and per-target signed profiles; Cloud
does not invent priorities, override signed values or require calibration.
Advanced diagnostics stay opt-in. NG and NE share policy code but existing
platform gates are unchanged: NE runtime remains unqualified.

## Local cache
Only slot3's dedicated VFS tree is affected. rclone owns automatic LRU eviction
and protects its opened objects. Default auto budget is half of filesystem total,
capped at 64 GiB and constrained by reserve. Manual 1–64 GiB, reserve 2–8 GiB
(default 2). Max-age is 876000h (100 years): practical no expiration, NOT a
literal disable flag; host rclone 1.60 rejects 'off'. Confirm both target builds.
The GUI edits settings and shows allocated cache data and free disk; next slot3
mount applies changes. A mounted process with differing flags blocks preparation;
no implicit restart. Policy is pinned in the reservation state; old state uses
legacy 6G/4G/720h so recovery remains compatible. Background stops speculative
reads within 128 MiB of the reserve, existing integrity/free-space guards remain.
The rclone limit is soft, not an instantaneous disk quota. Existing full-image
admission remains deliberately conservative: when rclone has not yet freed
enough space it may return USB_REQUIRED even if old inactive cache could be
reclaimed. Do not count sparse files as guaranteed reclaimable bytes.
Manual reset needs explicit confirmation, negative game/mount proof and the
existing slot3 lifetime lock; it atomically retires the whole dedicated cache
directory and deletes only that retired tree. No multimedia, saves or remote
content. Interrupted deletion may leave a retired directory for manual recovery.
Per-game manual eviction and automatic pre-launch reclamation under that edge
case remain pending; no parallel online cleaner has been introduced.

## Validation / rollback
Run tools/r01_o12_e7_validate.sh with original A3 fixtures. No device operations.
Physical test: record mount/service/save state, audit target rclone flag support,
stage signed Galaxy 1 GiB profile only with explicit operator approval, verify
cold/warm and second port under disk pressure, cache LRU and active-open file
protection. NE requires independent qualification. Do not deploy from this lab.
Rollback only after normal game teardown and absence proof: restore previous addon
source/settings and original signed descriptor using existing backup workflow;
keep existing cache and evidence. Do not downgrade while a new reservation exists.
No publication, production profile replacement, HMAC regeneration or transport.

## E7-FIX1 — coordinated offline reclamation
- Explicit 0600 XML fixture; insecure 0664 still rejected.
- Shared MASTER/CLIENT cache maintenance and Kodi display/cleanup for each
  technical port path (all cached image revisions) or the entire local cache.
  Requests persist; execution is deferred until normal Kodi, retired/no
  session, no projection/loop/lease and slot3 unmounted. Never delete saves,
  installations, BIOS, remote files or multimedia.
- Existing slot3 worker checks the authenticated, generation-bound local
  descriptor and free-space/budget before the next gaming session. When
  enough clean inactive cached images can be reclaimed, only managed GamingCloud
  units are stopped; the ordinary start path holds the lifetime lock,
  rechecks the session fence and performs oldest-first cleanup before rclone
  exec. Unknown/dirty metadata is not eligible. Selected image is excluded.
  Space is rechecked after each deletion; runtime admission still verifies
  real free bytes, with no sparse-file credit. No second online cleaner.
- Pair deletion uses durable intent and independent directory fsyncs; a
  restart completes the remaining unlink before opening VFS. Full reset's
  already-retired directory is likewise recovered under the same fences.
  A blocked operation retains its intent for retry; no automatic deletion
  outside the dedicated directory.
- Scope: current runtime still authorizes a single signed pilot descriptor;
  refresh of a different descriptor and storage pressure while already
  browsing may require returning to Kodi for the next maintenance cycle
  (nominal 300 s). NG MASTER/CLIENT can use the same explicit local signed pilot; no implicit
  activation. NE remains subject to existing unqualified runtime gate. Shared
  cache policy does not grant NE execution or extrapolate target profiles.
- Rollback: with Kodi safe, finish pending cleanup under FIX1, verify absence
  of cleanup intent/retired cache, then restore prior addon code/settings;
  no rollback of saves/catalogue/ledger. Cache already evicted is disposable
  and will be fetched again. Do not downgrade against an active reservation.
