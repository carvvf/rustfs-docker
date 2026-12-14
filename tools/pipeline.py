"""Resolve once, build once, qualify and promote the same immutable OCI artifact."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .build import SKOPEO, build
from .build_inputs import PREFIX, ROOT, fingerprint, image_digest, next_version, resolve
from .process import run
from .registry import IMAGE, package_tags
from .scan import cargo_inventory, gate, scan, scanner


def summary(message):
    print(message, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a") as stream:
            stream.write(message + "\n")


def verify_platform(reference, expected):
    if image_digest(reference, appearing=True) != expected:
        raise ValueError("Registry digest differs from the qualified OCI artifact")
    manifest = json.loads(run("docker", "buildx", "imagetools", "inspect", "--raw", reference,
                              transient=True, expected_manifest=reference))
    platforms = [row["platform"] for row in manifest.get("manifests", [])
                 if row.get("platform", {}).get("os") != "unknown"]
    if platforms != [{"architecture": "amd64", "os": "linux"}]:
        raise ValueError("Exactly one linux/amd64 runtime manifest is required")


def inputs_changed(revision, current):
    if revision == current:
        return False
    if not re.fullmatch(r"[0-9a-f]{40}", revision or ""):
        return True
    exists = subprocess.run(["git", "cat-file", "-e", revision + "^{commit}"], cwd=ROOT, capture_output=True, check=False)
    if exists.returncode:
        run("git", "-C", str(ROOT), "fetch", "--depth=1", "origin", revision, transient=True)
    paths = run("git", "-C", str(ROOT), "diff", "--name-only", revision, current).splitlines()
    return any(not (path in {"README.md", "AGENTS.md", "CLAUDE.md", "LICENSE", "renovate.json5"}
                       or path.startswith(("docs/", ".vscode/")) or path == ".github/workflows/renovate.yml") for path in paths)


def packages_changed(active):
    script = (ROOT / "scripts/package-update.sh").read_text()
    command = "cat >/tmp/package-update.sh; sh /tmp/package-update.sh apt-get update --error-on=any >/dev/null; apt-get -s upgrade"
    output = run("docker", "run", "--rm", "--user", "0:0", "--entrypoint", "/bin/sh", active,
                 "-ec", command, input=script, timeout=1800)
    return any(line.startswith("Inst ") for line in output.splitlines())


def pipeline(mode, force=False):
    if mode == "auto" and (
        os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REPOSITORY") != "carvvf/rustfs-docker"
        or os.environ.get("GITHUB_REF") != "refs/heads/master"
        or os.environ.get("GITHUB_EVENT_NAME") not in {"push", "schedule", "workflow_dispatch"}
    ):
        raise ValueError("Publication is restricted to trusted master workflows in carvvf/rustfs-docker")
    os.chdir(ROOT)
    directory = ROOT / "build"
    directory.mkdir(exist_ok=True)
    inputs = resolve()
    revision = run("git", "rev-parse", "HEAD").strip()
    trivy = scanner()
    summary(f"Scanner: {trivy}; immutable input fingerprint: {fingerprint(inputs)}")
    (directory / "scanner.json").write_text(json.dumps({"schema_version": 1, "producer_version": "0.1.0", "image": trivy}) + "\n")
    tags = package_tags() if mode == "auto" else []
    previous_image = "docker.io/rustfs/rustfs@" + inputs["official_digest"]
    if mode == "auto" and "latest" in tags:
        active = IMAGE + "@" + image_digest(IMAGE + ":latest")
        previous_image = active
        summary(f"Inspecting active artifact {active}")
        findings = scan(active, directory / "trivy-active.json", trivy)
        run("docker", "pull", "--platform", "linux/amd64", active, transient=True, timeout=600)
        labels = json.loads(run("docker", "inspect", active, "--format", "{{json .Config.Labels}}"))
        active_dependencies = directory / "active-dependencies"
        cargo_inventory(active, active_dependencies, {name: labels.get(PREFIX + f".{name}.lock_sha256") for name in ["rustfs", "rc"]})
        findings += scan(active_dependencies, directory / "trivy-active-cargo.json", trivy, filesystem=True)
        gate(findings, "Active image and Cargo inventories", observe=True)
        if not (force or any(f.fixed for f in findings) or labels.get(PREFIX + ".inputs.sha256") != fingerprint(inputs)
                or inputs_changed(labels.get("org.opencontainers.image.revision"), revision) or packages_changed(active)):
            gate(findings, "Active image")
            summary("Active image is current; no rebuild required.")
            return
    packaging = next_version(inputs["rustfs"]["version"], tags) if mode == "auto" else inputs["rustfs"]["version"] + "-check"
    candidate = build(inputs, directory, packaging, revision)
    findings = scan(directory / "candidate.oci.tar", directory / "trivy-candidate.json", trivy, archive=True)
    dependencies = directory / "dependencies"
    cargo_inventory(candidate, dependencies, {name: inputs[name]["lock_sha256"] for name in ["rustfs", "rc"]})
    cargo_findings = scan(dependencies, directory / "trivy-cargo.json", trivy, filesystem=True)
    findings += cargo_findings
    gate(findings, "Candidate image and Cargo inventories", observe=True)
    # Keep runtime qualification active even when the vulnerability gate blocks publication.
    run(sys.executable, "-m", "tests.runtime", "--image", candidate, "--previous-image", previous_image, timeout=1200)
    if mode == "auto" or os.environ.get("QUALIFY_CLUSTER") == "true":
        run(sys.executable, "-m", "tests.runtime", "--image", candidate, "--cluster", "--previous-image", previous_image, timeout=1800)
    gate(findings, "Qualified candidate", observe=mode == "auto")
    if any(f.fixed for f in findings):
        raise ValueError("Qualified candidate still has fixable HIGH/CRITICAL findings")
    if mode == "check":
        summary("Candidate passed qualification; publication is disabled.")
        return
    digest = json.loads((directory / "metadata.json").read_text())["containerimage.digest"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Build metadata lacks the candidate index digest")
    with tempfile.TemporaryDirectory(prefix="rustfs-registry-auth-") as temporary:
        auth = Path(temporary) / "config.json"
        token = os.environ["GH_TOKEN"]
        # Create credentials outside retained evidence; mount them read-only for promotion.
        import base64
        auth.write_text(json.dumps({"auths": {"ghcr.io": {"auth": base64.b64encode(
            f"{os.environ['GITHUB_ACTOR']}:{token}".encode()).decode()}}}))
        auth.chmod(0o600)
        publish(directory, packaging, digest, trivy, cargo_findings, auth)


def publish(directory, packaging, digest, trivy, cargo_findings, auth):
    release = IMAGE + ":" + packaging
    # Skopeo receives the file through a separate read-only mount; no secrets enter artifacts.
    def promote(source, target, immutable=False):
        if immutable and packaging in package_tags():
            verify_platform(target, digest)
            return
        run("docker", "run", "--rm", "-v", f"{directory}:/work:ro", "-v", f"{auth}:/auth.json:ro",
            "-e", "REGISTRY_AUTH_FILE=/auth.json", SKOPEO, "copy", "--all", "--preserve-digests",
            source, "docker://" + target, transient=True, timeout=1200, budget=3600, delay=60)
        verify_platform(target, digest)
    promote("oci-archive:/work/candidate.oci.tar", release, immutable=True)
    final = scan(IMAGE + "@" + digest, directory / "trivy-published.json", trivy, appearing=True)
    gate(final + cargo_findings, "Published image and Cargo inventories")
    promote("docker://" + IMAGE + "@" + digest, IMAGE + ":latest")
    summary(f"Published {release}@{digest}; latest points to the exact qualified OCI artifact.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "auto"])
    parser.add_argument("--force-rebuild", action="store_true")
    args = parser.parse_args()
    pipeline(args.mode, args.force_rebuild)


if __name__ == "__main__":
    main()
