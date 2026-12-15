"""Resolve one immutable build selection for local and CI consumers."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import tomllib

from .network import fetch, github_json, pages
from .process import run

ROOT = Path(__file__).resolve().parents[1]
PRODUCER_VERSION = "0.1.0"
# renovate: datasource=github-releases depName=rustfs/rustfs
RUSTFS_SERIES = "1.0"
RUSTFS_FLOOR = "1.0.7"
# renovate: datasource=github-releases depName=rustfs/cli
RC_VERSION = "0.1.38"
# renovate: datasource=github-releases depName=rustfs/console
CONSOLE_VERSION = "0.1.48"
# renovate: datasource=docker depName=ubuntu
UBUNTU_SERIES = "26.04"
# renovate: datasource=github-tags depName=rust-lang/rust
RUST_SERIES = "1.99"
PREFIX = "io.github.carvvf.rustfs-docker"
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
PATCHES = ROOT / "patches"
PATCH_NAME = re.compile(r"[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*\.patch")


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", value):
        raise ValueError("Expected a stable three-part version")
    return tuple(map(int, value.split(".")))


def select_release(releases, series=RUSTFS_SERIES, floor=RUSTFS_FLOOR):
    candidates = []
    for item in releases:
        if item.get("draft") or item.get("prerelease"):
            continue
        tag = item.get("tag_name", "").removeprefix("v")
        if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tag):
            parts = version(tag)
            if parts[:2] == tuple(map(int, series.split("."))) and parts >= version(floor):
                candidates.append((parts, item))
    if not candidates:
        raise ValueError("No stable release satisfies the approved series and floor")
    return max(candidates, key=lambda pair: pair[0])[1]


def source(repository, release):
    tag = release["tag_name"]
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("Prerelease source is not allowed")
    native = tag.removeprefix("v")
    version(native)
    commit, _ = github_json(f"https://api.github.com/repos/{repository}/commits/{tag}")
    revision = commit.get("sha", "")
    if not COMMIT.fullmatch(revision):
        raise ValueError("Expected a source commit")
    lock, _ = fetch(f"https://raw.githubusercontent.com/{repository}/{revision}/Cargo.lock")
    tomllib.loads(lock.decode())
    return {"repository": repository, "tag": tag, "version": native,
            "revision": revision, "lock_sha256": hashlib.sha256(lock).hexdigest()}


def native_patches(name, directory=PATCHES):
    """List reviewed native source patches for one component in application order."""
    folder = directory / name
    if not folder.is_dir():
        return []
    entries = sorted(path for path in folder.iterdir() if path.suffix == ".patch")
    for path in entries:
        if not path.is_file() or path.is_symlink() or not PATCH_NAME.fullmatch(path.name):
            raise ValueError(f"Invalid native patch entry: {name}/{path.name}")
    return [{"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in entries]


def image_digest(reference, *, appearing=False):
    value = json.loads(run("docker", "buildx", "imagetools", "inspect", reference,
                           "--format", "{{json .Manifest}}", transient=True,
                           expected_manifest=reference if appearing else None))
    digest = value.get("digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Image has no valid immutable digest")
    return digest


def resolve():
    rustfs_release = select_release(pages("https://api.github.com/repos/rustfs/rustfs/releases?per_page=100"))
    rc_release, _ = github_json(f"https://api.github.com/repos/rustfs/cli/releases/tags/v{RC_VERSION}")
    console, _ = github_json(f"https://api.github.com/repos/rustfs/console/releases/tags/v{CONSOLE_VERSION}")
    if console.get("draft") or console.get("prerelease") or console.get("tag_name") != "v" + CONSOLE_VERSION:
        raise ValueError("Unexpected console release")
    assets = [a for a in console["assets"] if a["name"] == f"rustfs-console-v{CONSOLE_VERSION}.zip"]
    if len(assets) != 1 or not re.fullmatch(r"sha256:[0-9a-f]{64}", assets[0].get("digest") or ""):
        raise ValueError("Console asset must have one published SHA-256 digest")
    console_url = assets[0]["browser_download_url"]
    if not console_url.startswith(f"https://github.com/rustfs/console/releases/download/v{CONSOLE_VERSION}/"):
        raise ValueError("Unexpected console asset identity")
    manifest, _ = fetch(f"https://static.rust-lang.org/dist/channel-rust-{RUST_SERIES}.toml")
    rust = tomllib.loads(manifest.decode())["pkg"]["rust"]
    rust_version = rust["version"].split()[0]
    if version(rust_version)[:2] != tuple(map(int, RUST_SERIES.split("."))):
        raise ValueError("Rust compiler is outside its approved line")
    compiler = rust["target"]["x86_64-unknown-linux-gnu"]
    inputs = {
        "schema_version": 1, "producer_version": PRODUCER_VERSION, "platform": "linux/amd64",
        "rustfs": {**source("rustfs/rustfs", rustfs_release), "patches": native_patches("rustfs")},
        "rc": {**source("rustfs/cli", rc_release), "patches": native_patches("rc")},
        "console": {"version": CONSOLE_VERSION, "url": console_url,
                    "sha256": assets[0]["digest"].removeprefix("sha256:")},
        "rust": {"version": rust_version, "url": compiler["xz_url"], "sha256": compiler["xz_hash"]},
        "ubuntu": {"series": UBUNTU_SERIES, "digest": image_digest("ubuntu:" + UBUNTU_SERIES)},
        "official_digest": image_digest("docker.io/rustfs/rustfs:" + rustfs_release["tag_name"]),
    }
    validate(inputs)
    return inputs


def validate(inputs):
    if (type(inputs.get("schema_version")) is not int or inputs["schema_version"] != 1
            or inputs.get("platform") != "linux/amd64"):
        raise ValueError("Unsupported build manifest; supported schema versions: 1")
    version(inputs.get("producer_version"))
    for name, repo in [("rustfs", "rustfs/rustfs"), ("rc", "rustfs/cli")]:
        component = inputs[name]
        version(component["version"])
        if (component["repository"] != repo or not COMMIT.fullmatch(component["revision"])
                or not SHA.fullmatch(component["lock_sha256"])
                or component["tag"].removeprefix("v") != component["version"]):
            raise ValueError("Invalid source identity")
        patches = component.get("patches")
        if not isinstance(patches, list):
            raise ValueError("Native patch list is missing")
        names = []
        for item in patches:
            if (not isinstance(item, dict) or set(item) != {"name", "sha256"}
                    or not isinstance(item["name"], str) or not PATCH_NAME.fullmatch(item["name"])
                    or not isinstance(item["sha256"], str) or not SHA.fullmatch(item["sha256"])):
                raise ValueError("Invalid native patch identity")
            names.append(item["name"])
        if names != sorted(set(names)):
            raise ValueError("Native patches must be unique and in application order")
    if (version(inputs["rustfs"]["version"])[:2] != tuple(map(int, RUSTFS_SERIES.split(".")))
            or version(inputs["rustfs"]["version"]) < version(RUSTFS_FLOOR)
            or inputs["rc"]["version"] != RC_VERSION or inputs["console"]["version"] != CONSOLE_VERSION
            or version(inputs["rust"]["version"])[:2] != tuple(map(int, RUST_SERIES.split(".")))):
        raise ValueError("Build manifest exceeds the approved version policy")
    for name in ["console", "rust"]:
        if not SHA.fullmatch(inputs[name]["sha256"]):
            raise ValueError("Invalid artifact checksum")
    if (not inputs["rust"]["url"].startswith("https://static.rust-lang.org/dist/")
            or not inputs["console"]["url"].startswith(f"https://github.com/rustfs/console/releases/download/v{CONSOLE_VERSION}/")):
        raise ValueError("Unexpected artifact URL")
    if inputs["ubuntu"]["series"] != UBUNTU_SERIES:
        raise ValueError("Unexpected Ubuntu release")
    for digest in [inputs["ubuntu"]["digest"], inputs["official_digest"]]:
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("Invalid image digest")


def fingerprint(inputs):
    validate(inputs)
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def next_version(native, tags):
    version(native)
    pattern = re.compile(re.escape(native) + r"-custom\.([1-9][0-9]*)")
    builds = [int(match[1]) for tag in tags if (match := pattern.fullmatch(tag))]
    return f"{native}-custom.{max(builds, default=0) + 1}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    content = json.dumps(resolve(), indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content)
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
