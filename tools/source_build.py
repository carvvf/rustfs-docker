"""Compile verified upstream sources; do not resolve policy inside the builder."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

from .process import run as remote


def run(*arguments, cwd=None, timeout=300):
    subprocess.run(arguments, cwd=cwd, check=True, timeout=timeout)


def checkout(component, destination):
    run("git", "init", str(destination))
    run("git", "remote", "add", "origin", f"https://github.com/{component['repository']}.git", cwd=destination)
    remote("git", "-C", str(destination), "fetch", "--depth=1", "origin",
           "refs/tags/" + component["tag"], timeout=300, transient=True)
    run("git", "checkout", "--detach", "FETCH_HEAD", cwd=destination)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=destination, text=True).strip()
    if revision != component["revision"]:
        raise ValueError("Source tag moved after input resolution")
    verify(destination / "Cargo.lock", component["lock_sha256"])


def apply_patches(component, destination, directory):
    """Apply reviewed native patches; refuse drift, dependency edits and fixes already upstream."""
    for item in component["patches"]:
        patch = (directory / item["name"]).resolve()
        verify(patch, item["sha256"])
        paths = subprocess.check_output(["git", "apply", "--numstat", str(patch)],
                                        cwd=destination, text=True).splitlines()
        for line in paths:
            name = line.split("\t", 2)[-1]
            if Path(name).name in {"Cargo.toml", "Cargo.lock"} or name.startswith("."):
                raise ValueError(f"Native patch changes a dependency or repository file: {item['name']}")
        reverse = subprocess.run(["git", "apply", "--reverse", "--check", str(patch)], cwd=destination,
                                 capture_output=True, check=False)
        if reverse.returncode == 0:
            raise ValueError(f"Native patch is already contained upstream; remove it: {item['name']}")
        forward = subprocess.run(["git", "apply", "--check", str(patch)], cwd=destination,
                                 capture_output=True, text=True, check=False)
        if forward.returncode:
            raise ValueError(f"Native patch does not apply to {component['tag']}; refresh it: "
                             f"{item['name']}\n{forward.stderr}")
        run("git", "apply", str(patch), cwd=destination)
        print(f"Applied native patch {item['name']} to {component['tag']}", flush=True)


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch: {path.name}")


def unpack_console(archive, destination):
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            target = destination / item.filename
            if not target.resolve().is_relative_to(destination.resolve()) or item.external_attr >> 28 == 10:
                raise ValueError("Unsafe console archive entry")
        bundle.extractall(destination)
    if not (destination / "index.html").is_file():
        raise ValueError("Console archive lacks index.html at its expected root")


def main():
    print(f"Cargo compiler parallelism: {os.environ.get('CARGO_BUILD_JOBS', 'default')}", flush=True)
    inputs = json.loads(Path("/inputs/inputs.json").read_text())
    if inputs.get("schema_version") != 1 or inputs.get("platform") != "linux/amd64":
        raise ValueError("Unsupported build manifest; supported schema versions: 1")
    reported = subprocess.check_output(["rustc", "--version"], text=True).split()[1]
    if reported != inputs["rust"]["version"]:
        raise ValueError("Installed compiler differs from the verified input selection")
    output = Path("/output")
    output.mkdir(exist_ok=True)
    for name in ["rustfs", "rc"]:
        os.environ.pop("RUSTFS_BUILD_VERSION", None)
        component = inputs[name]
        source = Path("/src") / name
        source.mkdir(parents=True, exist_ok=True)
        checkout(component, source)
        apply_patches(component, source, Path("/inputs/patches") / name)
        if name == "rustfs":
            verify(Path("/inputs/console.zip"), inputs["console"]["sha256"])
            static = source / "rustfs/static"
            if static.exists():
                shutil.rmtree(static)
            static.mkdir(parents=True)
            unpack_console(Path("/inputs/console.zip"), static)
            console_legal = static / "legal"
            if not (console_legal / "LICENSE").is_file():
                raise ValueError("Verified console asset lacks its license")
            shutil.copytree(console_legal, output / "licenses/console")
            os.environ["RUSTFS_BUILD_VERSION"] = component["version"]
            run("cargo", "run", "--locked", "--bin", "gproto", cwd=source, timeout=900)
        run("cargo", "build", "--locked", "--release", "--target", "x86_64-unknown-linux-gnu", "--bin", name, cwd=source, timeout=10800)
        verify(source / "Cargo.lock", component["lock_sha256"])
        shutil.copy2(source / "target/x86_64-unknown-linux-gnu/release" / name, output / name)
        with (output / (name + "-cargo-metadata.json")).open("w") as stream:
            subprocess.run(["cargo", "metadata", "--locked", "--format-version", "1"], cwd=source,
                           stdout=stream, check=True, timeout=600)
        shutil.copy2(source / "Cargo.lock", output / (name + "-Cargo.lock"))
        licenses = output / "licenses" / name
        licenses.mkdir(parents=True)
        for license_file in source.iterdir():
            if license_file.is_file() and license_file.name.startswith(("LICENSE", "NOTICE", "COPYING")):
                shutil.copy2(license_file, licenses / license_file.name)
        if not any(licenses.iterdir()):
            raise ValueError(f"Missing upstream license: {name}")
        if name == "rustfs":
            shutil.copy2(source / "entrypoint.sh", output / "entrypoint.sh")
            shutil.copytree(source / "bootstrap", output / "bootstrap")


if __name__ == "__main__":
    main()
