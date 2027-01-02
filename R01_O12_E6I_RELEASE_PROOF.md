# R01-O12-E6-I — owner-authenticated release proof

Second warm NG pilot: user reported fluent gameplay. The E6-H trace tail
classification passed (discarded=1, unverified tail=1). The reservation
was RELEASED; the worker logged NATIVE_RESERVATION_UNVERIFIED 1.21 ms
after systemd began stopping the projection. Repeating the negative
systemd probe in the stopping worker is not a reliable release handshake.
The pilot monitor's timeout had also removed the export opt-in before
report finalization; no parent/sidecar was persisted for that session.

The existing NativeOwner release path already proves EXITED with the exact
invocation under its existing admission/identity checks. For SquashFS only,
publish the release proof and revocation atomically in the private journal
before stopping the projection. The worker guard uses that exact snapshot
to raise a typed denial, never a successful read. Only the SquashFS
terminal handler classifies this as orderly release and waits for the
existing stop signal. Proof binds boot, reservation, invocation, exit
invocation and monotonic verification time before lease expiry, with
matching descriptor and receipts. Cancel/reconcile, expired or foreign
proof, and unproved revocation still deny without a normal-release grant.
No wire schema change, no extra lifecycle authority, no teardown shortcut.

Lab: 222 tests passed on E6-G Cloud baseline plus E6-H/I. Added real
dispatcher lifecycle regression proves revocation+release proof before
projection stop, no second systemd probe, read denied, mismatches rejected.
Current complete branch checkout validation on Ubuntu still required.
Pilot monitoring timer must start its session allowance at first
reservation (separate from launch wait); original evidence is unchanged.
Real transport, automatic delivery, physical certification and profile
publication remain HOLD. No EmuELEC changes; NG pilot only.
