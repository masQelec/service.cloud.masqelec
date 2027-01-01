# GM-R08-E2 — laboratory MASTER → Manager LAN

Baseline 134474d70718da415e89f1d59ec2185dc9f6ff84; R08 and O13 retained.
This is source/laboratory integration, not physical calibration.

- Ports nativos → Conexión MASTER: editable private IPv4, port, SSH user.
  Default 192.168.1.102:22/root, saved in the Manager state directory.
  Route must be direct via a physical NIC, not a tunnel/gateway. TCP and
  pinned-key SSH authentication are separate states. Probe is outbound
  from Ubuntu and does not imply incoming delivery. Last SSH evidence is
  read from the same existing ledger, not the editorial SQLite.
- Incoming receiver uses existing O13 HMAC and ACK and existing P5 evidence
  import. SSH source and local destination must match the configured direct
  LAN route. Timestamp is committed with first successful authenticated SSH
  import; retries preserve it. Historical manual evidence has no invented
  delivery timestamp. No data or credential printed to UI.
- New laboratory-only credential plus separate outbound probe key, pinned
  MASTER host key and incoming MASTER delivery public key. No signing key.
  The incoming key is restricted to fixed command and source IP; no shell,
  forwarding, PTY or agent. The reverse probe uses a separate forced true
  key on MASTER. A changed address requires updated trust and authorization
  on both ends; old entries must be removed after operator confirmation.
- Lab preparation refuses to overwrite an existing trust directory, even
  after partial failure. Preserve a partial directory and investigate before
  retry; do not rotate a credential that may have been transferred.
- Only a fully verified, existing signed Galaxy rev17 descriptor and image/
  tree matching the independent Cloud pins may produce the actual NG pin.
  No reconstruction; a missing file is HOLD_INPUTS.
- The lab source uses the real shared O13 verifier, existing immutable
  catalog and separate NG/NE review. No physical flag or publication.

## Ubuntu

Run tools/gm_r08_e2_validate.sh in a detached worktree at the candidate
commit before fast-forwarding the permanent branch. For the real check pass
a private galaxy-config.json produced by tools/gm_r08_galaxy_config.py
using the independent descriptor SHA-256
f594cb379663328521a98707d0d89b2822e8c03ad3219dd3db1d3a0d6f91b517
and the already existing image/tree. No private signing key needed.

After source integration (GUI closed), use the permanent repo with
PYTHONPATH=tools:service.cloud.masqelec (absolute paths recommended).
Configure via GUI or gaming_manager_lan.py configure --state STATE
--host LAN_IP --port SSH_PORT --user root. The default is only an initial
value. Obtain MASTER's separate Ed25519 delivery public key and its
independently verified Ed25519 host public key via the operator; never
use unverified ssh-keyscan output as a trust anchor.

python3 tools/gaming_manager_lan.py prepare --state STATE --config GALAXY_CONFIG
--delivery-pub MASTER_DELIVERY_PUBLIC_KEY --master-host-pub MASTER_HOST_PUBLIC_KEY

Prints public parameters, no secret. Creates
~/.config/masqelec/gaming-manager-evidence-lab-v1 (0700).
Files master-key.json, credentials.json, pins.json, cycle-config.json
are private (0600). master-key.json is the matching single HMAC
credential for Cloud MASTER, not a production or signing key. Transfer
only via separately authenticated LAN administrative SSH with verified
host key, umask 077, no overwrite; never paste secret into a chat or git.
Cloud retains its delivery private SSH key locally. Manager keeps its
own probe private SSH key local. Share only master-probe-authorized-key
and Ubuntu's independently verified host public key/fingerprint.
Receiver-authorized-key is a ready restricted line for Ubuntu's existing
SSH server/account, not installed automatically; back up authorized_keys,
verify the delivery key blob is not already authorized with broader
permissions, append it only once. No sshd reload is needed for an
authorized_keys file if the existing SSH server supports it. If port
is not listening / trusted server unavailable, HOLD instead of changing
an existing service. Report actual LAN source and receiver port (from
local sshd) separately from MASTER's SSH port.

For optimization, select the prepared cycle-config.json in existing
Ports nativos → Procesar bandeja de evidencias y optimizar. An empty
local inbox is fine; authenticated receive stores in the same ledger.
Do not enable capture/timer before Cloud confirms matching identity,
key transfer, host pins, LAN and idle transport test. Real delivery PASS
requires authenticated SSH plus durable HMAC ACK and matching latest
evidence ID in the Ubuntu ledger. Repeat delivery must not duplicate
or alter its first-receipt timestamp.

Physical calibration, production keys, signing and rev18 all HOLD.
