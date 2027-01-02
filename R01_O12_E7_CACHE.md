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
