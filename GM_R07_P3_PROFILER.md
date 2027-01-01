# GM-R07-P3 — deterministic profile drafts

Baseline P2 `0fa6ccbda66882dacbb6a4dbe2ffa38a0ac9d257`, containing Cloud
O12-A/B `5a2f20a1cee80f9e64afe120d8dc767d4713b21d`.

## Contract and safety

- Recompute the P2 map from the local immutable bundle; bind inventory, port,
  engine, image, tree and verity root. No externally supplied map accepted by
  the CLI. Keep identity, 4 MiB blocks, V2 domain and geometry unchanged.
- Create separate full-preload profiles for each declared NG/NE target,
  validated with existing `sq.validate` and `dv.plan`. Reference 100 Mbps
  configurable, not measured capacity. No hardware grant or admission claim.
- Produce separate, explicitly ineligible experimental progressive configs
  when startup name hints and common metadata cover a proper subset of the
  image and fit the signed 4096-priority limit. Metadata first, startup
  candidates next, deduplicate shared blocks and account for short last block.
  Media (audio/video) physical blocks are speculative background priorities;
  remaining blocks use the shared Cloud planner. No priority based on game name.
- Provisional experimental cap configurable, default 4 MiB/s and clipped to
  nominal link bytes/s. This is a conservative lab knob, not a production
  threshold or adaptation to measured WiFi/media load. No edits to Galaxy's
  existing cap or descriptor. P4 will simulate bandwidth and admission.
- O12-A/B reports are unsigned PARTIAL scheduler observations, expressly not
  foreground demand. Accept only bound diagnostic summaries (port, engine,
  revision, exact image, size, target, verity root, descriptor/generation
  identifier shape); deduplicate by report digest. No interpretation of event
  order, network or cache coverage, and no use for priority or promotion.
  This is not P5's full schema/provenance import. P5 must verify actual
  authenticated catalog/manifest/descriptor and capture provenance, and P6
  must evaluate cold foreground evidence before any strategy promotion.
- Always select PRELOAD_FULL and validated=false in the V2 descriptor draft.
  STREAM_CACHED and progressive selection remain gated. If full preload is
  infeasible, P4 will report local/USB recommendation instead of forcing
  streaming. Storage minimum excludes runtime/reserves; admission unknown.
- Profile revision independent of content, default 1 for a new draft and
  explicit CLI override for laboratory revisions. No automatic revision
  allocation against a published descriptor until P6/P7. Proposed path is
  derived locally, not proof of remote upload. Everything unsigned and
  unpublished, including experimental configs. No production key access.

## Ubuntu acceptance
```bash
bash tools/gm_r07_p3_validate.sh /absolute/private/audit
```
A new mode-0700 audit directory. Run P2 acceptance (37 tests) followed by
5 P3 tests: V2 validation, independent targets, exact block accounting,
revision invariants, evidence binding and diagnostic isolation, bad map/limits
and no-hints fallback. Generate unsigned drafts from both real synthetic
images and compare canonical bytes. Retain all reports; no active workspace,
catalogue, Galaxy, services or publication touched.
