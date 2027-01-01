# GM-R10-FIX2 — local seal diagnostics

The previous error code did not identify a cause. No actual Ubuntu signing
key or remote inventory was available in the source test environment.
The persistent queue stores CLI output in each private job's output.log;
worker-side failures before a child starts now persist a sanitized diagnostic
in job.json, visible through the same GUI task view. Submission failures for
catalogue signing are saved in last-submission-diagnostic.log.

Diagnostics include action, cause, exception class and project-relative
file/line/function frames. Unknown exception arguments, subprocess output,
local paths and credentials are not reported. The diagnostic does not weaken
the key pin, permission checks or resource/identity fences.

The direct inventory still enumerates and checks the same visible paths and
collision budget, but timestamps only the paths admitted by navigation
choices. Unrelated BIOS, native payloads and nonlaunch files must not block
an ordinary resource revision comparison. Missing or invalid timestamps for
actual games continue to block. The ordinary seal checks the existing key
directory and private file before performing network inventory.

The local transaction continues to authenticate the catalogue and carry
native manifests unchanged apart from their generation-bound signatures.
No production catalogue push is performed. The Ubuntu integration script
checks the idle queue, runs targeted tests, merges fast-forward, restarts
only the Manager worker and asks for explicit authorization of a single
local signature via the persistent queue. The real validation checks the
active pointer, published revision, signed content and native manifest.
