"""Keep ephemeral resource provisioning fail-closed and isolated from local hosts."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from tools import ci_resources as resources


class ResourceTests(unittest.TestCase):
    @contextmanager
    def runner(self, before, after=None, *, inventory_error=None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "runner").mkdir()
            (root / "docker").mkdir()
            calls = []

            def execute(*args, **kwargs):
                calls.append(args)
                return str(root / "docker") if args[0] == "docker" else ""

            snapshots = [{"MemTotal": 16 * resources.GIB, "SwapTotal": value}
                         for value in [before, before if after is None else after]]
            with patch("tools.ci_resources.sys.platform", "linux"), patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
                                         "RUNNER_TEMP": str(root / "runner")}, clear=True), patch(
                "tools.ci_resources.ROOT", root
            ), patch("tools.ci_resources.memory", side_effect=snapshots), patch(
                "tools.ci_resources.run", side_effect=execute
            ), patch("tools.ci_resources.SWAP_DIRECTORY", root / "runner"), patch(
                "tools.ci_resources.disk_inventory", side_effect=inventory_error, return_value=[]
            ):
                yield root, calls

    def test_local_and_self_hosted_environments_cannot_mutate_host_resources(self):
        for environment in [{}, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "self-hosted"}]:
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True), patch(
                "tools.ci_resources.run"
            ) as command, self.assertRaises(ValueError):
                resources.prepare()
            command.assert_not_called()

    def test_insufficient_physical_memory_fails_before_privileged_commands(self):
        with self.runner(0), patch("tools.ci_resources.memory", return_value={"MemTotal": 8 * resources.GIB, "SwapTotal": 0}), patch(
            "tools.ci_resources.run"
        ) as command, self.assertRaisesRegex(ValueError, "physical RAM"):
            resources.prepare()
        command.assert_not_called()

    def test_existing_swap_capacity_is_preserved_without_reformatting(self):
        with self.runner(resources.TARGET_SWAP - 4096) as (root, calls):
            resources.prepare()
            evidence = json.loads((root / "build/ci-resources.json").read_text())
            self.assertEqual(evidence["swap_allocation_bytes"], 0)
            self.assertFalse(any("swapon" in c or "swapoff" in c or "mkswap" in c for c in calls))

    def test_only_the_swap_deficit_is_allocated_and_verified(self):
        with self.runner(4 * resources.GIB, resources.TARGET_SWAP) as (root, calls):
            resources.prepare()
            evidence = json.loads((root / "build/ci-resources.json").read_text())
            self.assertGreater(evidence["swap_allocation_bytes"], 4 * resources.GIB)
            self.assertLessEqual(evidence["swap_allocation_bytes"], 4 * resources.GIB + resources.MIB)
            self.assertEqual(evidence["swap_after_bytes"], resources.TARGET_SWAP)
            self.assertFalse(any("swapoff" in c for c in calls))

    def test_existing_file_is_not_overwritten(self):
        with self.runner(0, resources.TARGET_SWAP) as (root, calls):
            swapfile = root / "runner/rustfs-build.swap"
            swapfile.write_text("existing file")
            with self.assertRaisesRegex(ValueError, "overwrite"):
                resources.prepare()
            self.assertEqual(swapfile.read_text(), "existing file")
            self.assertFalse(any("dd" in c or "swapon" in c for c in calls))

    def test_insufficient_disk_prevents_swap_allocation(self):
        with self.runner(0, inventory_error=ValueError("Insufficient disk space")) as (_, calls):
            with self.assertRaisesRegex(ValueError, "disk space"):
                resources.prepare()
            self.assertFalse(any("dd" in c or "swapon" in c for c in calls))

    def test_failed_activation_cannot_report_success(self):
        with self.runner(0) as (root, _):
            (root / "build").mkdir()
            (root / "build/ci-resources.json").write_text('{"stale":true}')
            with self.assertRaisesRegex(ValueError, "required capacity"):
                resources.prepare()
            self.assertFalse((root / "build/ci-resources.json").exists())

    def test_shared_filesystem_reserves_space_for_both_swap_and_build_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            with patch("tools.ci_resources.shutil.disk_usage", return_value=SimpleNamespace(free=24 * resources.GIB)):
                inventory = resources.disk_inventory([path, path, path], path, 4 * resources.GIB)
            self.assertEqual(len(inventory), 1)
            with patch("tools.ci_resources.shutil.disk_usage", return_value=SimpleNamespace(free=23 * resources.GIB)):
                with self.assertRaisesRegex(ValueError, "disk space"):
                    resources.disk_inventory([path, path], path, 4 * resources.GIB)
