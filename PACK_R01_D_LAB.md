# PACK-R01-D — range cache lab (HOLD runtime)

PACK-R01-C on MASTER NG: loose small reads mean 403 ms, pack random
843–945 ms; grouped 4/8/16/32 MiB 1.65/2.33/3.36/3.90 MiB/s.
Sample count 64 small-file reads, eight per range size. This is not a
gameplay trace and the rclone/OS cache was not flushed.

`tools/gaming_pack_lab.py` is an isolated read-only benchmark, not an
IPC provider. It does not import, change or start the backend, nor
install packages, create a mount, modify credentials or publish an addon.
It pins the supplied index SHA-256, reconstructs the native tree revision
from original file/directory entries, checks coverage and verifies every
fetched block and each benchmark file. The experimental index is *not*
a signed catalogue object. Use only a locally authorised index digest.
No real content or index is stored in this repository.

Compare matched loose reads, 4 MiB and 8 MiB aligned requests with one
and two workers, cold application cache and repeated workload, then
bounded explicit prefetch within a 32 MiB locality window. The same seed
selects 16 small files by default. Locality is deliberately favourable;
prefetch knows the sample list and is not representative of a prediction
algorithm. Record prefetch cost separately. RAM cache capacity 64 MiB
(default); in-flight ranges and Python overhead are additional.
Process peak RSS is cumulative, CPU time is per stage.
Counts of remote reads/bytes are application pread calls/bytes, **not**
observed HTTP requests or wire bytes. No persistent cache in this phase.
No full pack download or source modification.

Test command on Ubuntu:
```sh
PYTHONPATH="$PWD/tools" python3 -m unittest discover -s tests -p test_gaming_pack_lab.py -v
```

On MASTER NG close the running game first. Keep protected mounts and
backend active. Run the standalone script against the existing RO
GamingCloud path with the local verified index, e.g.:

```sh
python3 gaming_pack_lab.py --index /path/index.json \
  --index-sha256 EXPECTED_INDEX_SHA256 --pack /path/to/pack \
  --loose-root /path/to/native/revision --output /new/path/results.json
```

Assess cold miss tails, concurrency wall time, hit rate, prefetch wall
time and CPU/RSS; don't infer playable timing from a warm cache test.
Game launch still HOLD for the PACK provider. Next step, if these
measurements justify it: instrument bounded real access trace in the
existing native projection, replay, and design authenticated pack binding
to signed catalogue and the existing owner/admission/watchdog. Never
grant access using an unsigned index. Keep storage-provider adapter
generic; if OneDrive cannot meet measured demand, compare alternatives
using the same workload, including region, egress and random-range latency.
