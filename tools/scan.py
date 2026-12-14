"""Scan complete image and Cargo inventories with the publication security gate."""

import json
import hashlib
from contextlib import contextmanager
from pathlib import Path
import re
import tarfile
import tempfile

from .build_inputs import ROOT, image_digest
from .process import run
from .report_policy import evaluate_findings, parse_findings


@contextmanager
def scanner_input(reference, archive):
    """Unpack OCI tar layouts without converting their content-addressed objects."""
    if not archive:
        yield reference
        return
    with tarfile.open(reference, "r") as bundle:
        if "oci-layout" not in bundle.getnames():
            yield reference  # Trivy directly supports Docker-save archives.
            return
        with tempfile.TemporaryDirectory(prefix="rustfs-oci-scan-") as temporary:
            seen = set()
            for member in bundle.getmembers():
                name = member.name.rstrip("/")
                directory = member.isdir() and name in {"blobs", "blobs/sha256"}
                regular = member.isfile() and (name in {"index.json", "oci-layout"}
                          or re.fullmatch(r"blobs/sha256/[0-9a-f]{64}", name))
                if name in seen or not (directory or regular):
                    raise ValueError("Unsafe or repeated OCI layout archive member")
                seen.add(name)
            bundle.extractall(temporary, filter="data")
            yield Path(temporary)


def cargo_inventory(image, directory, expected):
    """Extract both embedded lockfiles and verify the image's recorded identities."""
    for component in ["rustfs", "rc"]:
        digest = expected.get(component, "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Missing {component} lockfile identity")
        lock = run("docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "cat", image,
                   f"/usr/share/rustfs-build/{component}-Cargo.lock")
        if hashlib.sha256(lock.encode()).hexdigest() != digest:
            raise ValueError(f"Embedded {component} inventory differs from the verified lockfile")
        target = directory / component
        target.mkdir(parents=True, exist_ok=True)
        (target / "Cargo.lock").write_text(lock)


def scanner():
    selected = run("bash", str(ROOT / "scripts/trivy/resolve-version.sh")).strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", selected):
        raise ValueError("Invalid Trivy selection")
    reference = "aquasec/trivy:" + selected
    return reference + "@" + image_digest(reference)


def scan(reference, report, trivy, *, archive=False, filesystem=False, appearing=False):
    Path(report).unlink(missing_ok=True)
    with scanner_input(reference, archive) as selected:
        return _scan(selected, report, trivy, archive=archive, filesystem=filesystem, appearing=appearing)


def _scan(reference, report, trivy, *, archive, filesystem, appearing):
    cache = ROOT / ".cache/trivy"
    cache.mkdir(parents=True, exist_ok=True)
    args = ["docker", "run", "--rm", "-e", "TRIVY_DISABLE_TELEMETRY=true",
            "-e", "TRIVY_SKIP_VERSION_CHECK=true", "-e", "TRIVY_USERNAME", "-e", "TRIVY_PASSWORD",
            "-v", f"{cache}:/root/.cache/trivy"]
    if archive or filesystem:
        args += ["-v", f"{Path(reference).resolve()}:/input:ro"]
    args += [trivy, "fs" if filesystem else "image", "--format", "json", "--scanners", "vuln",
             "--severity", "HIGH,CRITICAL", "--timeout", "30m", "--exit-code", "0",
             "--db-repository", "ghcr.io/aquasecurity/trivy-db:2",
             "--db-repository", "mirror.gcr.io/aquasec/trivy-db:2"]
    if archive:
        args += ["--platform", "linux/amd64", "--input", "/input"]
    elif filesystem:
        args += ["/input"]
    else:
        args += ["--image-src", "remote", "--platform", "linux/amd64", reference]
    report = Path(report)
    raw = run(*args, transient=True, timeout=2100, budget=3600,
              expected_manifest=reference if appearing else None)
    result = json.loads(raw)
    findings = parse_findings(result, str(report))
    if not filesystem and (not isinstance(result.get("Metadata", {}).get("OS"), dict)
                           or not any(row.get("Class") == "os-pkgs" for row in result["Results"])):
        raise ValueError("Image scan lacks an operating-system inventory")
    if filesystem:
        targets = {Path(row["Target"]).as_posix().removeprefix("/input/") for row in result["Results"]}
        for component in ["rustfs", "rc"]:
            if not any(target.endswith(component + "/Cargo.lock") for target in targets):
                raise ValueError(f"Cargo scan lacks the {component} lockfile")
    partial = report.with_suffix(".partial")
    partial.write_text(raw)
    partial.replace(report)
    return findings


def gate(findings, context, *, observe=False):
    if evaluate_findings(findings, context, observe):
        raise ValueError("Fixable HIGH/CRITICAL vulnerabilities block publication")
