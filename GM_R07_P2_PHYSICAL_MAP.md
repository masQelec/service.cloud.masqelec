# GM-R07-P2 — physical SquashFS map

Base concurrent Cloud O12-A/B `5a2f20a1cee80f9e64afe120d8dc767d4713b21d`,
containing GM-R07-P1 `f160319a80ee2327792495bf5c49ef72c5592a48`.
Independent local producer module; no existing source changes.

## Map contract
- Read existing local image/inventory/build report and verity tree, no mounts
  or image reconstruction. Recheck exact image SHA256 and all distribution
  block hashes on the same open inode, tree size/hash and native revision.
- Read SquashFS v4 little-endian superblock, inode and directory tables,
  regular/extended file and directory inodes, data block sizes and fragment
  indirection. Verify each logical file hash, including sparse zero blocks and
  fragment slices, against the inventory; reject unknown paths or mismatches.
- Output `gaming-manager-squashfs-map/1` binds to the P1 identity. Each file
  records stored data extent, optional physical fragment extent and logical
  subrange, and inclusive zero-based 4 MiB block ranges. Duplicate storage and
  shared fragments are not replicated; shared block ranges count overlap
  between distinct files, not necessarily duplicate content.
- Common metadata dependency conservatively covers header block and entire
  metadata tail (inode table through bytes_used), not individual metadata
  reads. Union with file ranges before estimating unique preload cost.
  Padding after bytes_used is not attributed to a resource.
- Filename startup hints are inherited from P1, not physical access evidence.
  No final strategy, profile revision, validation or signing.
- Scope: gzip compressor ID (including entirely uncompressed blocks), regular
  data-only native trees, fragments, sparse files, duplicate storage. Other
  compressor IDs, special files and hardlinks fail closed. No general
  untrusted filesystem extraction service. Existing native limits apply.
- No new integrity scheme: local report hashes do not authenticate the signing
  key or independently establish DM-Verity root; B already performs verity
  verification. This module also hashes logical resources, not just offsets.

Format reference: Linux kernel fs/squashfs/squashfs_fs.h and existing v4
image contract. No upstream implementation code copied.

## Ubuntu acceptance
```bash
bash tools/gm_r07_p2_validate.sh /absolute/private/audit
```
New private audit directory mode 0700. Run the prior P1 acceptance (33 tests),
then 4 mapper tests: handcrafted encoded fixtures for compression, fragments,
duplicate storage, sparse data, malformed/corrupt input; and real image
builds including a fragmented compressed image and extended directory.
Real tools are mandatory. Map both existing deterministic synthetic B outputs
and compare canonical JSON. No Galaxy, remote storage, live state or signing.
