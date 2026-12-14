"""Provision bounded temporary swap on an ephemeral GitHub-hosted Linux runner."""

import json
import os
from pathlib import Path
import shutil
import sys

from .build_inputs import ROOT, PRODUCER_VERSION
from .process import run

GIB = 1024 ** 3
MIB = 1024 ** 2
TARGET_SWAP = 8 * GIB
DISK_RESERVE = 20 * GIB
SWAP_DIRECTORY = Path("/var/tmp")
UNUSED_TOOLS = ("/usr/local/lib/android", "/usr/share/dotnet", "/opt/ghc",
                "/usr/local/.ghcup", "/opt/hostedtoolcache/CodeQL")


def memory():
    values = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        fields = line.split()
        if fields[0] in {"MemTotal:", "SwapTotal:"}:
            values[fields[0].rstrip(":")] = int(fields[1]) * 1024
    if set(values) != {"MemTotal", "SwapTotal"}:
        raise ValueError("Missing runner memory inventory")
    return values


def disk_inventory(paths, allocation_path, allocation_bytes):
    """Reserve build space once per filesystem, including the new swap allocation."""
    allocation_device = allocation_path.stat().st_dev
    filesystems = {}
    for path in paths:
        device = path.stat().st_dev
        free = shutil.disk_usage(path).free
        row = filesystems.setdefault(device, {"paths": [], "free_bytes": free})
        row["paths"].append(str(path))
        row["free_bytes"] = min(row["free_bytes"], free)
    for device, row in filesystems.items():
        required = DISK_RESERVE + (allocation_bytes if device == allocation_device else 0)
        row["required_bytes"] = required
        if row["free_bytes"] < required:
            raise ValueError(f"Insufficient disk space for swap and build reserve on {row['paths']}")
    return list(filesystems.values())


def prepare():
    if (sys.platform != "linux" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise ValueError("Swap preparation is restricted to ephemeral GitHub-hosted Linux runners")
    evidence = ROOT / "build/ci-resources.json"
    evidence.unlink(missing_ok=True)
    before = memory()
    if before["MemTotal"] < 14 * GIB:
        raise ValueError("The source build requires a runner with at least 14 GiB physical RAM")
    temporary = SWAP_DIRECTORY.resolve(strict=True)
    docker_directory = run("docker", "info", "--format", "{{.DockerRootDir}}").strip()
    if not Path(docker_directory).is_absolute():
        raise ValueError("Docker returned an invalid storage directory")
    docker_root = Path(docker_directory).resolve(strict=True)
    print("Disk usage before removing unused hosted-runner SDKs:", flush=True)
    print(run("df", "-h", str(ROOT), str(temporary), str(docker_root)), flush=True)
    # Match the established PPSv3 cu12/cu13 preparation; only these hosted SDKs are removed.
    run("sudo", "-n", "rm", "-rf", "--", *UNUSED_TOOLS, timeout=300)
    print("Disk usage after removing unused hosted-runner SDKs:", flush=True)
    print(run("df", "-h", str(ROOT), str(temporary), str(docker_root)), flush=True)
    # A swapfile header consumes a page; do not allocate another file for that difference.
    missing = 0 if before["SwapTotal"] >= TARGET_SWAP - MIB else TARGET_SWAP - before["SwapTotal"]
    allocation = ((missing + MIB - 1) // MIB + 1) * MIB if missing else 0
    disks = disk_inventory([ROOT, temporary, docker_root], temporary, allocation)
    if allocation:
        swapfile = temporary / "rustfs-build.swap"
        if swapfile.exists() or swapfile.is_symlink():
            raise ValueError("Refusing to overwrite an existing swap preparation path")
        # Noclobber protects the creation itself; preserve every existing host swap device.
        run("sudo", "-n", "sh", "-c", 'umask 077; set -C; : > "$1"', "sh", str(swapfile))
        run("sudo", "-n", "dd", "if=/dev/zero", "of=" + str(swapfile), "bs=1M",
            "count=" + str(allocation // MIB), "status=none", "conv=fsync", timeout=300)
        run("sudo", "-n", "mkswap", str(swapfile), timeout=60)
        run("sudo", "-n", "swapon", str(swapfile), timeout=60)
    after = memory()
    if after["SwapTotal"] < TARGET_SWAP - MIB:
        raise ValueError("Runner swap activation did not provide the required capacity")
    disk_inventory([ROOT, temporary, docker_root], temporary, 0)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "schema_version": 1, "producer_version": PRODUCER_VERSION,
        "physical_memory_bytes": after["MemTotal"], "swap_before_bytes": before["SwapTotal"],
        "swap_after_bytes": after["SwapTotal"], "swap_allocation_bytes": allocation,
        "disk_reserve_bytes": DISK_RESERVE, "disks_before": disks,
        "hosted_tool_cleanup_targets": list(UNUSED_TOOLS),
    }, indent=2) + "\n")
    print(f"Runner resources ready: {after['MemTotal']} RAM bytes, {after['SwapTotal']} swap bytes; "
          f"{DISK_RESERVE} free bytes reserved per build filesystem.", flush=True)


if __name__ == "__main__":
    prepare()
