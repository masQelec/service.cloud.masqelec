# R01-O12-E6 — consolidated offline candidate
Base: 1b9fac24e64b105968c157900dfa309bbf4830a0 (Manager A4, branch 21).
E5 remains closed. No revision 18 publication, signing, rebuild, production
credentials, EmuELEC/Skyscraper changes, service restart or live configuration.

## Delivered
- Cloud and Manager share the exact A4 wire validator. Legacy envelope and ACK
  remain unchanged. Cloud verifies the committed parent, builds and validates a
  separate HMAC sidecar, persists it in a bounded private outbox with exact
  no-overwrite replay and recoverable pending prefixes. Parent/sidecar/ACK
  association verified independently at both ends. Producer never opens a
  socket in the runtime path.
- Existing runtime admits E6 sampling only with a separate canonical private
  opt-in (boot, descriptor, single-use nonce, scenario, resources, interface)
  and existing O12 export opt-in. Baseline uses common minimal O12 scheduler
  telemetry and device samples, no B2 ftrace; instrumented mode additionally
  requires the matching existing B2 marker. A nonce can be claimed once;
  failed/missing marker leaves the existing runtime behavior unchanged.
  CPU and network-interface counters are sampled read-only, at roughly 1s
  cadence, with resets detected and actual covered intervals. No active probe.
  O12 B2 foreground-context LOOP observations become a partial image-demand
  map, split on signed block boundaries. Never relabel TCP as rclone useful
  bytes or LOOP as complete logical game reads. Unknowns stay null.
  Bound 900s/901 samples, 16384 demand rows and 2 MiB sidecar; unverified
  or unavailable samples and quota omissions remain partial. If the parent
  exceeds the wire duration, retain the legacy parent and HOLD sidecar.
- One-shot separate SSH command is implemented but default-off. Existing
  LAN receiver validates configured peer/local physical route before the new
  command; canonical private receiver gate explicitly pins receiver, host,
  source. Legacy command remains unchanged. Sender requires canonical private
  gate binding current boot, parent, extension SHA256, exact identity file,
  pinned known_hosts, receiver and direct interface; legacy ACK must already
  exist and verify. No timer, no automatic delivery, no gate created here.
  Separate ACK persisted; exact retry, no resend after verified receipt.
- Manager P1–P7/R08 evaluation and optimization remain conservative and
  unchanged. NG/NE isolated. No profiles signed/published by candidate.

## Non-negotiable remaining capability gate
Existing B2 instrumentation lacks comprehensive logical-read attribution
(including cache/mmap/threads), per-image Rclone useful payload counters,
exact cache hit/miss and reliable game startup/transition markers, raw event
retention, independent service/playback and save-integrity observation.
Device RX/TX is NOT game traffic. CPU samples are not end-to-end certified
measurement of instrumentation overhead. O12 reports remain PARTIAL. The
E6 producer explicitly emits PARTIAL/ABORTED, so Manager's strict evaluator
must not promote them. No change to its quality requirements or invented
coverage. Raw artifact transfer remains HOLD. These are source/physical
capability gaps, not just missing user acceptance. A read-only preflight
collects device support and protected-service/mount snapshots; it does not
prove coexistence or qualify a profile. No physical pilot yet.

## One grouped offline validation on Ubuntu
Use original fixture archive pinned by SHA256; run from detached checkout
of this candidate (never switch the active Manager workspace).
    bash tools/r01_o12_e6_candidate_validate.sh /absolute/path/R01-O12-E6-A3-contract-fixtures.zip
The script performs producer/actual Manager consumer/ACK/persistence/retry,
real Recorder+B2 parser with synthetic kernel data, negative/legacy/NG/NE
tests and SquashFS runtime/foundation/session/volume regressions. Temporary
private laboratory directories only. No live state or network.
Use read-only staged addon preflight on MASTER via
    PYTHONPATH=/path/to/staged/service.cloud.masqelec python3 /path/to/staged/service.cloud.masqelec/tools/gaming_port_calibration_preflight.py --profile /storage/.kodi/userdata/addon_data/service.cloud.masqelec --host 192.168.1.114 --source 192.168.1.102 --interface eth0
Preflight does not create authorization or capture markers, nor open SSH.
Use known current LAN IPs, not hardcoded runtime state.

## E6-B/C/D/E/F physical protocol — execution HOLD
Independently verify signed, existing Galaxy descriptor and image/tree using
existing gaming_squashfs_master check, and current boot, role, runtime, mounts,
private storage, save location, service PIDs/restarts, no active reservation
or owned orphan; approved candidate installed only under separate authority.
Compare three matched runs in each COLD/WARM x BASELINE/INSTRUMENTED cell
using identical signed profile, workload/checkpoints, conditions and cache
basis. Cold requires isolated port cache or proven initially empty; never
drop kernel cache or evict shared multimedia. Unknown cold/warm is HOLD.
Same minimal measurement path in baseline/instrumented; provisional +3 CPU
percentage points/+5% startup overhead, zero media/Tvheadend/save regression.
Record actual per-port useful read and remote bytes only from accredited
source; missing => unknown and conservative fallback. Measure actual playback
and saved data independently; a service PID snapshot is insufficient.
Existing O12 trace instance only, no global changes. Abort capture on overflow,
unsafe limits or identity loss; existing runtime owns game, mounts and
cleanup. Never unmount or restart a protected service to force a result.
No capture/transport gate creation procedure is authorized until the missing
source attribution and physical protocol are qualified. E6-D: parent first,
separate sidecar ACK, exact replay, ledger integrity. E6-E: draft only,
signed context rechecked, no NG->NE inference. E6-F: separate operator-approved
optimized comparison, no publish; rollback to unchanged signed profile.

## Offline validation result
At the pinned A4 source snapshot plus this candidate, Linux x86_64,
Python 3.12.16/OpenSSL 3.5.10: consolidated script ran 187 tests, zero
failures/errors/skips. Original A3 fixture archive SHA256
f395e0eb02ec3c731b2b7a5d20ff84088f604bd232ecfb5b4eca0d9198bead27.
Source files fetched by exact GitHub revision (direct git checkout was not
available in this lab); targeted suite, not a complete repository test run.
No real SSH exchange or physical capture performed.
One intermediate repetition had an intermittent existing asynchronous runtime
lifecycle test (prepare returned BLOCKED); isolated rerun and subsequent full
187-test run passed. Root cause not certified; physical/production HOLD.
