# GM-R11-FIX6-D — exact native editorial publication

The Cloud final ACK is recorded in the source registry as an exact
(candidate, parent, generation, revision) tuple. It is not a blanket
permission for native editorial changes. Future ACKs require a reviewed
registry entry. This is a reviewed operator-provided ACK, not a new
cryptographic signature by Cloud.

The operator must attest all active consumers support native editorial updates
and incompatible clients remain offline until updated. The GUI asks for
COMPATIBLES, then PUBLICAR. The queue retains the explicit attestation with
the job. CLI use requires both --compatible-active-consumers and
--authorize-publish. A new task needs a new attestation. This does not claim
automatic fleet discovery or physical NG/NE validation.

The existing authenticated catalog, identity, port body, allowed diff,
media, live inventory and mount checks remain mandatory. Native editorial
approval preserves all ROM rows and resolver paths; it cannot include a
download manifest batch or construct a replacement Git commit. Publication
rechecks the exact scope, direct-child ancestry, expected remote parent
and reads back the remote commit after the existing CAS push.

Nothing signs or publishes during installation. A dry-run on Ubuntu validates
the real signed commit and inventory without invoking publish(); its review-only report cannot be published. The original
signed candidate must be activated locally before the ordinary GUI publication.
After publication, Cloud must rebind the pilot authorization; profile
revision 1 and physical validation remain unchanged.
