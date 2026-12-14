# Validation record

Validation performed on 2026-12-14. Local qualification, remote consumer tests
and unexecuted publication steps are distinguished below. This initial record
predates the first GitHub publication attempt; subsequent memory investigation
is tracked in [CI build memory qualification](ci-build-memory.md).

## Verified inputs and artifact

1. RustFS 1.0.7, commit `03c8a1733d57a6ffc3095f63f765d396f5d04a3a`.
2. rc 0.1.38, commit `196a5ae5d0a040cb1bf217e581da4d8219577305`.
3. Console 0.1.48, SHA-256 `c4b40fafc482d6874c5901cc1a17e8e3a4f722dea9a05b9b236b0add03594b20`.
4. Rust 1.99.1; Ubuntu 26.04, index
   `sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd`.
5. Official baseline index
   `sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c`.
6. Scanner `aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36`.
7. Final source-build recipe revision `d81c28e99b52ef3b96e608842c58b59fc3a1dc13`;
   subsequent documentation commits do not alter this recipe.
8. Candidate OCI index and loaded Docker image ID
   `sha256:a7994f573a7aa603579caad128ff0bd197f3e6958237ac6715cd4597e18d1ca2`.
9. Runtime configuration
   `sha256:bc51992e4c8b6afdc931251692f30b6f79ff3d141bdfdfec077e77c4f37247f5`.

The index, its verified configuration and the loaded image identity are recorded
separately in `build/runtime-identity.json`. Qualification uses the immutable
loaded ID. The OCI artifact retains BuildKit SBOM and provenance; original
statements were extracted to `build/sbom.json` and `build/provenance.json`.

## Completed local checks

1. 67 offline repository unit tests and 24 Trivy resolver regressions passed.
   Coverage includes bounded transfer/retry behavior, private request headers,
   unsafe archives, corrupted OCI descriptors, unsupported architectures,
   active Cargo vulnerability rebuild decisions, registry visibility, inventory
   completeness and retention boundaries.
2. Hadolint, ShellCheck and actionlint passed. Renovate 45.17.1 strict
   configuration validation and local extraction dry-run passed. Extraction
   verified the configured dependency managers without opening PRs or changing
   remote state; it does not validate authenticated release lookup or App setup.
3. Both RustFS and rc compiled from the verified sources with their original
   Cargo lockfiles and default features. The initial cold build took 52m23s;
   the final recipe was rebuilt successfully afterward. No native dependency
   override, server patch or optimization-profile shortcut was applied.
4. The hash-pinned AWS SDK client built successfully; pip dependency consistency
   verification passed inside its container. Host tooling used `/usr/bin/python3`
   3.12.3 with its standard library and Docker 29.10.2's containerd image store.
5. The official baseline had seven fixable HIGH finding instances in Alpine
   packages. The final candidate OCI scan and both verified Cargo inventories
   had zero HIGH/CRITICAL findings, including unfixed findings. Reports are
   `build/trivy-candidate.json` and `build/trivy-cargo.json`.
6. Native identity, non-root/read-only execution, verified TLS, embedded console,
   authenticated S3, multipart upload, IAM isolation, rc access, persistence and
   retained-volume migration passed. Final standard evidence:
   `reports/runtime/rustfs-qualify-b9d462599a90/`.
7. The final three-member EC:1 fixture passed rolling official-to-custom
   migration, reads through mixed versions, retained IAM credentials, degraded
   writes/restart, peer rejoin and automatic empty-drive reconstruction. Taking
   another original writer down then verified reconstructed shards. Degraded
   bucket deletion was correctly refused; after the missing participant returned,
   native receipt convergence progressed from `[3, 1, 3]` to `[0, 0, 0]`, followed
   by successful bucket deletion without repeated object deletes or forced heal.
   Final evidence: `reports/runtime/rustfs-qualify-d291439fa339/`. Both fixtures
   removed their own containers, networks and private credentials on completion.

The image scanner consumes the original extracted OCI layout, preserving its
manifest/blob bytes. Trivy supports OCI directories rather than OCI tar input;
see its [documented interface](https://trivy.dev/docs/dev/guide/target/container_image/#oci-layout).
Extraction rejects traversal, links and repeated members before writing files.
Incomplete scans remove stale reports and cannot pass the publication gate.

## Separate consumer integration

The integration on ailab03 is isolated in
`/home/carlo/ragtime-rustfs-image-integration`, branch
`feat/rustfs-custom-images`. Implementation commit `12a8994` selects custom
build numbers numerically, checks native/packaging identity and preserves existing
official image profiles. Documentation commit `e9fe25e` records qualification
and native deletion-recovery boundaries.

106 focused offline tests and Ruff checks passed in its own frozen-lock
`.venv-dev` environment. The original `/home/carlo/ragtime-rag-orch` checkout,
installed profiles and live cluster were not modified. These tests qualify
consumer selection/validation logic, not an installed-volume rollout.

## Pending acceptance and limits

GitHub-hosted CI, authenticated Renovate lookup/App execution, registry
promotion/rescan and retention execution
have not been exercised. No image publication, Git push, PR merge, installed-volume
migration or live-cluster update has been performed.

Configure `RENOVATE_APP_CLIENT_ID` and `RENOVATE_APP_PRIVATE_KEY` through the
repository's approved App setup, then exercise the feature-branch CI before
integration. Verify the first GHCR publication's visibility/access before the
orchestrator consumes it. Cold source compilation is substantial; runner disk,
cache capacity and wall-clock behavior still need qualification on GitHub.

BuildKit emitted two `InvalidDefaultArgInFrom` advisory messages because the
Dockerfile requires a base-image argument; the supported build tool supplied
the validated Ubuntu digest. These are unrelated to vulnerability findings.

A clean scan does not establish absence of flaws: Rust standard-library and
opaque bundled-asset coverage can be incomplete. Cargo lockfile scanning is
conservative and includes build/test dependencies. Isolated Docker processes on
one host do not certify physical node loss, Kubernetes placement or arbitrary
storage-format migrations. See [the runtime contract](runtime-contract.md).

Raw local evidence is under `build/` and `reports/`, outside version control.
The workflow retains its own allow-listed evidence when actually executed.
