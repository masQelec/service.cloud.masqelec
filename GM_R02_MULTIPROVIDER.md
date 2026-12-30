# GM-R02 — bounded multiprovider editorial repair

Cloud branch 21, plus a separate adapter on the existing Skyscraper master.
The original pinned ScreenScraper worker, planner, adapter and receipts are
unchanged. The repair task is separate from scraping new ROMs.

- Read-only inventory of missing descriptions, covers, logos and screenshots
  from the active verified candidate, not the historical SQLite job counts.
  Native ports and the existing excluded platforms are not scraped.
- Five selectable providers: screenscraper, thegamesdb, mobygames, igdb, openretro
  (the latter conservatively restricted to Amiga). Automatic mode attempts
  providers in this order; isolated caches and one thread per query. Exact
  normalized title match is required for inclusion; mismatches stay in the
  report. A lookup can still be wrong (e.g. same-title editions): the operator
  must review before signing or publishing.
- Explicit private provider policy, positive per-job query budgets and
  provider-specific credentials. No provider is automatically authorized.
  The original engine enforces its own provider limits; stops on explicit
  errors/quota indicators, with ScreenScraper reserve 200; no automatic retry
  of failed requests. Budgets count ROM/provider attempts, not HTTP requests.
- Provider-specific adapter filters source in-memory and uses the existing
  C13 converter. The original XML, ROMs, canonical SQLite and receipt policy
  remain unchanged. Output is one unsigned candidate, with per-field provider
  attribution in the job report; only missing values/images can be added.
  The report (including title mismatches) stays in job history.
- GUI offers selected ROM repair and automatic bounded pending repair.
  Existing title correction uses its established manual workflow; repair
  does not replace titles or existing data. The historical planner preview
  no longer changes the canonical database pointer.
- SQLite status remains historical worker receipt status: the actual pending
  count is displayed separately. No fake READY receipts are written.

## Setup

The integration script performs **zero** real provider calls. It reports the
real pending count and credential availability, tests both candidates, then
fast-forwards the existing branches and restarts only Manager's queue.
Ubuntu remains RW and the published revision 17 is unchanged.
The sixth script argument is the explicitly verified active generation (64
lowercase hexadecimal digits). Verify the pointer and candidate generation,
identity inventory, native Galaxy and local NES logo before supplying it. The
script validates the selected generation and canonical database before and
after integration; it must not automatically accept an unexpected generation.

Create a private file
`~/.config/masqelec/gaming-producer/scraper-providers.json` (mode 0600)
with schema 1 and a providers object. Each included provider must have
`max_queries` (1–100 ROM/provider attempts per job) and
`redistribution_authorized: true`. Only include providers for which the
operator has verified permissions for the intended catalogue redistribution.
Credentials remain only in the existing private gamingcloud.ini: dedicated
sections [thegamesdb], [mobygames] (API key), [igdb] (client ID and secret);
[screenscraper] retains its existing configuration. openretro does not need
a credential. Do not copy tokens or private logs into GitHub/audit output.
The integration does not enroll accounts or grant redistribution rights.
Real provider access, image quality and physical GUI usage require a bounded
live pilot after configuration. No rev18 publication in this phase.
