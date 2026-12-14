"""Active Cargo findings participate in the same rebuild decision as OS findings."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_security_boundaries import manifest
from tools.build_inputs import PREFIX, fingerprint
from tools.pipeline import pipeline
from tools.report_policy import Finding


class PipelineDecisionTests(unittest.TestCase):
    def exercise(self, cargo_findings, *, inventory_error=None):
        document = manifest()
        labels = {PREFIX + ".inputs.sha256": fingerprint(document),
                  "org.opencontainers.image.revision": "a" * 40,
                  PREFIX + ".rustfs.lock_sha256": "b" * 64,
                  PREFIX + ".rc.lock_sha256": "b" * 64}

        def execute(*arguments, **kwargs):
            if arguments[:3] == ("git", "rev-parse", "HEAD"):
                return "a" * 40
            if arguments[:2] == ("docker", "inspect"):
                return json.dumps(labels)
            if arguments[:2] == ("docker", "pull"):
                return ""
            raise AssertionError(f"Unexpected external command: {arguments}")

        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {
            "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "carvvf/rustfs-docker",
            "GITHUB_REF": "refs/heads/master", "GITHUB_EVENT_NAME": "schedule",
        }), patch("tools.pipeline.ROOT", Path(temporary)), patch("tools.pipeline.os.chdir"), patch(
            "tools.pipeline.resolve", return_value=document
        ), patch("tools.pipeline.scanner", return_value="scanner"), patch(
            "tools.pipeline.package_tags", return_value=["latest"]
        ), patch("tools.pipeline.image_digest", return_value="sha256:" + "a" * 64), patch(
            "tools.pipeline.run", side_effect=execute
        ), patch("tools.pipeline.scan", side_effect=[[], cargo_findings]), patch(
            "tools.pipeline.cargo_inventory", side_effect=inventory_error
        ), patch("tools.pipeline.packages_changed", return_value=False), patch(
            "tools.pipeline.inputs_changed", return_value=False
        ), patch("tools.pipeline.gate"), patch("tools.pipeline.summary"), patch(
            "tools.pipeline.build", side_effect=RuntimeError("candidate build requested")
        ) as build:
            if inventory_error is not None:
                with self.assertRaisesRegex(ValueError, "inventory"):
                    pipeline("auto")
                build.assert_not_called()
            elif any(finding.fixed for finding in cargo_findings):
                with self.assertRaisesRegex(RuntimeError, "candidate build requested"):
                    pipeline("auto")
                build.assert_called_once()
            else:
                pipeline("auto")
                build.assert_not_called()

    def test_fixable_library_finding_rebuilds_an_unchanged_os_image(self):
        self.exercise([Finding("rustfs/Cargo.lock", "CVE-fixture", "crate", "1.0", "HIGH", "1.1")])

    def test_unfixed_library_finding_does_not_repeat_an_identical_build(self):
        self.exercise([Finding("rustfs/Cargo.lock", "CVE-fixture", "crate", "1.0", "HIGH", "")])

    def test_unreadable_inventory_never_becomes_a_clean_skip(self):
        self.exercise([], inventory_error=ValueError("Missing inventory identity"))
