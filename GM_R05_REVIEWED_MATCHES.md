# GM-R05 — explicitly reviewed LaunchBox identities

Unmatched translations and regional title variants may be registered through
the verified local library:

    python3 tools/gaming_manager_launchbox.py --state <manager-state> \
       --reviewed-match gc-id=DatabaseID --authorize-reviewed-matches

The command only writes the private LaunchBox reviewed-matches.json. Each
binding records the archive SHA, exact GamingCloud ID, ROM path, resource
revision, platform and verified upstream source title. Cross-platform or stale
mappings are rejected. No reassignments of existing mappings are permitted
without separate operator action. Unreviewed matching behavior is unchanged.
The operator must review the exact version and artwork; a name alone is not
proof of identity. The offline plan includes translation requests as before.
Direct scraping uses only missing fields; no publication is performed.

The integration script preserves the existing launchbox index, Spanish
translation file, provider policy, active library, canonical and historical
SQLite, mount, published catalogue, and Skyscraper revision. Only the Gaming
Manager queue is restarted to use the new source.
