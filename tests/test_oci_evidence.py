"""Exercise attestation retention and checksum validation without Docker."""

import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.oci_evidence import export_evidence, runtime_identity


class EvidenceTests(unittest.TestCase):
    def make_archive(self, root, corrupted=False, include_sbom=True, architecture="amd64", corrupt_config=False, duplicate_runtime=False):
        entries = {}

        def blob(document, media):
            data = json.dumps(document).encode()
            digest = hashlib.sha256(data).hexdigest()
            entries[f"blobs/sha256/{digest}"] = data
            return dict(digest="sha256:" + digest, size=len(data), mediaType=media)

        layers = [blob(dict(predicateType="https://slsa.dev/provenance/v1", predicate={"buildDefinition": {}}), "application/vnd.in-toto+json")]
        if include_sbom:
            layers.append(blob(dict(predicateType="https://spdx.dev/Document", predicate={"spdxVersion": "SPDX-2.3"}), "application/vnd.in-toto+json"))
        empty_config = blob({}, "application/vnd.oci.image.config.v1+json")
        manifest = blob(dict(schemaVersion=2, config=empty_config, layers=layers), "application/vnd.oci.image.manifest.v1+json")
        manifest.update(platform={"os": "unknown", "architecture": "unknown"},
                        annotations={"vnd.docker.reference.type": "attestation-manifest"})
        config = blob(dict(os="linux", architecture=architecture, config={"User": "10001:10001"}), "application/vnd.oci.image.config.v1+json")
        runtime = blob(dict(schemaVersion=2, config=config, layers=[]), "application/vnd.oci.image.manifest.v1+json")
        runtime["platform"] = {"os": "linux", "architecture": architecture}
        children = [runtime, manifest, *([runtime] if duplicate_runtime else [])]
        index = blob(dict(schemaVersion=2, manifests=children), "application/vnd.oci.image.index.v1+json")
        entries["index.json"] = json.dumps(dict(schemaVersion=2, manifests=[index])).encode()
        if corrupted:
            entries["blobs/sha256/" + layers[0]["digest"].split(":")[1]] = b"corrupted"
        if corrupt_config:
            entries["blobs/sha256/" + config["digest"].split(":")[1]] = b"corrupted"
        archive = root / "candidate.tar"
        with tarfile.open(archive, "w") as target:
            for name, data in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                target.addfile(info, io.BytesIO(data))
        return archive

    def test_original_attestation_statements_are_retained(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            export_evidence(self.make_archive(root), root)
            sbom = json.loads((root / "sbom.json").read_text())
            self.assertEqual(sbom[0]["predicate"]["spdxVersion"], "SPDX-2.3")
            self.assertTrue((root / "provenance.json").exists())

    def test_corrupted_attestation_stops_the_pipeline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "checksum"):
                export_evidence(self.make_archive(root, corrupted=True), root)

    def test_missing_sbom_cannot_be_claimed_as_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, "both SBOM and provenance"):
                export_evidence(self.make_archive(root, include_sbom=False), root)

    def test_empty_attestation_config_is_not_an_executable_platform(self):
        with tempfile.TemporaryDirectory() as temporary:
            index, config = runtime_identity(self.make_archive(Path(temporary)))
            self.assertRegex(index, r"^sha256:[0-9a-f]{64}$")
            expected = hashlib.sha256(json.dumps(dict(os="linux", architecture="amd64", config={"User": "10001:10001"})).encode()).hexdigest()
            self.assertEqual(config, "sha256:" + expected)

    def test_runtime_config_corruption_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, "checksum"):
            runtime_identity(self.make_archive(Path(temporary), corrupt_config=True))

    def test_unqualified_platform_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, "architecture"):
            runtime_identity(self.make_archive(Path(temporary), architecture="arm64"))

    def test_repeated_runtime_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, "Repeated"):
            runtime_identity(self.make_archive(Path(temporary), duplicate_runtime=True))
