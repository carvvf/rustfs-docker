"""Prepare verified artifacts and construct one qualified OCI build input set."""

from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
import time
import subprocess
import re

from .build_inputs import PREFIX, ROOT, fingerprint, validate
from .network import fetch
from .oci_evidence import export_evidence, runtime_identity
from .process import run

LOCAL_IMAGE = "rustfs-custom:local"
SKOPEO = "quay.io/skopeo/stable:v1.25.1"


def prepare(inputs, directory):
    validate(inputs)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    for component, filename in [("rust", "rust.tar.xz"), ("console", "console.zip")]:
        target = directory / filename
        expected = inputs[component]["sha256"]
        if target.exists():
            with target.open("rb") as cached:
                if hashlib.file_digest(cached, "sha256").hexdigest() == expected:
                    continue
        body, _ = fetch(inputs[component]["url"], limit=1024 * 1024 * 1024)
        if hashlib.sha256(body).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {component}")
        partial = target.with_suffix(target.suffix + ".partial")
        partial.write_bytes(body)
        partial.replace(target)


def labels(inputs, packaging, revision):
    result = {
        "org.opencontainers.image.title": "RustFS custom image",
        "org.opencontainers.image.description": "RustFS and rc rebuilt from verified sources on Ubuntu 26.04",
        "org.opencontainers.image.source": "https://github.com/carvvf/rustfs-docker",
        "org.opencontainers.image.version": packaging,
        "org.opencontainers.image.revision": revision,
        "org.opencontainers.image.created": datetime.now(timezone.utc).isoformat(),
        "org.opencontainers.image.licenses": "Apache-2.0",
        f"{PREFIX}.inputs.sha256": fingerprint(inputs),
        f"{PREFIX}.ubuntu.digest": inputs["ubuntu"]["digest"],
        f"{PREFIX}.official.digest": inputs["official_digest"],
        f"{PREFIX}.rust.version": inputs["rust"]["version"],
        f"{PREFIX}.console.version": inputs["console"]["version"],
    }
    for name in ["rustfs", "rc"]:
        for field in ["version", "revision", "lock_sha256"]:
            result[f"{PREFIX}.{name}.{field}"] = inputs[name][field]
        result[f"{PREFIX}.{name}.patches"] = ",".join(
            f"{item['name']}@sha256:{item['sha256']}" for item in inputs[name]["patches"]) or "none"
    return result


def build(inputs, directory, packaging, revision):
    status = json.loads(run("docker", "info", "--format", "{{json .DriverStatus}}"))
    if ["driver-type", "io.containerd.snapshotter.v1"] not in status:
        raise ValueError("Enable Docker's containerd image store before building and qualifying OCI artifacts")
    prepare(inputs, directory)
    builder = os.environ.get("BUILDX_BUILDER") or "rustfs-source-builder"
    if builder not in run("docker", "buildx", "ls", "--format", "{{.Name}}").splitlines():
        run("docker", "buildx", "create", "--name", builder, "--driver", "docker-container")
    args = ["docker", "buildx", "build", "--builder", builder, "--platform", "linux/amd64", "--pull",
            "--provenance=mode=max", "--sbom=true", "--tag", LOCAL_IMAGE,
            "--metadata-file", str(directory / "metadata.json"),
            "--output", f"type=oci,dest={directory / 'candidate.oci.tar'}",
            "--build-arg", "UBUNTU_IMAGE=ubuntu@" + inputs["ubuntu"]["digest"],
            "--build-arg", f"CACHEBUST={time.time_ns()}"]
    if os.environ.get("GITHUB_ACTIONS") == "true":
        args += ["--cache-from", "type=gha,scope=rustfs-amd64", "--cache-to", "type=gha,mode=max,scope=rustfs-amd64"]
    for key, value in labels(inputs, packaging, revision).items():
        args += ["--label", f"{key}={value}"]
    # Leave time for scans, runtime qualification and evidence before CI's outer deadline.
    subprocess.run([*args, str(ROOT)], check=True, timeout=14400)
    export_evidence(directory / "candidate.oci.tar", directory)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # Cache mounts are not part of the OCI artifact or the exported GHA layer cache.
        # The ephemeral runner no longer needs them after this one source build.
        run("docker", "buildx", "prune", "--builder", builder, "--filter", "type=exec.cachemount", "--force", timeout=300)
    run("docker", "load", "--input", str(directory / "candidate.oci.tar"), timeout=600)
    metadata = json.loads((directory / "metadata.json").read_text())
    index_digest, expected = runtime_identity(directory / "candidate.oci.tar")
    if metadata.get("containerimage.digest") != index_digest:
        raise ValueError("Build metadata differs from the verified OCI index")
    actual = run("docker", "image", "inspect", LOCAL_IMAGE, "--format", "{{.Id}}").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", expected) or actual != index_digest:
        raise ValueError("Loaded runtime image differs from the verified OCI candidate index")
    (directory / "runtime-identity.json").write_text(json.dumps({
        "schema_version": 1, "producer_version": inputs["producer_version"],
        "index_digest": index_digest, "configuration_digest": expected, "loaded_image_id": actual,
    }, indent=2) + "\n")
    return actual


def main():
    from .build_inputs import resolve
    argparse.ArgumentParser(description=__doc__).parse_args()
    inputs = resolve()
    revision = run("git", "-C", str(ROOT), "rev-parse", "HEAD").strip()
    build(inputs, ROOT / "build", inputs["rustfs"]["version"] + "-local", revision)
    print(f"Built {LOCAL_IMAGE}; run the qualification pipeline before publication.")


if __name__ == "__main__":
    main()
