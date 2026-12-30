# R26-N20 — masQelec Gaming Manager (Ubuntu)

Native Spanish desktop UI (Python 3 + Tk/ttk, optional Pillow for artwork),
on Cloud N19 commit 1222488f5529a8addcc76d05b2f6a153aad0963d and
Skyscraper N19 commit e132bbbf9bbac5b23b47bf6d11bcf304c2064abb.

## Scope

- Biblioteca: authenticated Git revision and separate unsigned local candidate;
  filter title, platform, editorial job state, missing images; paginated games,
  original identity, resource revision checked against read-only SQLite,
  cover/logo/screenshot checked against their content digest on access.
- Importar: choose existing local source folder and optional platform; same N19
  import plan including file hashes, identical entries, collisions and review
  states. There is no import/transfer button in N20.
- Preparar catálogo: existing C13 receipts through N19, signed baseline verified,
  unsigned candidate only, incremental inventory. Real Skyscraper planner
  (pinned source hash) reconciles a private copy of SQLite; no scraper requests.
- Download manifests: select games in the authenticated base. Existing N19
  generator (download/1) in unsigned mode, with supplied authenticated policy
  and known digest. N19 requires a RO mount with VFS cache off; no automatic
  mount conversion. Candidate-only games require an authenticated base first.
- Tareas: one private queue per local state directory, fixed command grammar,
  task logs, cancel by own process group, new private result per task,
  interrupted status after process loss. No auto retry; explicit rerun.
- Configuración: source repo, pinned commit, key, local candidate, editorial
  database, planner paths. Defaults point to the existing distribution baseline;
  initial settings can be supplied on the command line.

No changes to Cloud runtime, EmuELEC, KodiELEC, MASTER/CLIENTS, shared branches,
ROMs, BIOS, ports, publication or signing. Existing N19 CLI still has its own
approval gates and is not changed. The UI does not take arbitrary CLI commands.
Its state is local under ~/.local/state/masqelec/gaming-manager, 0700.

## Validation

Use r26-n20-validate.sh from the delivery archive. It verifies the patch and
exact N19 source revisions, applies in a detached worktree, runs native unit and
regression tests, verifies the real local candidate and writes launch-desktop.sh.
No network write or push is performed. Launch from a graphical Ubuntu session,
not a plain SSH terminal. Dependencies (only if missing):

    sudo apt install python3-tk python3-pil.imagetk

No automatic installation of packages. Headless checks do not certify visual
layout; the X11 smoke test runs when DISPLAY is available. If absent it is
skipped. A real user UI check is still required.

## Deferred

N20 does not edit editorial DB in place, run ScreenScraper, promote remote
imports, sign, publish, auto-update the baseline or migrate existing keys.
Those actions require the following controlled release; they are not simulated
as successful actions in this UI. The UI currently uses a pinned distribution
revision, intentionally avoiding changes during editorial review.
