"""Scan an existing local image and its embedded Cargo lockfiles without rebuilding."""

import argparse

from .build_inputs import ROOT, PREFIX
import json
from .process import run
from .scan import cargo_inventory, gate, scan, scanner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="rustfs-custom:local")
    args = parser.parse_args()
    image = run("docker", "image", "inspect", args.image, "--format", "{{.Id}}").strip()
    directory = ROOT / "reports/trivy"
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / "local.tar"
    run("docker", "save", "--output", str(archive), image, timeout=600)
    trivy = scanner()
    findings = scan(archive, directory / "image.json", trivy, archive=True)
    labels = json.loads(run("docker", "inspect", image, "--format", "{{json .Config.Labels}}"))
    cargo_inventory(image, directory / "dependencies", {name: labels.get(PREFIX + f".{name}.lock_sha256") for name in ["rustfs", "rc"]})
    findings += scan(directory / "dependencies", directory / "cargo.json", trivy, filesystem=True)
    gate(findings, "Local image and Cargo inventories")


if __name__ == "__main__":
    main()
