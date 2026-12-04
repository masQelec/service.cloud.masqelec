# -*- coding: utf-8 -*-

import hashlib
import io
import tarfile
import tempfile
import unittest

from pathlib import Path

from lib import firmware_manifest as manifest
from lib import firmware_package as package

from test_firmware_manifest import (
    fixture,
    encode,
    NG,
    NE,
)


class FirmwarePackageTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.folder = Path(self.temp.name)

    def build(
        self,
        *,
        target=NG,
        extra=(),
        remove=(),
        overrides=None,
        compress=False,
        tar_format=tarfile.GNU_FORMAT,
    ):

        data = fixture(target)

        filename = data["package"]["filename"]
        path = self.folder / filename
        root = filename.removesuffix(".tar")

        kernel = b"K" * 1024
        system = b"S" * 2048

        directories = [
            "",
            "target",
            "licenses",
            "3rdparty",
            "3rdparty/bootloader",
            "3rdparty/bootloader/device_trees",
        ]

        files = {
            "RELEASE": (
                root.removeprefix("CoreELEC-")
                + "\nKodi commit: "
                + "a" * 40
                + "\n"
            ).encode("ascii"),
            "target/KERNEL": kernel,
            "target/SYSTEM": system,
            "target/KERNEL.md5": (
                hashlib.md5(kernel).hexdigest()
                + "  target/KERNEL\n"
            ).encode("ascii"),
            "target/SYSTEM.md5": (
                hashlib.md5(system).hexdigest()
                + "  target/SYSTEM\n"
            ).encode("ascii"),
            "README.md": b"KodiELEC",
            "CHANGELOG": b"Test release",
            "licenses/MIT.txt": b"License",
            "3rdparty/bootloader/update.sh": b"test",
            "3rdparty/bootloader/canupdate.sh": b"test",
            "3rdparty/bootloader/device_trees/test.dtb":
                b"dtb",
        }

        if overrides:
            files.update(overrides)

        for name in remove:

            files.pop(name, None)

            if name in directories:
                directories.remove(name)

        total = 0

        mode = "w:gz" if compress else "w"

        with tarfile.open(
            path, mode, format=tar_format
        ) as archive:

            for relative in directories:

                name = (
                    root + "/" + relative
                    if relative else root
                )

                entry = tarfile.TarInfo(name)
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755

                archive.addfile(entry)

            for relative, content in files.items():

                entry = tarfile.TarInfo(
                    root + "/" + relative
                )

                entry.size = len(content)
                entry.mode = 0o644

                archive.addfile(
                    entry, io.BytesIO(content)
                )

                total += len(content)

            for relative, kind, content in extra:

                entry = tarfile.TarInfo(
                    root + "/" + relative
                )

                entry.type = kind

                if kind in (
                    tarfile.SYMTYPE,
                    tarfile.LNKTYPE,
                ):

                    entry.linkname = "/etc/passwd"

                    archive.addfile(entry)

                else:

                    entry.size = len(content)

                    archive.addfile(
                        entry, io.BytesIO(content)
                    )

                    total += len(content)

        # Los datos del manifiesto se calculan sobre el
        # fixture para que los fallos estructurales
        # no queden ocultos por un SHA256 incorrecto.
        data["package"].update({
            "sha256": hashlib.sha256(
                path.read_bytes()
            ).hexdigest(),
            "size_bytes": path.stat().st_size,
            "kernel_bytes": len(kernel),
            "system_bytes": len(system),
            "extracted_bytes": total,
        })

        return path, data

    def validate(self, path, data):

        publication = manifest.parse_manifest(
            encode(data), data["target"]
        )

        return package.validate_package(
            path, publication
        )

    def assert_rejected(self, path, data, code=None):

        if code:

            with self.assertRaisesRegex(
                package.FirmwarePackageError,
                "^" + code + "$",
            ):
                self.validate(path, data)

        else:

            with self.assertRaises(
                package.FirmwarePackageError
            ):
                self.validate(path, data)

    def test_valid_ng(self):

        path, data = self.build()

        result = self.validate(path, data)

        self.assertEqual(
            result.filename, path.name
        )

        self.assertEqual(result.kernel_bytes, 1024)
        self.assertEqual(result.system_bytes, 2048)
        self.assertEqual(result.kodi_commit, "a" * 40)

    def test_valid_ne(self):

        path, data = self.build(target=NE)

        result = self.validate(path, data)

        self.assertEqual(
            result.sha256,
            data["package"]["sha256"],
        )

    def test_wrong_filename(self):

        path, data = self.build()

        wrong = self.folder / "wrong.tar"

        path.rename(wrong)

        self.assert_rejected(
            wrong,
            data,
            "PACKAGE_FILENAME_MISMATCH",
        )

    def test_wrong_size(self):

        path, data = self.build()

        with path.open("ab") as stream:
            stream.write(b"x")

        self.assert_rejected(
            path, data, "PACKAGE_SIZE_MISMATCH"
        )

    def test_wrong_sha256(self):

        path, data = self.build()

        data["package"]["sha256"] = "0" * 64

        self.assert_rejected(
            path, data, "PACKAGE_SHA256_MISMATCH"
        )

    def test_symlink_package(self):

        path, data = self.build()

        other = self.folder / "actual.tar"

        path.rename(other)
        path.symlink_to(other)

        self.assert_rejected(
            path, data, "UNSAFE_PACKAGE_FILE"
        )

    def test_hardlinked_package(self):

        path, data = self.build()

        (self.folder / "linked.tar").hardlink_to(path)

        self.assert_rejected(
            path, data, "UNSAFE_PACKAGE_FILE"
        )

    def test_symlink_member(self):

        path, data = self.build(extra=[
            (
                "3rdparty/bootloader/link",
                tarfile.SYMTYPE,
                b"",
            ),
        ])

        self.assert_rejected(
            path, data, "UNSUPPORTED_TAR_ENTRY_TYPE"
        )

    def test_hardlink_member(self):

        path, data = self.build(extra=[
            (
                "3rdparty/bootloader/link",
                tarfile.LNKTYPE,
                b"",
            ),
        ])

        self.assert_rejected(
            path, data, "UNSUPPORTED_TAR_ENTRY_TYPE"
        )

    def test_fifo_member(self):

        path, data = self.build(extra=[
            (
                "3rdparty/bootloader/pipe",
                tarfile.FIFOTYPE,
                b"",
            ),
        ])

        self.assert_rejected(
            path, data, "UNSUPPORTED_TAR_ENTRY_TYPE"
        )

    def test_duplicate_member(self):

        path, data = self.build(extra=[
            (
                "target/KERNEL",
                tarfile.REGTYPE,
                b"duplicate",
            ),
        ])

        self.assert_rejected(
            path, data, "DUPLICATE_TAR_ENTRY"
        )

    def test_path_traversal(self):

        path, data = self.build(extra=[
            (
                "../outside",
                tarfile.REGTYPE,
                b"unsafe",
            ),
        ])

        self.assert_rejected(
            path, data, "UNSAFE_TAR_PATH"
        )

    def test_path_alias(self):

        path, data = self.build(extra=[
            (
                "target/./KERNEL",
                tarfile.REGTYPE,
                b"unsafe",
            ),
        ])

        self.assert_rejected(
            path, data, "UNSAFE_TAR_PATH"
        )

    def test_unexpected_target_entry(self):

        path, data = self.build(extra=[
            (
                "target/extra.sh",
                tarfile.REGTYPE,
                b"unsafe",
            ),
        ])

        self.assert_rejected(
            path, data, "UNEXPECTED_TARGET_ENTRY"
        )

    def test_unexpected_root_entry(self):

        path, data = self.build(extra=[
            (
                "unknown",
                tarfile.REGTYPE,
                b"unsafe",
            ),
        ])

        self.assert_rejected(
            path, data, "UNEXPECTED_TAR_ENTRY"
        )

    def test_missing_md5(self):

        path, data = self.build(
            remove=["target/KERNEL.md5"]
        )

        self.assert_rejected(
            path, data, "MISSING_REQUIRED_FILES"
        )

    def test_wrong_md5(self):

        path, data = self.build(overrides={
            "target/KERNEL.md5":
                b"0" * 32 + b"  target/KERNEL\n",
        })

        self.assert_rejected(
            path, data, "INTERNAL_MD5_MISMATCH"
        )

    def test_wrong_md5_filename(self):

        path, data = self.build(overrides={
            "target/KERNEL.md5":
                b"0" * 32 + b"  /tmp/KERNEL\n",
        })

        self.assert_rejected(
            path, data, "INVALID_INTERNAL_MD5_FORMAT"
        )

    def test_wrong_kernel_size(self):

        path, data = self.build()

        data["package"]["kernel_bytes"] -= 1

        self.assert_rejected(
            path, data, "KERNEL_SIZE_MISMATCH"
        )

    def test_wrong_system_size(self):

        path, data = self.build()

        data["package"]["system_bytes"] -= 1

        self.assert_rejected(
            path, data, "SYSTEM_SIZE_MISMATCH"
        )

    def test_extracted_size_mismatch(self):

        path, data = self.build()

        data["package"]["extracted_bytes"] += 1

        self.assert_rejected(
            path, data, "EXTRACTED_SIZE_MISMATCH"
        )

    def test_extracted_size_exceeded(self):

        path, data = self.build()

        data["package"]["extracted_bytes"] -= 1

        self.assert_rejected(
            path, data, "EXTRACTED_SIZE_EXCEEDED"
        )

    def test_wrong_release(self):

        path, data = self.build(overrides={
            "RELEASE": b"Wrong release\n",
        })

        self.assert_rejected(
            path, data, "RELEASE_METADATA_MISMATCH"
        )

    def test_missing_parent(self):

        path, data = self.build(extra=[
            (
                "3rdparty/bootloader/absent/test.bin",
                tarfile.REGTYPE,
                b"test",
            ),
        ])

        self.assert_rejected(
            path, data, "MISSING_OR_INVALID_PARENT"
        )

    def test_missing_bootloader_script(self):

        path, data = self.build(
            remove=[
                "3rdparty/bootloader/update.sh"
            ]
        )

        self.assert_rejected(
            path, data, "MISSING_REQUIRED_FILES"
        )

    def test_missing_device_trees(self):

        path, data = self.build(
            remove=[
                "3rdparty/bootloader/device_trees/test.dtb"
            ]
        )

        self.assert_rejected(
            path, data, "MISSING_DEVICE_TREES"
        )

    def test_trailing_data(self):

        path, data = self.build()

        with path.open("ab") as stream:
            stream.write(b"unexpected data")

        data["package"]["size_bytes"] = (
            path.stat().st_size
        )

        data["package"]["sha256"] = (
            hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        )

        self.assert_rejected(
            path,
            data,
            "UNEXPECTED_TAR_TRAILING_DATA",
        )

    def test_compressed_tar_rejected(self):

        path, data = self.build(compress=True)

        # Ampliar el archivo para satisfacer los limites
        # del manifiesto sin alterar su formato gzip.
        with path.open("ab") as stream:
            stream.write(b"\0" * 16384)

        data["package"]["size_bytes"] = (
            path.stat().st_size
        )

        data["package"]["sha256"] = (
            hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        )

        self.assert_rejected(path, data)

    def test_pax_extension_rejected(self):

        path, data = self.build(
            target=NE,
            tar_format=tarfile.PAX_FORMAT,
        )

        self.assert_rejected(
            path,
            data,
            "UNSUPPORTED_TAR_EXTENSION",
        )

    def test_validation_does_not_extract(self):

        path, data = self.build()

        before = set(self.folder.iterdir())

        self.validate(path, data)

        self.assertEqual(
            before,
            set(self.folder.iterdir()),
        )


if __name__ == "__main__":
    unittest.main()
