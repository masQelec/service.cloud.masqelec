# Historical recovery — Cloud 2.3.43 RC17 / EmuELEC 1.0.15

R19: distinct boot IDs after a power interruption; the volatile main Gaming
session had disappeared but the consumer retained its mixed reservation journal.
Ordinary reconcile requires the active interface of the same boot, so RC16's
SESSION_UNKNOWN and INTERFACE_UNVERIFIED cannot authorize journal removal.

## Negotiation and request

Opt in through the existing gaming-mixed/1 capabilities operation and existing
authenticated IPC (or its existing CLI). No new socket or operation.

```json
{"version":"gaming-mixed/1","operation":"capabilities","extensions":["historical-recovery/1"]}
```

Only the configured Direct controller advertises this extension:

```json
{"version":"gaming-mixed/1","result":"OK","gaming":1,"capabilities":["gaming-mixed/1"],"preparation":["REMOTE_READ"],"extensions":["historical-recovery/1"]}
```

An explicit OK and the requested extension are required. RC16, a disabled
controller or the legacy controller do not advertise it. Ordinary capabilities,
direct-content/1 and same-boot reconcile are unchanged. This extension is not
accepted on open, view or any operation other than capabilities and reconcile.
Do not combine extension names in this request.

```json
{"version":"gaming-mixed/1","operation":"reconcile","extensions":["historical-recovery/1"],"boot":"4d3a998e-aabc-4608-93d4-f907f7d19703","historical_boot":"c40647b2-e860-4dfd-8538-14c381ecc6c5","session":"439c8872-48af-4828-b6a4-9d5694e52652","reservation":"ff6acc57-eece-425b-9a55-65687f6bf160"}
```

All four identifiers are canonical UUIDs; the current boot must match the
kernel and historical boot must differ from it. Session and reservation are
distinct identifiers. The example uses the reported R19 identities; consumers
must substitute their own journal and current boot values.

## Success and failure

```json
{"version":"gaming-mixed/1","result":"RECOVERED","boot":"4d3a998e-aabc-4608-93d4-f907f7d19703","historical_boot":"c40647b2-e860-4dfd-8538-14c381ecc6c5","session":"439c8872-48af-4828-b6a4-9d5694e52652","reservation":"ff6acc57-eece-425b-9a55-65687f6bf160","mode":"NORMAL","resources":{"mixed_reservation":"ABSENT","mixed_view":"ABSENT","technical_pins":"ABSENT","editorial_pins":"ABSENT","projection":"ABSENT"}}
```

The consumer must validate all identities, mode, result and all five absence
assertions, and independently verify its own local resources, journal and
processes before removing its journal. The historical operation does not
require or open a new Gaming session. The recovery requester must not be a
running member of the Gaming supervisor/frontend/game cgroups: the existing
Kodi restored/empty Gaming cgroup proof must succeed. It can be issued by the
recovery flow before launching these units. Each retry independently verifies
the currently observed state; no success marker or historical receipt is
replayed.

Cloud takes the existing mixed-work/admission locks, verifies NORMAL and no
legacy pause, no remaining mixed reservation or view (even unrelated residual
views are conservatively blocked), validates current Kodi invocation, idle
Gaming units/cgroups including the game unit, and rechecks that proof before
returning. It checks both the Direct profile and legacy R48 technical cache
session directories for either requested ID and ambiguous staging remnants
under their cache transaction locks. An editorial pin with either ID or any
pin from the historical boot blocks, even when its frontend pin name differs
from the Gaming session ID. Unrelated current-boot editorial pins are preserved.
The dedicated projection unit, job, cgroup, mount identity and path/fault
marker must be absent or inactive as appropriate. Malformed or unreadable
state, missing evidence and lock conflicts fail closed.

This is a non-destructive cross-boot **absence proof**: RC17 does not remove
mixed records, technical leases, projection files/mounts, editorial pins,
ROMs, BIOS, object cache, personal saves or catalog/media. The normal
maintenance path already reconciles previous-boot editorial pins; retry after
that worker runs. Technical/projection/mixed remnants that remain require
separately verified owner-specific recovery; do not infer absence, unmount or
delete from this request. Only existing lock files/directories may be created
when acquiring the locks. No journal rewrite or new persistent receipt.
No network or remote media read is needed.

Failure is BLOCKED (never an absence assertion). Reasons include
BOOT_MISMATCH, HISTORICAL_BOOT_INVALID, BUSY, RECOVERY_UNVERIFIED,
SESSION_ACTIVE, RESERVATION_ACTIVE, TECHNICAL_RESOURCES_UNVERIFIED,
EDITORIAL_PINS_UNVERIFIED, PROJECTION_UNVERIFIED, EXTENSION_UNSUPPORTED and
CONTROLLER_UNVERIFIED. Frame errors, timeouts, missing extension or incomplete
response are not success. Preserve the consumer journal on any uncertainty
and retry under supervisor recovery policy. An actual reboot invalidates the
old request's current boot, so obtain current boot again before retry.

## Validation scope

RC17 source baseline: RC16 71e803226f64b998de9d161d9b25a60d2ace7236.
Unit coverage includes the exact R19 shape, repeated and offline proof,
legacy negotiation, IPC envelope, wrong/same boot, residual state/leases,
media pins, lock contention, changed proof and projection mount/cgroup
evidence. Installation and joint physical validation on MASTER NG remain
necessary; no client rollout is authorized.
