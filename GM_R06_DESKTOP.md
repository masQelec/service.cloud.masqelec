# GM-R06 — desktop editorial and Ubuntu integration

- The catalog date contract is unchanged: ISO date with day and month. UI accepts
  DD/MM/YYYY, ISO, or a bare year using the explicitly displayed January 1
  convention (not a verified release day). Rating accepts decimal comma, 0–1,
  explicit fractions /5, /10, /100, and percent; players accepts an individual
  count or interval. Invalid values stop locally with the field and accepted format.
- Manual images are validated and snapshotted into the private task directory
  before the job becomes visible. The already approved request is retained, and
  the worker uses a separately hashed request pointing to these immutable-by-contract
  copies. Punctuation in external local filenames is supported; bounded regular files,
  no final symlinks, original digest checks and the media format validation remain.
- The edit form remains until the queued operation completes, with the draft
  preserved on failure. A stale workspace or pending task is not silently overwritten.
- Ubuntu desktop remains Tk/ttk, restyled with GNOME-inspired neutral light/dark
  colors from the user's GTK preference and Ubuntu accent. All file/directory
  selections use the standard GTK file chooser via Zenity when installed; Tk
  remains the fallback on a non-GNOME machine. This is not a full GTK port or
  an embedded Nautilus window. No GNOME desktop testing is claimed by headless tests.
- Completing missing data now uses a readonly provider dropdown: automatic, or
  individually authorized and configured providers with their query budgets.
  No scrape is executed before explicit authorization. The separate ScreenScraper
  full-fiche replacement workflow remains distinct.
- No changes to the signed catalog, ROM resources, Skyscraper, SQLite schema,
  mount ownership, Cloud runtime, MASTER or CLIENT. The integration script checks
  the live active generation and preserves both editorial databases and job history;
  it restarts only the installed Gaming Manager queue worker.
