# Cloud masQelec 2.3.43 RC8

## Backend

- Persistent systemd backend independent of Kodi.
- Stable source revision detection every 60 seconds in NORMAL mode.
- Two consecutive changed source observations before reload.
- Reload deferred during gaming, maintenance and active IPC requests.
- IPC admission retained through response transmission.
- Shutdown guard retained until IPC and maintenance workers close.
- Controlled exit status 75 using existing Restart=on-failure.
- No additional daemon or systemd unit changes.

## GamingCloud

- Same-boot multimedia pins retained conservatively.
- Transactional navigation catalogue activation and recovery.
- Private authenticated inventory mapping for editorial producers.
- Literal percent characters supported in resource paths.
- Percent-encoded octets remain rejected.
- Existing Gaming IPC contracts preserved.
- No artificial aggregate disk-space quota.

## Validation

- Differential regression against RC7: zero introduced failures.
- 553 inherited failures remain documented technical debt.
- Firmware source and distributed resource contents unchanged.
- Targeted reload regression: 13 modules passed.
- Final concurrency regression: 4 tests passed.
- Python source AST validation passed.

## Qualification limits

- Physical MASTER NG validation remains pending.
- Automatic reload through real systemd remains pending.
- Two stable observations do not constitute an atomic Kodi
  installation-completion guarantee.
- Catalogue completeness of 2685 games remains pending.
- No general client rollout authorized by this candidate.
