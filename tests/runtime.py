"""Bounded Docker TLS, S3, IAM, persistence and three-member recovery qualification."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid

from tools.build_inputs import PATCH_NAME, PREFIX, ROOT, PRODUCER_VERSION, validate
from tools.process import run

CLIENT = "rustfs-qualification-client:local"

PATCH_ITEM = PATCH_NAME.pattern + r"@sha256:[0-9a-f]{64}"
PATCH_LABEL = rf"none|{PATCH_ITEM}(?:,{PATCH_ITEM})*"


def patch_label(value, required):
    """A candidate names its native patches; an older published image may lack the label."""
    if value is None:
        return not required
    return isinstance(value, str) and re.fullmatch(PATCH_LABEL, value) is not None


def native(image, upstream=None, candidate=True):
    """Verify native identity; only a candidate must carry the newest provenance labels."""
    if upstream is not None:
        validate(upstream)
        reference = "docker.io/rustfs/rustfs@" + upstream["official_digest"]
        if image != reference:
            raise ValueError("An upstream baseline must use the resolved official image digest")
        run("docker", "pull", "--platform", "linux/amd64", reference, transient=True, timeout=600)
    image = run("docker", "image", "inspect", image, "--format", "{{.Id}}").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("A resolved local image configuration is required")
    labels = json.loads(run("docker", "inspect", image, "--format", "{{json .Config.Labels}}"))
    if upstream is not None:
        output = run("docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop=ALL",
                     "--security-opt=no-new-privileges", "--entrypoint", "/bin/sh", image, "-ec",
                     'test "$(id -u):$(id -g)" = 10001:10001; command -v curl rc >/dev/null; rustfs --version')
        for expected in [upstream["rustfs"]["version"], upstream["rustfs"]["revision"]]:
            if expected not in output:
                raise ValueError("Official image does not match the resolved native source identity")
        return image
    expected = labels.get(PREFIX + ".rustfs.version", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", expected):
        raise ValueError("Image lacks a valid native RustFS version label")
    packaging = labels.get("org.opencontainers.image.version", "")
    if (not re.fullmatch(re.escape(expected) + r"-(?:local|check|custom\.[1-9][0-9]*)", packaging)
            or labels.get("org.opencontainers.image.source") != "https://github.com/carvvf/rustfs-docker"
            or not re.fullmatch(r"[0-9a-f]{40}", labels.get(PREFIX + ".rustfs.revision", ""))
            or not all(patch_label(labels.get(PREFIX + f".{name}.patches"), candidate)
                       for name in ["rustfs", "rc"])):
        raise ValueError("Image native and packaging provenance is missing or inconsistent")
    output = run("docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop=ALL",
                 "--security-opt=no-new-privileges", "--pids-limit=128", "--memory=256m",
                 "--entrypoint", "/bin/sh", image, "-ec",
                 'test "$(id -u):$(id -g)" = 10001:10001; command -v curl rc >/dev/null; rustfs --version; rc --version')
    if not re.search(r"\b" + re.escape(expected) + r"\b", output):
        raise ValueError("Native version differs from the upstream version label")
    rc_version = labels.get(PREFIX + ".rc.version", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", rc_version) or not re.search(
        r"\b" + re.escape(rc_version) + r"\b", output
    ):
        raise ValueError("Native rc version differs from its upstream version label")
    return image


def wait_ready(names, timeout=300):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready = True
        for name in names:
            result = subprocess.run(["docker", "exec", name, "curl", "--fail", "--silent", "--show-error",
                                     "--max-time", "4", "--cacert", "/tls/ca.crt",
                                     "https://127.0.0.1:9000/health/ready"],
                                    capture_output=True, timeout=10, check=False)
            ready = ready and result.returncode == 0
        if ready:
            return
        time.sleep(2)
    raise TimeoutError("RustFS dependency readiness barrier did not pass")


def certificate(root, directory, host):
    directory.mkdir()
    key, cert, csr = directory / "rustfs_key.pem", directory / "rustfs_cert.pem", directory / "request.csr"
    run("openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
        "-out", str(csr), "-subj", "/CN=" + host)
    extension = directory / "extensions.cnf"
    # Python 3.13 and later verify strictly by default: a certificate a CA issued names the
    # key that signed it, and its own key and uses.
    extension.write_text(
        f"subjectAltName=DNS:{host},IP:127.0.0.1\n"
        "extendedKeyUsage=serverAuth,clientAuth\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "subjectKeyIdentifier=hash\n"
        "authorityKeyIdentifier=keyid,issuer\n"
    )
    run("openssl", "x509", "-req", "-in", str(csr), "-CA", str(root / "ca.crt"),
        "-CAkey", str(root / "ca.key"), "-set_serial", str(secrets.randbits(64)),
        "-out", str(cert), "-days", "2", "-extfile", str(extension))
    shutil.copy2(root / "ca.crt", directory / "ca.crt")


def qualify(image, cluster=False, upstream=None, recovery=True, previous_image=None):
    image = native(image, upstream)
    starting_image = image
    if previous_image is not None:
        if upstream is not None:
            raise ValueError("Upstream baseline and custom upgrade qualification are separate operations")
        if previous_image.startswith("docker.io/rustfs/rustfs@"):
            starting_image = native(previous_image, json.loads((ROOT / "build/inputs.json").read_text()))
        else:
            if not re.fullmatch(r"ghcr\.io/carvvf/rustfs-docker@sha256:[0-9a-f]{64}", previous_image):
                raise ValueError("An upgrade baseline must be a pinned official or custom image")
            run("docker", "pull", "--platform", "linux/amd64", previous_image, transient=True, timeout=600)
            # Published images are immutable and may predate labels added later.
            starting_image = native(previous_image, candidate=False)
    run("docker", "build", "--pull", "-t", CLIENT, str(ROOT / "tests/client"), timeout=900)
    prefix = "rustfs-qualify-" + uuid.uuid4().hex[:12]
    names = [prefix + f"-{i}" for i in range(3 if cluster else 1)]
    hosts = [f"rustfs-{i}.fixture.test" for i in range(len(names))]
    evidence = ROOT / "reports/runtime" / prefix
    evidence.mkdir(parents=True, mode=0o775)
    access, secret, tenant_secret = secrets.token_hex(12), secrets.token_hex(32), secrets.token_hex(32)
    created = []
    network_created = False
    stage = "fixture-startup"
    launches = {}
    rewritten = False
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        private = Path(temporary)
        root = private / "fixture"
        root.mkdir(mode=0o755)
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(private / "ca.key"),
            "-out", str(private / "ca.crt"), "-days", "2", "-subj", "/CN=RustFS qualification CA",
            # Strict verification (Python 3.13 and later) refuses a CA without its key usage.
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        credentials = root / "credentials"
        credentials.mkdir()
        (credentials / "access").write_text(access)
        (credentials / "secret").write_text(secret)
        for i in range(len(names)):
            certificate(private, root / f"tls-{i}", hosts[i])
            (root / f"data-{i}").mkdir()
        run("docker", "run", "--rm", "--user", "0:0", "--network", "none", "--entrypoint", "/bin/sh",
            "-v", f"{root}:/fixture", image, "-ec",
            'chown -R 10001:10001 /fixture; find /fixture -type d -exec chmod 750 {} +; find /fixture -type f -exec chmod 440 {} +')
        try:
            run("docker", "network", "create", "--internal", "--label", "rustfs.qualification=" + prefix, prefix)
            network_created = True
            endpoints = [f"https://{host}:9000/data" for host in hosts]
            for i, name in enumerate(names):
                args = ["docker", "run", "-d", "--name", name, "--hostname", hosts[i],
                        "--label", "rustfs.qualification=" + prefix,
                        "--network", prefix, "--network-alias", hosts[i], "--read-only", "--cap-drop=ALL",
                        "--security-opt=no-new-privileges", "--pids-limit=512", "--memory=1g", "--cpus=1",
                        "--tmpfs", "/tmp:uid=10001,gid=10001,mode=700", "--tmpfs", "/logs:uid=10001,gid=10001,mode=700",
                        "-v", f"{root / f'data-{i}'}:/data", "-v", f"{root / f'tls-{i}'}:/tls:ro",
                        "-v", f"{credentials}:/run/credentials:ro",
                        "-e", "RUSTFS_TLS_PATH=/tls", "-e", "RUSTFS_OBS_METRICS_EXPORT_ENABLED=false",
                        "-e", "RUSTFS_OBS_TRACES_EXPORT_ENABLED=false", "-e", "RUSTFS_OBS_LOGS_EXPORT_ENABLED=false"]
                if cluster:
                    args += ["-e", "RUSTFS_ACCESS_KEY_FILE=/run/credentials/access", "-e", "RUSTFS_SECRET_KEY_FILE=/run/credentials/secret",
                             "-e", "RUSTFS_STARTUP_TOPOLOGY_WAIT_MODE=orchestrated", "-e", "RUSTFS_LOCAL_ENDPOINT_HOST=" + hosts[i],
                             "-e", "RUSTFS_STORAGE_CLASS_STANDARD=EC:1", "-e", "RUSTFS_STORAGE_CLASS_RRS=EC:1",
                             "--entrypoint", "rustfs", starting_image, "server", "--tls-path", "/tls", *endpoints]
                else:
                    args += ["-e", "RUSTFS_ACCESS_KEY", "-e", "RUSTFS_SECRET_KEY", starting_image, "rustfs", "server", "--tls-path", "/tls", "/data"]
                created.append(name)
                launches[name] = args
                run(*args, env=dict(os.environ, RUSTFS_ACCESS_KEY=access, RUSTFS_SECRET_KEY=secret))
            wait_ready(names)

            def probe(mode, member=0, count=24):
                nonlocal stage
                stage = f"{mode}:member-{member}"
                request = {"mode": mode, "endpoint": f"https://{hosts[member]}:9000", "access": access,
                           "secret": secret, "tenant_secret": tenant_secret, "count": count, "rewritten": rewritten}
                output = run("docker", "run", "--rm", "-i", "--network", prefix, "--read-only",
                             "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=256m",
                             "-v", f"{root / f'tls-{member}'}:/tls:ro", CLIENT,
                             input=json.dumps(request), timeout=300)
                with (evidence / "checks.jsonl").open("a") as stream:
                    stream.write(output.strip() + "\n")

            # A trusted CA must be required; accepting the fixture certificate without it is a failure.
            denied = subprocess.run(["docker", "exec", names[0], "curl", "--fail", "--max-time", "5",
                                     "https://127.0.0.1:9000/health/ready"], capture_output=True, check=False, timeout=10)
            if denied.returncode != 60:
                raise ValueError("Untrusted TLS certificate was not rejected")
            for path in ["/health/live", "/health", "/health/ready"]:
                run("docker", "exec", names[0], "curl", "--fail", "--silent", "--cacert", "/tls/ca.crt",
                    "--max-time", "5", "https://127.0.0.1:9000" + path)
            console = run("docker", "exec", names[0], "curl", "--fail", "--silent", "--show-error", "--cacert", "/tls/ca.crt",
                          "--max-time", "5", "https://127.0.0.1:9001/rustfs/console/")
            if "<html" not in console.lower():
                raise ValueError("The console route did not serve its embedded HTML")
            root_status = run("docker", "exec", names[0], "curl", "--silent", "--show-error", "--cacert", "/tls/ca.crt",
                              "--max-time", "5", "--output", "/dev/null", "--write-out", "%{http_code}",
                              "https://127.0.0.1:9001/")
            if root_status != "403":
                raise ValueError("The console listener did not protect its anonymous S3 root")
            probe("create")
            rc_environment = dict(os.environ, RC_HOST_fixture=f"https://{access}:{secret}@127.0.0.1:9000")
            run("docker", "exec", "-e", "RC_HOST_fixture", "-e", "SSL_CERT_FILE=/tls/ca.crt",
                "-e", "AWS_CA_BUNDLE=/tls/ca.crt", "-e", "HOME=/tmp", names[0],
                "rc", "ls", "fixture/qualification-data", env=rc_environment)
            probe("iam")
            if previous_image is not None:
                for member, name in enumerate(names):
                    stage = f"upgrade:member-{member}"
                    run("docker", "stop", name)
                    run("docker", "rm", name)
                    replacement = [image if argument == starting_image else argument for argument in launches[name]]
                    run(*replacement, env=dict(os.environ, RUSTFS_ACCESS_KEY=access, RUSTFS_SECRET_KEY=secret))
                    wait_ready(names)
                    if member == 0:
                        probe("rewrite", member)
                        rewritten = True
                    for reader in range(len(names)):
                        probe("read", reader)
                probe("tenant_read")
                run("docker", "exec", "-e", "RC_HOST_fixture", "-e", "SSL_CERT_FILE=/tls/ca.crt",
                    "-e", "AWS_CA_BUNDLE=/tls/ca.crt", "-e", "HOME=/tmp", names[0],
                    "rc", "ls", "fixture/qualification-data", env=rc_environment)
            run("docker", "restart", names[0])
            wait_ready(names)
            probe("read")
            if cluster and recovery:
                run("docker", "stop", names[2])
                run("docker", "network", "disconnect", prefix, names[2])
                run("docker", "restart", names[0])
                wait_ready(names[:2])
                probe("degraded")
                probe("read", 1, 32)
                run("docker", "network", "connect", "--alias", hosts[2], prefix, names[2])
                run("docker", "start", names[2])
                wait_ready(names)
                probe("read", 2, 32)
                run("docker", "stop", names[2])
                run("docker", "run", "--rm", "--user", "0:0", "--network", "none", "--entrypoint", "/bin/sh",
                    "-v", f"{root / 'data-2'}:/replacement", image, "-ec",
                    'find /replacement -mindepth 1 -delete')
                run("docker", "start", names[2])
                wait_ready(names)
                # Allow healing to settle, using read-only observations, never repeated writes.
                stage = "replacement-heal"

                def metadata(drive, directory):
                    return set(run("docker", "run", "--rm", "--user", "0:0", "--network", "none", "--entrypoint", "/bin/sh",
                                   "-v", f"{root / drive}:/drive:ro", image, "-ec",
                                   f'if [ -d /drive/{directory} ]; then cd /drive/{directory}; find . -name xl.meta; fi'
                                   ).splitlines())

                deadline = time.monotonic() + 300
                while True:
                    count = len(metadata("data-2", "qualification-data"))
                    # IAM writes require config/iam/format.json on a read quorum; a replacement
                    # must restore the system configuration as well as user objects.
                    missing = metadata("data-0", ".rustfs.sys/config") - metadata("data-2", ".rustfs.sys/config")
                    with (evidence / "replacement-heal.jsonl").open("a") as stream:
                        stream.write(json.dumps({"object_metadata": count, "missing_configuration": sorted(missing)}) + "\n")
                    if count >= 33 and not missing:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Replacement drive did not reconstruct its object shards and system configuration")
                    time.sleep(5)
                run("docker", "stop", names[1])
                wait_ready([names[0], names[2]])
                probe("read", 0, 32)
                probe("read", 2, 32)
                probe("delete_objects", count=32)
                probe("blocked_bucket_delete")
                run("docker", "start", names[1])
                wait_ready(names)
                stage = "delete-receipt-convergence"
                deadline = time.monotonic() + 300
                while True:
                    remaining = []
                    for name in names:
                        files = run("docker", "exec", name, "/bin/sh", "-ec",
                                    'if [ -d /data/qualification-data ]; then find /data/qualification-data -type f; fi')
                        remaining.append(len(files.splitlines()))
                    with (evidence / "delete-recovery.jsonl").open("a") as stream:
                        stream.write(json.dumps({"remaining_files": remaining}) + "\n")
                    if not any(remaining):
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Native delete receipts did not converge after every member returned")
                    time.sleep(5)
                probe("delete_bucket")
            else:
                probe("delete", count=24)
        except Exception as error:
            # Retain diagnostics and re-raise; never retry or downgrade a failed check.
            details = str(error)
            if isinstance(error, subprocess.CalledProcessError):
                details += "\n" + (error.stderr or error.stdout or "")
            details = details.replace(access, "[redacted]").replace(secret, "[redacted]").replace(tenant_secret, "[redacted]")
            (evidence / "result.json").write_text(json.dumps({
                "schema_version": 1, "producer_version": PRODUCER_VERSION,
                "passed": False, "cluster": cluster, "recovery": cluster and recovery, "image": image,
                "previous_image": previous_image,
                "upstream_baseline": upstream is not None, "failed_stage": stage,
                "error_type": type(error).__name__, "details": details,
            }, indent=2) + "\n")
            raise
        finally:
            for name in created:
                inspect = subprocess.run(["docker", "inspect", name], capture_output=True, text=True, timeout=30, check=False)
                if inspect.returncode:
                    if "No such object" in inspect.stderr or "No such container" in inspect.stderr:
                        continue
                    raise RuntimeError("Cannot establish fixture container identity during cleanup")
                container = json.loads(inspect.stdout)[0]
                if container["Config"].get("Labels", {}).get("rustfs.qualification") != prefix:
                    raise ValueError("Refusing to remove a container outside this fixture")
                identifier = container["Id"]
                result = subprocess.run(["docker", "logs", identifier], capture_output=True, text=True, timeout=30, check=False)
                files = subprocess.run(["docker", "exec", identifier, "/bin/sh", "-ec",
                                        'find /logs -type f -exec cat {} +'],
                                       capture_output=True, text=True, timeout=30, check=False)
                log = (result.stdout + result.stderr + files.stdout + files.stderr).replace(access, "[redacted]").replace(secret, "[redacted]").replace(tenant_secret, "[redacted]")
                (evidence / (name + ".log")).write_text(log)
                subprocess.run(["docker", "rm", "-f", identifier], capture_output=True, check=True, timeout=30)
            if network_created:
                run("docker", "network", "rm", prefix)
            run("docker", "run", "--rm", "--user", "0:0", "--network", "none", "--entrypoint", "/bin/sh",
                "-v", f"{root}:/fixture", image, "-ec", 'find /fixture -mindepth 1 -delete; chmod 755 /fixture')
    (evidence / "result.json").write_text(json.dumps({
        "schema_version": 1, "producer_version": PRODUCER_VERSION, "passed": True,
        "cluster": cluster, "recovery": cluster and recovery, "image": image,
        "previous_image": previous_image,
        "upstream_baseline": upstream is not None,
    }, indent=2) + "\n")
    print(f"Qualification passed; public evidence: {evidence}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="rustfs-custom:local")
    parser.add_argument("--cluster", action="store_true")
    parser.add_argument("--native-only", action="store_true")
    parser.add_argument("--upstream-baseline", action="store_true",
                        help="Diagnose the resolved official digest; this never qualifies a custom release")
    parser.add_argument("--previous-image", help="Pinned official/custom baseline for retained-volume upgrade qualification")
    args = parser.parse_args()
    if args.native_only and (args.cluster or args.previous_image):
        parser.error("Native-only checks cannot qualify a cluster or a volume upgrade")
    upstream = json.loads((ROOT / "build/inputs.json").read_text()) if args.upstream_baseline else None
    if upstream is not None:
        args.image = "docker.io/rustfs/rustfs@" + upstream["official_digest"]
    if args.native_only:
        native(args.image, upstream)
    else:
        qualify(args.image, args.cluster, upstream, previous_image=args.previous_image)


if __name__ == "__main__":
    main()
