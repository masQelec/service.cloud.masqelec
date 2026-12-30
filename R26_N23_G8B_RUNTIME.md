# R26-N23-G8B — asynchronous native runtime candidate (HOLD)

Base G8A 3176bc6668a51b4f43fb6d9c8cf2a2c70e2dfa6d.
E2 reference 84f808d9e50a3f06239ffcc77dca3d7f9c8b4a3b,
addon/runtime/native_session.py consulted at that exact commit.
G7 actual signed catalogue activation remains valid and unpublished.

## Implemented
- Same backend-owned arcade preparation lane, shared mixed-work flock.
  Native prepare writes PREPARING before submitting, acknowledges without
  waiting for selection verification or systemd mount startup. Status and
  cancel during PREPARING use short admission checks. Cancellation or
  90-second deadline revokes authorization; BLOCKED NATIVE_RECOVERY_PENDING
  is not a terminal ACK. After proven removal, exact CANCELLED is replayable.
  No second worker/service or new journal.
- Failure before own start never stops an unverified foreign projection.
  Uncertain cleanup retains the revoked GAME journal.
- Internal candidate view builder includes exactly the authenticated native
  row, retains the existing extended pin and ordinary ROM entries, recomputes
  digest. Legacy views still exclude native rows. No public wire change.
- Candidate attach checks independently observed systemd MainPID, invocation,
  cgroup, proc start time and mount namespace, then requires the exact two
  RO/noexec/nosuid/nodev binds of /gamedata and /embedded on one E2 lane.
  Reject other aliases, extra submounts, wrong filesystem or mount ID.
  Recheck process and namespace evidence on RUNNING renewal.
- Independent read-progress watchdog (30s stall without progress); sticky
  failure prevents returning bytes after stalled operation resumes.
  Projection reports fault via existing fault marker. Does not forcibly kill
  an uninterruptible kernel read; existing cleanup and absence proof remain.
- Cache still bounded by prior whole-file cap; each allocation preserves
  the existing owner's reserve_bytes. No new persistent payload install.
  Physical filesystem isolation from DVR and real reserve under recording
  workload remain unqualified; profile cache is still candidate placement.

## Regression
Accredited inventory SHA256 3fc50e81c9ca4e02c8ec6347cb2b6884eddb1d4dc1320ca5fb112334dcad4ed3
used without rescanning. 185 distinct tests across affected groups: 183 pass,
2 FUSE skips (native and standalone projection). Native group 49 then one
additional async-success test; reran owner 12/12 and signed activation 7/7
after candidate view integration. Arcade 19, mixed 8, IPC 18, download 47,
direct 17, historical 12, R31 10, backend 3; all passed. Synthetic namespace
fixtures, not actual EmuELEC game namespace or FUSE. No real device changes.

## Remaining release gates
Public native-tree/1 grant stays HOLD. E2 stateless caps vs explicit native
view request needs bilateral agreement; internal view cannot silently alter
legacy views. End-to-end socket dispatch, peer attach/launcher evidence,
real kernel namespace mountinfo (including hidden inaccessible aliases),
bounded shutdown of blocked FUSE work, cache placement/space under DVR,
joint E2 fixtures and physical NG validation remain. Current watchdog
detects stalled reads but does not prove hardware recovery. NE separately.
No publication, device installation, native USB download or actual game
execution. No signing key changes.

Run on Ubuntu with the existing NATIVE_INVENTORY JSON and PYTHONPATH as G7.
No systemd unit or actual FUSE mount is required for synthetic tests.
