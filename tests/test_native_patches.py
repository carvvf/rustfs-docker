"""Reviewed native patches stay verified, ordered, dependency-neutral and refreshed on drift."""

import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_security_boundaries import manifest
from tools.build import labels
from tools.build_inputs import PREFIX, fingerprint, native_patches, validate
from tools.source_build import apply_patches

ORIGINAL = "fn main() {\n    println!(\"upstream\");\n}\n"
PATCHED = "fn main() {\n    println!(\"patched\");\n}\n"


def git(*arguments, cwd):
    return subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout


class NativePatchInputTests(unittest.TestCase):
    def test_lists_patches_in_application_order_with_checksums(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "rustfs"
            folder.mkdir()
            (folder / "0002-second.patch").write_bytes(b"second")
            (folder / "0001-first.patch").write_bytes(b"first")
            (folder / "notes.md").write_text("ignored")
            self.assertEqual(native_patches("rustfs", Path(temporary)), [
                {"name": "0001-first.patch", "sha256": hashlib.sha256(b"first").hexdigest()},
                {"name": "0002-second.patch", "sha256": hashlib.sha256(b"second").hexdigest()},
            ])
            self.assertEqual(native_patches("rc", Path(temporary)), [])

    def test_rejects_unreviewable_patch_entries(self):
        for name in ["first.patch", "0001-Upper.patch", "0001-a_b.patch"]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary) / "rustfs"
                folder.mkdir()
                (folder / name).write_text("patch")
                with self.assertRaises(ValueError):
                    native_patches("rustfs", Path(temporary))
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "rustfs"
            folder.mkdir()
            (Path(temporary) / "outside").write_text("patch")
            (folder / "0001-link.patch").symlink_to(Path(temporary) / "outside")
            with self.assertRaises(ValueError):
                native_patches("rustfs", Path(temporary))

    def test_manifest_requires_valid_ordered_patch_identities(self):
        item = {"name": "0001-fix.patch", "sha256": "c" * 64}
        accepted = manifest()
        accepted["rustfs"]["patches"] = [item, {"name": "0002-fix.patch", "sha256": "d" * 64}]
        validate(accepted)
        self.assertNotEqual(fingerprint(accepted), fingerprint(manifest()))
        invalid = [None, [{"name": "fix.patch", "sha256": "c" * 64}], [{"name": "0001-fix.patch", "sha256": "C" * 64}],
                   [{**item, "url": "https://example.test"}], [item, item],
                   [{"name": "0002-fix.patch", "sha256": "c" * 64}, item]]
        for patches in invalid:
            with self.subTest(patches=patches):
                document = manifest()
                if patches is None:
                    del document["rc"]["patches"]
                else:
                    document["rustfs"]["patches"] = patches
                with self.assertRaises(ValueError):
                    validate(document)

    def test_labels_name_each_patch_or_none(self):
        document = manifest()
        document["rustfs"]["patches"] = [{"name": "0001-fix.patch", "sha256": "c" * 64}]
        result = labels(document, "1.0.7-local", "a" * 40)
        self.assertEqual(result[PREFIX + ".rustfs.patches"], "0001-fix.patch@sha256:" + "c" * 64)
        self.assertEqual(result[PREFIX + ".rc.patches"], "none")


class NativePatchApplicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.patches = self.root / "patches"
        self.source.mkdir()
        self.patches.mkdir()
        git("init", "--quiet", cwd=self.source)
        (self.source / "main.rs").write_text(ORIGINAL)
        (self.source / "Cargo.lock").write_text("lock\n")
        git("add", ".", cwd=self.source)
        git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test",
            "commit", "--quiet", "-m", "upstream", cwd=self.source)

    def patch(self, name, path, before, after):
        (self.source / path).write_text(after)
        body = git("diff", cwd=self.source)
        (self.source / path).write_text(before)
        (self.patches / name).write_text(body)
        return {"name": name, "sha256": hashlib.sha256(body.encode()).hexdigest()}

    def apply(self, *items):
        apply_patches({"tag": "1.0.7", "patches": list(items)}, self.source, self.patches)

    def test_applies_verified_patch(self):
        self.apply(self.patch("0001-fix.patch", "main.rs", ORIGINAL, PATCHED))
        self.assertEqual((self.source / "main.rs").read_text(), PATCHED)

    def test_rejects_checksum_mismatch_before_touching_source(self):
        item = self.patch("0001-fix.patch", "main.rs", ORIGINAL, PATCHED)
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            self.apply({**item, "sha256": "0" * 64})
        self.assertEqual((self.source / "main.rs").read_text(), ORIGINAL)

    def test_rejects_patch_already_contained_upstream(self):
        item = self.patch("0001-fix.patch", "main.rs", ORIGINAL, PATCHED)
        (self.source / "main.rs").write_text(PATCHED)
        with self.assertRaisesRegex(ValueError, "already contained upstream"):
            self.apply(item)

    def test_rejects_drifted_source(self):
        item = self.patch("0001-fix.patch", "main.rs", ORIGINAL, PATCHED)
        (self.source / "main.rs").write_text("fn main() {}\n")
        with self.assertRaisesRegex(ValueError, "does not apply"):
            self.apply(item)

    def test_rejects_dependency_changes(self):
        item = self.patch("0001-lock.patch", "Cargo.lock", "lock\n", "override\n")
        with self.assertRaisesRegex(ValueError, "dependency"):
            self.apply(item)
        self.assertEqual((self.source / "Cargo.lock").read_text(), "lock\n")


if __name__ == "__main__":
    unittest.main()
