"""Retain original BuildKit SBOM and provenance statements from the OCI candidate."""

import hashlib
import json
import tarfile
import re


def runtime_identity(archive):
    """Verify the OCI descriptor graph and resolve exactly one amd64 configuration."""
    with tarfile.open(archive, "r") as bundle:
        configs, visited = [], set()

        def document(descriptor):
            digest = descriptor.get("digest", "")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise ValueError("Invalid OCI descriptor digest")
            member = bundle.extractfile("blobs/sha256/" + digest.removeprefix("sha256:"))
            if member is None:
                raise ValueError("OCI descriptor content is missing")
            data = member.read()
            if hashlib.sha256(data).hexdigest() != digest.removeprefix("sha256:") or len(data) != descriptor.get("size"):
                raise ValueError("OCI descriptor checksum or size mismatch")
            return json.loads(data)

        def visit(descriptor):
            digest = descriptor.get("digest")
            if digest in visited:
                raise ValueError("Repeated OCI manifest descriptor")
            if len(visited) >= 100:
                raise ValueError("Excessive OCI descriptor graph")
            visited.add(digest)
            value = document(descriptor)
            if value.get("schemaVersion") != 2:
                raise ValueError("Unsupported OCI manifest schema")
            if "manifests" in value:
                for child in value["manifests"]:
                    visit(child)
            elif "config" in value:
                config = document(value["config"])
                platform = descriptor.get("platform", {})
                if platform.get("os") == "unknown" and platform.get("architecture") == "unknown":
                    if (descriptor.get("annotations", {}).get("vnd.docker.reference.type") != "attestation-manifest"
                            or config and (config.get("os") != "unknown" or config.get("architecture") != "unknown")):
                        raise ValueError("Unexpected non-runtime manifest in OCI candidate")
                    return
                if config.get("os") != "linux" or config.get("architecture") != "amd64":
                    raise ValueError("Unexpected runtime architecture in OCI candidate")
                configs.append(value["config"]["digest"])
            else:
                raise ValueError("Incomplete OCI manifest")

        index_file = bundle.extractfile("index.json")
        if index_file is None:
            raise ValueError("OCI layout index is missing")
        index = json.load(index_file)
        if index.get("schemaVersion") != 2 or len(index.get("manifests", [])) != 1:
            raise ValueError("The OCI layout must identify one complete image index")
        top = index["manifests"][0]
        visit(top)
        if len(configs) != 1:
            raise ValueError("The candidate must contain exactly one linux/amd64 runtime")
        return top["digest"], configs[0]


def export_evidence(archive, destination):
    statements = []
    with tarfile.open(archive, "r") as bundle:
        def read(name):
            source = bundle.extractfile(name)
            if source is None:
                raise ValueError(f"Missing OCI evidence entry: {name}")
            return source.read()

        visited = set()

        def visit(descriptor):
            digest = descriptor["digest"]
            algorithm, value = digest.split(":", 1)
            if algorithm != "sha256":
                raise ValueError("SHA-256 OCI descriptors are required")
            if digest in visited:
                return
            visited.add(digest)
            media = descriptor["mediaType"]
            if media.startswith(("application/vnd.oci.image.layer.", "application/vnd.docker.image.rootfs.")):
                return
            data = read(f"blobs/sha256/{value}")
            if hashlib.sha256(data).hexdigest() != value:
                raise ValueError("OCI evidence checksum mismatch")
            document = json.loads(data)
            if "predicateType" in document:
                statements.append(document)
            for key in ["manifests", "layers"]:
                for child in document.get(key, []):
                    visit(child)

        for descriptor in json.loads(read("index.json"))["manifests"]:
            visit(descriptor)
    sbom = [s for s in statements if "spdx.dev/Document" in s["predicateType"]]
    provenance = [s for s in statements if "slsa.dev/provenance" in s["predicateType"]]
    if not sbom or not provenance:
        raise ValueError("The OCI candidate must contain both SBOM and provenance attestations")
    for name, documents in [("sbom", sbom), ("provenance", provenance)]:
        (destination / f"{name}.json").write_text(json.dumps(documents, indent=2) + "\n")
