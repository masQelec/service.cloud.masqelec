# GM-R04 — direct LaunchBox repair

The existing multiprovider job now offers `launchbox` first in automatic mode,
only if explicitly authorized and a private index is present. No Skyscraper
binary, adapter or C13 exporter is run for a LaunchBox-only job. Existing
canonical database ownership, queue leases, inventory identity scan, unsigned
candidate and review/CAS are unchanged.

The archive is downloaded by the operator from the official Metadata.zip
endpoint, verified against an explicit SHA-256, and indexed atomically in
`~/.local/state/masqelec/gaming-manager/launchbox/index.sqlite3`. It is independent
of both existing editorial databases. The current platform map covers the seven
platforms observed in the real pending inventory (GBA, GBC, arcade/MAME, Master
System, Mega Drive, NES, SNES). Other platforms remain on the existing providers
until their mapping is qualified. Matching checks platform, exact title/alias,
conservative normalized punctuation/region/article, and exact ROM filename from
Files.xml or Mame.xml. Conflicting or ambiguous identities remain in review.
An explicit gameid can only disambiguate matching candidates, not override identity.

Only absent cover, clear logo and gameplay screenshot may be retrieved, one
image per role, from the HTTPS LaunchBox image origin, with a bounded response,
static-image validation, resize, WebP conversion and content digest. Report
preserves archive SHA, database ID, source title, image file and region.
Per-job max_queries counts games, not individual HTTP requests (at most three
image requests per matched game). No automatic retry of failed media requests.
Existing fallback providers remain unchanged.

## Spanish descriptions

LaunchBox's source Overview is retained privately in the index. The offline
plan identifies missing descriptions with original text and SHA-256.
No English Overview is added to the candidate. A reviewed Spanish translation
must be supplied in the private file
`~/.local/state/masqelec/gaming-manager/launchbox/translations-es.json`, mode 0600:
```json
{"schema":1,"translations":{"123":{"source_sha256":"<sha256 of exact source>",
"language":"es-ES","reviewed":true,"text":"Descripción revisada en español."}}}
```
Only the matching source digest is accepted. No external translation account
or automated translator is configured; the operator can translate the small
pending set and review it before use. Other already implemented scraper
providers retain their previous language configuration. No existing descriptions
are replaced by this phase.

## Integration

Use the detached candidate script with the previously downloaded archive, its
verified hash and the explicitly homologated active generation. It runs offline
regressions and real read-only coverage, builds the separate index, preserves
both editorial SQLite files, active library pointer, catalogue revision 17,
job history, RW mount, and Skyscraper revision. Only the Gaming Manager queue
is restarted on successful fast-forward. No images are downloaded in integration.

LaunchBox remains disabled until its permission for intended redistribution is
verified by the operator; a private configuration entry
`"launchbox":{"max_queries":3,"redistribution_authorized":true}` enables a bounded
live pilot. Public ability to view or download metadata is not proof of
permission to redistribute every artwork. No catalogue signing/publication.
