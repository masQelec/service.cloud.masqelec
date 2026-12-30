# GM-R01-C2-C4

Based on C2-C2 8cfcd623. The real C3 snapshots have 3489 identical game identities,
3401 READY, 88 INCOMPLETE, identical settings and 3435 receipts. Only jobs.updated_at differs.

- Exact equality remains separately reported and the old strict activation stays strict.
  Explicit `--compare-equivalent` / `--activate-equivalent` allows only timestamp
  differences in jobs, matched one-to-one on unique gc_id. All other typed values
  and schema remain exact; timestamps are not ignored in any other table.
- The canonical DB remains the pinned worker's existing DB. Fresh locked snapshots
  preserve both originals. Only the active pointer's database field may change;
  the CAS rejects any other verified field change, including generation.
- GNOME uses a single main category Game. Existing conflicting desktop files fail
  closed and are never overwritten.
- The integration script runs from the detached candidate, checks the real local
  rev18 candidate (3490 games, Galaxy, NES logo) and published rev17 ref, checks
  idle queue, fast-forwards permanent branch 21, stops/restarts only the Manager
  queue, activates the canonical DB and installs the menu entry. The system mount
  and residual user mount unit are not altered. Rollback refuses unexpected
  pointer, editorial file or history changes. Backups and audit are retained.

Run as the normal Ubuntu user, with Gaming Manager closed. Actual GNOME opening
and RW/RO transitions require separate physical homologation. No catalogue signing
or publication, no changes to Skyscraper or EmuELEC.
