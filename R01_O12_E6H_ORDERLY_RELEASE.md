# R01-O12-E6-H — orderly native release and diagnostic trace tail

MASTER NG pilot (warm VFS hint), 2027-01-02: operator confirmed smooth
execution and voluntary exit. The game unit deactivated at monotonic
77019.661257; the worker logged NATIVE_RESERVATION_UNVERIFIED at
77021.262786, before projection stop at 77021.347015. The same reservation
was retired RELEASED. This reproduces the revocation-before-stop race.
The original HMAC parent, sidecar (ABORTED / TRACE_OVERFLOW), and four
artifact hashes remain immutable. No relabelling or real ledger import.

The worker still rejects revoked reservations, performs no further reads,
and waits for the existing owner's stop signal. Only an unchanged same
RUNNING reservation, boot, descriptor, receipt, unexpired lease,
revocation and fresh negative game-unit identity proof classify that
guard failure as orderly release. All unproved loss paths remain faults.

A missing trace identity at game exit can omit the last window only with
fresh matching exit proof (PID/start/invocation and stable journal).
The discarded window remains counted as unverified tail, no events are
accepted. Parser overflow, identity mismatch, quota and other failures
are not conflated. The on-wire report and sidecar contracts are unchanged.

Validation: 221 tests passed on the E6-G Cloud baseline plus these changes
(including new regressions); the partial concurrent Manager snapshot
lacked two unrelated Manager modules. Full current checkout validation
on Ubuntu remains required. Physical test only on NG; NE stays unqualified.
No profile/catalog publication, credential rotation, transport, or
automatic delivery. No prior evidence changes.
