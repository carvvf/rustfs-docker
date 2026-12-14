"""Test stable selection, compatibility guards and immutable release numbering."""

import unittest

from tools.build_inputs import next_version, select_release, version


class InputTests(unittest.TestCase):
    def test_ignores_preview_draft_other_line_and_old_patch(self):
        releases = [
            {"tag_name": "1.1.0-preview.1", "prerelease": True},
            {"tag_name": "1.0.99", "draft": True}, {"tag_name": "1.1.0"},
            {"tag_name": "1.0.6"}, {"tag_name": "1.0.7"}, {"tag_name": "1.0.8"},
        ]
        self.assertEqual(select_release(releases, "1.0", "1.0.7")["tag_name"], "1.0.8")

    def test_no_candidate_is_an_error(self):
        with self.assertRaises(ValueError):
            select_release([{"tag_name": "1.0.6"}], "1.0", "1.0.7")

    def test_custom_builds_are_numbered_numerically(self):
        self.assertEqual(next_version("1.0.7", ["1.0.7-custom.9", "1.0.7-custom.10",
                                                "1.0.8-custom.99", "latest"]), "1.0.7-custom.11")

    def test_bootstrap_release_starts_at_one(self):
        self.assertEqual(next_version("1.0.7", []), "1.0.7-custom.1")

    def test_version_rejects_nonstable_or_ambiguous_values(self):
        for value in ["1.0.7-preview", "1.0", "01.0.7", "1.0.7-custom.1", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                version(value)
