# R01-O12-E6 — common NG/NE preparation
Base 5d6ed690040351a6923e6e08fcf9be1cca7363dd (21); Ubuntu FIX2 205
tests PASS and MASTER NG read-only descriptor preflight PASS reported by operator.

Use the existing native FUSE SOABI mapping for the local target. Unknown ABI
fails closed. Use one read-only MASTER preflight, one signed-descriptor
selection path, and the same E6 wire, capture, correlation and optimizer.
Select the exact local signed profile; never substitute NG for NE or NE for NG.
Telemetry uses the bound local target.

Trace availability is now a passive bounded read of the actual kernel event
format, with field inventory and SHA256 for comparisons across kernel versions.
Missing/unreadable/oversized/unparseable events are UNKNOWN. Presence does not
prove completeness, correct attribution, cache hit/miss, or runtime support.
No trace instance, capture marker, enable file or transport gate is created.

The existing SquashFS pilot permission is deliberately NOT extended to NE:
legacy authorization has no target field and may not authorize a new platform.
NE read-only descriptor/platform checks are available, but staging, disarm
and runtime binding stay restricted to the existing NG lane. NE physical
qualification and target-scoped authorization remain prerequisites to enabling
its runtime pilot. No NG-to-NE extrapolation. Common profiling implementation
is not a claim of equal kernels, performance or device validation.

No changes to schemas, credentials, mounts, services, saves, catalog revision,
EmuELEC or Skyscraper. Automatic delivery, physical execution, real transport
and profile publication remain HOLD.

Offline validation: 210 tests PASS with the pinned A3 zip. An initial
209-test run had one transient wire lifecycle failure; the isolated test
passed, followed by full 209- and 210-test runs with no failures. No root cause
is certified for that transient. Fresh Ubuntu/device validation required.
