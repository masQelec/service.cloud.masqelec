# GM-R07-B — local deterministic synthetic producer

Base Cloud R01-O10-C `4c95cf50ee5574e9417a54a84661ab8d8bb730c0`.
No change to the shared SquashFS/native schemas, existing keys, runtime or producer
workspace. This is a local builder, not authorization to package Galaxy or publish.

## Implementation
- Local private staging. Existing native inventory canonicalization, sorted paths,
  no symlinks, hardlinks, specials, executable permission bits, recognized executable
  signatures/extensions, personal and runtime paths. Data-only roots gamedata and
  embedded (existing native ABI). These conservative lexical/magic checks do not
  prove absence of arbitrary secrets or code embedded in opaque resource formats;
  real imports require an approved engine-specific inventory and review.
- Normalized directory mode 0755, file mode 0644, fixed epoch 0, root ownership in
  SquashFS, 128 KiB blocks, no compression of data/inodes/fragments/xattrs, no
  fragments/xattrs, LC_ALL=C, TZ=UTC, two processors. Record exact argv and hashes/
  versions of all three tool binaries. Cross-version bit identity not claimed.
- Verify SquashFS v4 superblock and complete extracted inventory against source
  snapshot. Resource revision = SHA-256 of existing canonical entries.
- Use `gaming_squashfs_manifest.image_index` (4 MiB blocks) and existing
  `verity_tree_bytes`, `gaming_squashfs_verity.options/tree_check`; format 1,
  SHA-256, 4096-byte blocks, no superblock, offset 4096. Public deterministic
  salt = SHA-256(domain || binary image digest). Exact tree size and digest,
  veritysetup verify, recheck image. Save image, tree, inventory and unsigned report.
- Atomic no-replace local result; no mount or elevated privileges.
- No new native-V2 schema or sidecar publication. A real port descriptor still
  requires the accredited native manifest; the existing shared signer stays unchanged.

## Ubuntu acceptance (required)
Install squashfs-tools and cryptsetup-bin if absent, then:
```bash
bash tools/gm_r07_b_validate.sh /absolute/private/audit
```
The audit directory must be precreated mode 0700. Eleven producer tests plus thirteen existing Cloud tests: actual toolchain
test cannot skip here. Different creation order/timestamps, two images and two
trees, byte-identical readback, altered image and tree rejected. Both synthetic
artefacts, reports and SHA-256 evidence retained. No production key, mount,
catalogue, real game or network access. No claim of physical NG/NE validation.

## GM-R07-B-FIX1
Ubuntu unsquashfs 4.7.5 returned nonzero with a valid version banner. Accept
exit 1 or 2 only for the informational unsquashfs -version probe with a valid
version line. All construction, extraction and verity commands still require
exit 0; failures now record the exit status. Two targeted regression tests.
