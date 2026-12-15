"""Guard complete inventories, immutable identities and unsafe archive boundaries."""

import json
import io
from pathlib import Path
import subprocess
import tempfile
import tarfile
import unittest
from unittest.mock import patch
import zipfile

from tools.build_inputs import (validate, fingerprint, RUSTFS_SERIES, RUSTFS_FLOOR,
                                RC_VERSION, CONSOLE_VERSION, UBUNTU_SERIES, RUST_SERIES)
from tools.process import run
from tools.scan import scan, scanner_input
from tools.source_build import unpack_console


def manifest():
    def component(repository, tag):
        return {"repository": repository, "tag": tag, "version": tag.removeprefix("v"),
                "revision": "a" * 40, "lock_sha256": "b" * 64, "patches": []}
    native = RUSTFS_FLOOR if RUSTFS_FLOOR.startswith(RUSTFS_SERIES + ".") else RUSTFS_SERIES + ".0"
    return {"schema_version": 1, "producer_version": "0.1.0", "platform": "linux/amd64",
            "rustfs": component("rustfs/rustfs", native), "rc": component("rustfs/cli", "v" + RC_VERSION),
            "console": {"version": CONSOLE_VERSION, "url": f"https://github.com/rustfs/console/releases/download/v{CONSOLE_VERSION}/console.zip", "sha256": "c" * 64},
            "rust": {"version": RUST_SERIES + ".0", "url": "https://static.rust-lang.org/dist/rust.tar.xz", "sha256": "d" * 64},
            "ubuntu": {"series": UBUNTU_SERIES, "digest": "sha256:" + "e" * 64}, "official_digest": "sha256:" + "f" * 64}


class BoundaryTests(unittest.TestCase):
    def test_manifest_accepts_approved_inputs(self):
        validate(manifest())
        self.assertEqual(len(fingerprint(manifest())), 64)

    def test_unsupported_schema_and_wrong_architecture_fail(self):
        for field, value in [("schema_version", True), ("schema_version", 2), ("platform", "linux/arm64")]:
            document = manifest()
            document[field] = value
            with self.assertRaises(ValueError):
                validate(document)

    def test_source_and_version_substitution_fail(self):
        for field, value in [("repository", "other/project"), ("revision", "main"), ("version", "1.1.0")]:
            document = manifest()
            document["rustfs"][field] = value
            with self.assertRaises(ValueError):
                validate(document)

    def test_permanent_command_failure_is_not_replayed(self):
        with patch("tools.process.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "unauthorized")) as call:
            with self.assertRaises(subprocess.CalledProcessError):
                run("docker", "pull", "image", transient=True)
            self.assertEqual(call.call_count, 1)

    def test_terminal_command_diagnostics_remain_visible_with_retry_enabled(self):
        with patch("tools.process.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "unauthorized")), patch("tools.process.sys.stderr", new_callable=io.StringIO) as stderr:
            with self.assertRaises(subprocess.CalledProcessError):
                run("docker", "pull", "image", transient=True)
            self.assertIn("unauthorized", stderr.getvalue())

    def test_oci_scan_extracts_original_bytes_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "image.tar"
            entries = {"oci-layout": b'{"imageLayoutVersion":"1.0.0"}', "index.json": b'{"original": true}',
                       "blobs/sha256/" + "a" * 64: b"original layer"}
            with tarfile.open(archive, "w") as bundle:
                for name, value in entries.items():
                    member = tarfile.TarInfo(name)
                    member.size = len(value)
                    bundle.addfile(member, io.BytesIO(value))
            with scanner_input(archive, True) as layout:
                for name, value in entries.items():
                    self.assertEqual((layout / name).read_bytes(), value)
            self.assertFalse(layout.exists())

    def test_oci_scan_rejects_traversal_and_links_before_extraction(self):
        for unsafe in ["../escape", "blobs/sha256/link"]:
            with self.subTest(unsafe=unsafe), tempfile.TemporaryDirectory() as temporary:
                archive = Path(temporary) / "image.tar"
                with tarfile.open(archive, "w") as bundle:
                    bundle.addfile(tarfile.TarInfo("oci-layout"), io.BytesIO(b""))
                    member = tarfile.TarInfo(unsafe)
                    if unsafe.endswith("link"):
                        member.type = tarfile.SYMTYPE
                        member.linkname = "/etc/passwd"
                    bundle.addfile(member)
                with self.assertRaises(ValueError), scanner_input(archive, True):
                    pass
                report = Path(temporary) / "scan.json"
                report.write_text('{"stale":true}')
                with self.assertRaises(ValueError):
                    scan(archive, report, "scanner", archive=True)
                self.assertFalse(report.exists())

    def test_console_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "console.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../escape", "bad")
            with self.assertRaises(ValueError):
                unpack_console(archive, root / "static")

    def test_console_requires_expected_entrypoint(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "console.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("nested/index.html", "unexpected")
            with self.assertRaises(ValueError):
                unpack_console(archive, root / "static")

    def test_image_scan_rejects_missing_os_inventory_and_retains_no_partial_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "scan.json"
            report = {"SchemaVersion": 2, "Results": [{"Target": "binary", "Class": "lang-pkgs"}]}
            with patch("tools.scan.run", return_value=json.dumps(report)), self.assertRaises(ValueError):
                scan("example", target, "scanner")
            self.assertFalse(target.exists())

    def test_cargo_scan_requires_both_locks(self):
        with tempfile.TemporaryDirectory() as temporary:
            report = {"SchemaVersion": 2, "Results": [{"Target": "rustfs/Cargo.lock"}]}
            with patch("tools.scan.run", return_value=json.dumps(report)), self.assertRaises(ValueError):
                scan(temporary, Path(temporary) / "scan.json", "scanner", filesystem=True)
