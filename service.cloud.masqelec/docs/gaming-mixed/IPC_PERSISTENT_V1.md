# Persistent Gaming IPC — development implementation

Coordination: issue #8, proposal 7926802099, ACK 7927143966.
Base: Cloud 2.3.42 (05a32370197adf31840086e77e0e849864b6ad1b).
Target: 2.3.43. This commit is opt-in development code, not a release.

The existing Cloud daemon may be started with --gaming-ipc on canonical
KodiELEC runtime/profile paths. It opens gaming-ipc-v1.sock in its existing
/run/masqelec-cloud-quiesce directory, in addition to the health socket.
No additional service or Python process per request. Socket mode 0600,
directory 0700, root UID checked on every accepted connection. The legacy
CLI remains available. Do not select or enable the daemon on a live device
until storage ownership, systemd installation and physical tests are complete.

## Framing
AF_UNIX SOCK_STREAM; uint32 big-endian byte length followed by UTF-8 JSON.
Maximum request 16384 bytes, native request maximum 8192; control response
65536 and bulk response 33554432 bytes. Only four concurrent connections;
a separate admission lane for heavy requests, existing controller locks remain
authoritative. Idle connections expire after 60 seconds; started request
frames have a two-second total receive deadline. A client may reconnect and
renegotiate for read-only/status requests. Writes have a 30-second budget.

Request envelope: {"transport":"cloud-gaming-ipc/1","id":"1","protocol":"transport/1","request":{"operation":"capabilities"}}
Response: {"transport":"cloud-gaming-ipc/1","id":"1","response":{...}}
Transport error: {"transport":"cloud-gaming-ipc/1","id":"1","error":{"code":"..."}}

Negotiate before using gaming/1, gaming-mixed/1 or gaming-navigation/1.
Capabilities list implemented protocols, operations, limits and features.
Native protocol responses remain unchanged. The Navigation JSON adapter
accepts view, image (sha256), editorial-capabilities and resolve
(session, boot, system, game, generation).
C13 remains on its existing signed editorial inbox/ACK mechanism.

Errors NEGOTIATION_REQUIRED, PROTOCOL_UNAVAILABLE and BUSY_NOT_DISPATCHED
mean no controller operation dispatched. DISPATCH_UNCERTAIN and RESPONSE_LIMIT
must not trigger automatic mutation replay; reconcile existing boot/session/
reservation. A disconnect is not a cancellation. A malformed complete envelope
closes the connection; invalid frame lengths or incomplete frames can close
without a reply. ID is correlation only, not a deduplication token.

## Cache
Native handlers share a bounded single authenticated navigation snapshot.
Existing Store.read validation is reused on first access, then file identity
checks of view, revision floor and the authority key invalidate on replacement.
Unsigned views are not cached. If files change during verification, retry once
or reject; do not retain stale authenticated data after failure. CLI and
publication paths retain uncached verification. Existing admission, selected
resource and mount checks remain in place. No grouped launch capability yet.

Health snapshot optionally adds gaming_ipc_metrics with bounded per-operation
dispatch p50/p95/count and cache hit/miss/load totals, without paths, keys or
request bodies. Physical latency, queue timing, full systemd lifecycle and
FUSE selected-resource timing still need measurement.

## Validation
Development executor: 12 transport tests, 6 snapshot-cache tests, 4 adapter
tests (CLI response parity with controlled inputs), 12 existing navigation
tests, 14 existing scheduler tests passed. Existing daemon suite: 7 pass,
5 failures, same failing cases reproduced on the unchanged Cloud 2.3.42 daemon
in this executor (AF_UNIX filesystem socket bind EPERM / socket unavailable). No claim of physical socket or NG/NE validation. Systemd remains
opt-in; no version bump, installation, release or change to branch 21.
