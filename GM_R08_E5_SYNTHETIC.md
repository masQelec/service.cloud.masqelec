# GM-R08-E5 — isolated physical LAN transport laboratory

Baseline f66962fa4a92965941c98456733e51593709b8da. No production receiver,
calibration logic, profile, signing key, service, timer, or catalogue changes.

Ubuntu fixed sibling root: ~/.local/state/masqelec/gaming-manager-e5-synthetic-v1
with own pins, envelope, SQLite ledger (port-profile-lab-v1) and ACK directory.
Existing laboratory HMAC read from the existing credentials.json, never copied
to the synthetic root or rotated. New SSH key generated on MASTER only.
Synthetic receiver ID ubuntu-e5-synthetic, SSH original command
masqelec-evidence-synthetic-v1; the real O13 command rejects it. A distinct
restricted authorized_keys line pins source LAN address and fixed code.
No caller-supplied path. Existing fixture identity has port_id synthetic and
a game ID different from every real pin. One newly tagged reservation, one
exact independently prepared HMAC envelope. Wrong HMAC, pins, payload,
peer, command, changed LAN configuration, or real ledger drift fail closed.

Before each receive and at both inspections, compare the real ledger
directory's file names, SHA256, inode, sizes and timestamps to its baseline
(including absence of an uninitialized DB). No opening its SQLite for writes.
E5 uses O13 receive and P5 transaction, followed by O13 durable ACK commit
in its own directory. Retries reuse bytes and first receipt timestamp.

## Run order
1. Fetch and fast-forward approved source on Ubuntu, run directed tests.
2. On MASTER generate a dedicated Ed25519 key in
   /storage/.kodi/userdata/addon_data/service.cloud.masqelec/runtime-evidence-e5-synthetic-v1
   (0700). Keep private key there. Use accredited Ubuntu host key in
   known_hosts in that directory. Do not copy the existing delivery key.
3. On Ubuntu run tools/gaming_manager_e5_synthetic.py prepare --public FILE
   with the MASTER synthetic public key and PYTHONPATH tools:addon directory.
   Requires E3/E4 lab trust and real ledger directory already initialized.
   It creates the synthetic root exclusively; preserve any partial result
   and investigate before retrying. No overwrite.
4. After confirming effective sshd AuthorizedKeysFile and no external keys
   command, run same script authorize (no server restart). Dedicated key
   must not be present elsewhere or have broader access. Backs up existing
   authorized_keys in synthetic root. Revoke only this line after testing.
5. Copy envelope.json and service.cloud.masqelec/tools/gaming_e5_synthetic_sender.py
   to isolated MASTER directory via pinned authenticated administrative SSH.
   Envelope is authenticated synthetic diagnostic data, NOT HMAC secret.
   Set files 0600. No production outbox changes.
6. On MASTER use PYTHONPATH=/storage/.kodi/addons/service.cloud.masqelec
   (confirm actual installed source) and run sender first --host 192.168.1.114
   --source 192.168.1.102 --interface eth0. First ACK saved locally.
7. Ubuntu run receiver script first; record one committed row and first
   timestamp. MASTER then run sender retry with same arguments; repeated
   envelope, exact ACK, persistent receipt, invalid HMAC remote rejection,
   successful valid repeat. Ubuntu run receiver script final to compare
   timestamp, ACK, dedup and real ledger unchanged. No physical flag.
8. Save both outputs; revoke synthetic authorization by exact line only.
   Do not enable capture or delivery timer until separately authorized.
   No physical calibration, profile publication or rev18.
