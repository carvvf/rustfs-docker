"""Candidate images must name their native patches; older published images may predate the label."""

import json
import unittest
from unittest.mock import patch

from tests.runtime import native
from tools.build_inputs import PREFIX

IMAGE_ID = "sha256:" + "a" * 64


def labels(**extra):
    result = {PREFIX + ".rustfs.version": "1.0.7", PREFIX + ".rustfs.revision": "b" * 40,
              PREFIX + ".rc.version": "0.1.38", "org.opencontainers.image.version": "1.0.7-custom.1",
              "org.opencontainers.image.source": "https://github.com/carvvf/rustfs-docker"}
    result.update(extra)
    return result


def inspect(values):
    def execute(*arguments, **kwargs):
        if arguments[:3] == ("docker", "image", "inspect"):
            return IMAGE_ID
        if arguments[:2] == ("docker", "inspect"):
            return json.dumps(values)
        if arguments[:2] == ("docker", "run"):
            return "rustfs 1.0.7\nrc 0.1.38\n"
        raise AssertionError(f"Unexpected external command: {arguments}")
    return patch("tests.runtime.run", side_effect=execute)


class RuntimeIdentityTests(unittest.TestCase):
    def test_previous_image_without_patch_labels_is_accepted(self):
        with inspect(labels()):
            self.assertEqual(native("previous", candidate=False), IMAGE_ID)

    def test_candidate_without_patch_labels_is_rejected(self):
        with inspect(labels()), self.assertRaisesRegex(ValueError, "provenance"):
            native("candidate")

    def test_candidate_names_its_patches(self):
        named = {PREFIX + ".rustfs.patches": "0001-fix.patch@sha256:" + "c" * 64, PREFIX + ".rc.patches": "none"}
        with inspect(labels(**named)):
            self.assertEqual(native("candidate"), IMAGE_ID)

    def test_malformed_patch_label_is_rejected_on_any_image(self):
        malformed = {PREFIX + ".rustfs.patches": "fix.patch", PREFIX + ".rc.patches": "none"}
        for candidate in [True, False]:
            with self.subTest(candidate=candidate), inspect(labels(**malformed)), self.assertRaises(ValueError):
                native("image", candidate=candidate)


if __name__ == "__main__":
    unittest.main()
