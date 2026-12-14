"""An unavailable or unauthorized registry is never a bootstrap signal."""

import io
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from tools.registry import NAME, package_tags
from tools.pipeline import publish
from tools.process import transient_failure


class RegistryTests(unittest.TestCase):
    def request_error(self, status, code):
        return urllib.error.HTTPError("https://ghcr.io", status, "failed", {},
                                      io.BytesIO(json.dumps({"errors": [{"code": code}]}).encode()))

    def test_only_authoritative_first_page_name_unknown_bootstraps(self):
        with patch("tools.registry.github_headers", return_value={"Authorization": "Bearer fixture"}), patch(
            "tools.registry.registry_json", side_effect=[({"token": "fixture"}, {}), self.request_error(404, "NAME_UNKNOWN")]
        ):
            self.assertEqual(package_tags(), [])

    def test_outage_and_denial_do_not_bootstrap(self):
        for status, code in [(503, "UNAVAILABLE"), (401, "UNAUTHORIZED"), (404, "OTHER")]:
            with self.subTest(status=status), patch("tools.registry.github_headers", return_value={"Authorization": "Bearer fixture"}), patch(
                "tools.registry.registry_json", side_effect=[({"token": "fixture"}, {}), self.request_error(status, code)]
            ), self.assertRaises(urllib.error.HTTPError):
                package_tags()

    def test_later_page_not_found_does_not_discard_successful_pages(self):
        replies = [({"token": "fixture"}, {}), ({"name": NAME, "tags": ["latest"]},
                    {"Link": f'</v2/{NAME}/tags/list?n=100&last=latest>; rel="next"'}), self.request_error(404, "NAME_UNKNOWN")]
        with patch("tools.registry.github_headers", return_value={"Authorization": "Bearer fixture"}), patch(
            "tools.registry.registry_json", side_effect=replies
        ), self.assertRaises(urllib.error.HTTPError):
            package_tags()

    def test_existing_immutable_tag_with_other_digest_is_never_copied(self):
        with tempfile.TemporaryDirectory() as temporary, patch("tools.pipeline.package_tags", return_value=["1.0.7-custom.1"]), patch(
            "tools.pipeline.verify_platform", side_effect=ValueError("different digest")
        ), patch("tools.pipeline.run") as copy:
            with self.assertRaisesRegex(ValueError, "different digest"):
                publish(Path(temporary), "1.0.7-custom.1", "sha256:" + "a" * 64, "scanner", [], Path("auth"))
            copy.assert_not_called()

    def test_only_a_known_just_pushed_manifest_can_retry_visibility(self):
        reference = "ghcr.io/carvvf/rustfs-docker@sha256:" + "a" * 64
        message = reference + ": not found"
        self.assertFalse(transient_failure(message))
        self.assertTrue(transient_failure(message, reference))
        self.assertFalse(transient_failure("unauthorized: " + message, reference))
        self.assertFalse(transient_failure("Trivy database MANIFEST_UNKNOWN", reference))
