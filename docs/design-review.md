# Bootstrap design review snapshot

Historical analysis recorded before implementation on 2026-12-14.
Use the repository README for current behavior and validation status.

# rustfs-docker

Security-refreshed RustFS container packaging for `ragtime-rag-orch`.
The intended image name is `ghcr.io/carvvf/rustfs-docker`.

## Bootstrap status

This repository currently provides agent instructions, this design README and
an Apache-2.0 license. It does **not** yet contain a Dockerfile, executable build
tooling, VS Code tasks, tests, Renovate configuration or GitHub Actions workflows.
No custom image has been built, scanned, published or qualified by this repository.
Everything below describing future behavior is a proposal requiring review before
implementation; it is not a record of approved version or compatibility changes.

The goal is to rebuild more frequently than the upstream image publication cycle,
so available security fixes reach consumers sooner. Rebuilding cannot guarantee
that every vulnerability has a fix or that a scanner detects every vulnerable
component. Publication and downstream deployment are separate operations.

## Reference repositories

The design review used the sibling `pgsql-docker`, `qdrant-docker` and
`rabbitmq-docker` checkouts on 2026-12-14.

| Concern | Primary reference | Reuse and adaptation |
| --- | --- | --- |
| Pipeline structure | RabbitMQ `tools/pipeline.py`, `tools/build_inputs.py`, `ci.yml` | Shared local/CI orchestration, resolve once, OCI candidate qualification, digest promotion |
| Rust compilation | Qdrant `Dockerfile`, `tools/lib/build_inputs.sh` | Source revision checks, Rust builder/cache organization and embedded dependency inventory; do not copy product features or release lines |
| Daily security refresh | PostgreSQL and Qdrant `scan-active-image.yml` | Scan active image, detect source/base/package/input drift and rebuild when needed |
| Consumer qualification | PostgreSQL and RabbitMQ `tests/test-orchestrator-qualification.sh` | Reproduce the actual orchestrator checks before publication |
| Developer tasks | RabbitMQ `.vscode/tasks.json` | Shared pipeline entrypoint, containerized linters and focused policy tests |
| Dependency maintenance | All three `renovate.json5` and `renovate.yml` | Separate daily patch refresh from reviewed line changes; validate with the same Renovate release |
| Network resilience | Shared shell retry pattern, RabbitMQ `tools/transient.py`, all three Trivy catalog fetchers | Reuse tested behavior selectively, with operation-specific failure classification |

RabbitMQ's consolidated pipeline is the clearest starting point for avoiding
separate local, PR and publication implementations. PostgreSQL's parallel-major
support is not automatically suitable for RustFS. Qdrant supplies Rust build
experience, but its runtime distribution and upgrade policy are separate decisions.
These are existing architectural patterns, not a proposal for a custom framework.

## Upstream findings and packaging options

The upstream [security policy](https://github.com/rustfs/rustfs/blob/main/SECURITY.md)
currently supports only the latest release and explicitly excludes versions below
1.0. It does not promise maintenance of multiple minor lines. Recheck that policy
when implementing or changing release selection.

On 2026-12-14 the GitHub release API listed stable
[1.0.7](https://github.com/rustfs/rustfs/releases/tag/1.0.7), published 2026-11-26,
and a newer `1.1.0-preview.1` marked as a prerelease, published 2026-12-13.
This is an inspection snapshot, not a permanent pin or an upgrade authorization.
The resolver must filter drafts/prereleases explicitly and paginate releases;
using the first result can select a preview.

The tagged [production recipe](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)
packages checksum-verified musl executables for amd64/arm64 on Alpine and includes
an independently selected `rc` client. Its
[entrypoint](https://github.com/rustfs/rustfs/blob/1.0.7/entrypoint.sh) is part of
runtime behavior. The separate
[source recipe](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile.source) is
explicitly intended for local development; it is useful evidence, not an already
qualified production source-build recipe.

1. **Prebuilt executable with refreshed runtime:** closest to upstream production
   packaging, with lower build cost. It can remove fixable distribution-package
   findings, but cannot repair crates or other libraries compiled into RustFS or
   `rc`. Select both executables explicitly, verify checksums, and preserve the
   tagged entrypoint/bootstrap assets. Do not resolve `rc:latest` during a build.
2. **Verified source build with refreshed runtime:** offers control over compiler
   and embedded dependencies, at higher build and qualification cost. A new
   compiler alone does not update locked crate versions. Retain the reviewed
   Cargo.lock and features, inventory console/static assets and native libraries,
   and propose any crate override separately with regression evidence. Validate
   libc/linking, CPU requirements and console behavior before choosing a base.
3. **Recommended decision process:** measure the official image and both dependency
   inventories first, then choose the least complex route that addresses the
   actual findings. A production source build may be necessary for embedded
   dependency fixes; an OS-only rebuild must not be presented as fixing those.
   No base distribution, compiler version or dependency override is approved here.

## Downstream contract: ragtime-rag-orch

Read-only inspection used passwordless SSH to `ailab03`, checkout
`/home/carlo/ragtime-rag-orch`, commit
`4ce5c23dfbfcf2750825046744d6c1a77f1872f3`. Its working tree was clean at inspection.
No orchestrator files, runtime resources or installation state were changed.

1. `src/ragtime_rag_orch/container_image_policy_service.py` currently selects
   `docker.io/rustfs/rustfs` with strategy `patch` and series `(1, 0)`. It accepts
   stable `X.Y.Z` tags for that strategy, excluding custom suffixes.
2. `container_image_registry.py` derives the selected version from non-`latest`
   tags. `native_image_qualification.py` executes `/bin/sh`, requires `curl`,
   and compares `rustfs --version` with the full selected RustFS version. A tag
   such as `1.0.7-custom.1` would therefore need deliberate native-version
   normalization as well as compatible selection. Merely changing the registry
   is insufficient. OCI labels must distinguish upstream and packaging versions.
3. `rustfs_cluster_profile.py` runs three members with one `/data` drive each,
   EC:1 and quorum two, UID/GID `10001:10001`, read-only root, no capabilities
   and no privilege escalation. Writable `/logs` and `/tmp`, read-only `/tls`
   and credential files are mounted. It directly executes `rustfs server
   --tls-path /tls` with the ordered HTTPS peer endpoints, bypassing ENTRYPOINT.
4. The cluster uses `RUSTFS_ACCESS_KEY_FILE`, `RUSTFS_SECRET_KEY_FILE`,
   `RUSTFS_STARTUP_TOPOLOGY_WAIT_MODE=orchestrated`,
   `RUSTFS_LOCAL_ENDPOINT_HOST` and both storage classes set to `EC:1`.
   TLS-verified `/health/ready` and `/health/live` probes use curl on port 9000;
   the console uses port 9001. The single-instance chart also uses environment
   credentials, `/health`, the image entrypoint and observability export opt-outs.
5. The consumer uses authenticated S3 and RustFS-specific IAM/admin APIs,
   including `/rustfs/admin/v3/info` and
   `/rustfs/admin/v4/heal/replacement-recovery`. S3 compatibility alone does not
   prove tenant provisioning or recovery compatibility.
6. Existing `docs/rustfs_cluster_compatibility.md` records qualified upstream
   experiments with 1.0.3 and 1.0.7. Those results do not qualify a custom rebuild.
   Reuse fixture structure and bounded readiness barriers; do not hide startup
   ordering problems by repeating failed PUT operations.

Adoption needs a separately reviewed orchestrator change for repository identity,
custom tag selection, native version parsing and retained installation profiles.
Migration must preserve resolved digests and volumes, qualify updates from the
installed release, and retain recovery evidence. Keep rollout operator-controlled;
an image rollback is safe only when the on-disk format remains compatible.

## Proposed update and Renovate policy

| Input | Routine security refresh after policy approval | Review boundary |
| --- | --- | --- |
| RustFS | New stable patch within the approved minor, excluding previews | Each new minor/major; coordinate consumer support and storage upgrade tests |
| Distribution | Current digest and package fixes within the approved release | New distribution release, libc or package policy |
| Rust toolchain, if source-built | Verified patch within an approved compiler line | Compiler line, target/features and MSRV compatibility |
| Cargo dependencies | Reviewed lockfile; no unbounded cargo update | Explicit dependency changes, checksums and runtime regressions |
| rc and console assets | Verified compatible release inputs | Independent version changes and bootstrap/UI compatibility |
| Trivy | Newest patch within the approved line and floor | New line; rerun report-policy/resolver regression cases |
| Actions, Renovate, lint/test tools | Digest/version-pinned dependencies | Renovate PR with validation and candidate qualification; no automerge |

A daily resolver and Renovate must not compete over the same patch pins. Keep
one source of truth per selection policy and record the actual resolved versions
and digests in each run. Minor/major transitions should appear as distinct
Dependency Dashboard approvals and PRs. Infrastructure tool updates can share a
cumulative PR where useful. No dashboard action implicitly authorizes a merge.
The newer supported RustFS line must be reviewed promptly: keeping an older
minor is not evidence that upstream still supplies security fixes for it.

Use the existing GitHub App pattern (`RENOVATE_APP_CLIENT_ID` repository variable,
`RENOVATE_APP_PRIVATE_KEY` secret) if available for this repository. Validate JSON5
with the exact Renovate release used by its workflow. Keep weekly/manual runs,
authorized dashboard triggers and post-merge refresh behavior equivalent to the
references. Do not run secret-bearing publication paths for untrusted PR code.

## Proposed workflows and qualification

1. **PR checks:** resolver, report-policy, retry and publication-decision unit tests;
   Dockerfile, shell and workflow linting; strict Renovate configuration validation;
   build and scan the candidate, then run isolated runtime/consumer tests. No publish.
2. **Daily/manual/push entrypoints:** share one pipeline. Scan the active image;
   detect source, binary, compiler, base, distribution-package and build-input
   changes. Refresh package indexes even if the base digest did not move.
   Rebuild for available remediations, changed inputs or explicit force requests.
   A registry outage is an error, not a missing-image bootstrap signal.
3. **Publication:** build an OCI artifact once, retain SBOM/provenance, scan and
   qualify it, push an immutable release tag, verify the registry digest/platforms,
   rescan by digest, then promote any approved alias to that exact artifact.
   Proposed tags are `<rustfs-version>-custom.<N>`; native and packaging versions
   need separate identities. Start with a proposed `linux/amd64` target matching
   the references; enable arm64 only with equivalent build/runtime evidence.
4. **Security gate:** HIGH/CRITICAL OS/library findings with a listed fixed version
   block every publication path even if pins prevent remediation. Findings without
   a listed fix allow publication with explicit GitHub warnings containing CVE,
   package, installed version and target, plus summary and retained reports.
   Emit those warnings for the final applicable result, not initial findings that
   remediation removes. Missing/malformed/incomplete evidence or scanner failure
   always fails. A clean security rebuild succeeds without intentional failure.
5. **Runtime evidence:** test direct binary and entrypoint startup, native identity,
   non-root restrictions, credentials/files, TLS verification and negative cases,
   console, health, signed S3 CRUD/multipart, tenant policy isolation and persistence.
   A bounded three-member fixture should qualify EC:1, missing-peer restart and
   recovery. Keep expensive Kubernetes/node-loss and storage migration acceptance
   explicitly selected, separate from ordinary container qualification.
6. **Retention:** serialize against publication, offer dry-run, preserve consumption
   aliases, recent immutable releases, referenced OCI manifests and attestations.
   The references' 60-day/ten-release defaults are candidates for review, not an
   enabled cleanup policy. Exclude credentials and private material from artifacts.

Do not infer complete Rust coverage from a container SBOM alone. For source builds
retain the lockfile and Rust dependency inventory alongside the image scan; for
prebuilt executables state any missing embedded dependency evidence explicitly.

## Proposed VS Code tasks

These labels describe the intended developer interface; no tasks exist yet.
They should call the same entrypoints as CI and use pinned containerized tools.

| Task | Intended behavior |
| --- | --- |
| `Docker: build and qualify local image` | Resolve once, build, scan and run standard qualification without publication |
| `Test: build inputs` | Offline tests of stable selection, pagination, checksums, provenance and release guards |
| `Test: vulnerability policy` | Fixed/unfixed findings, invalid reports and publication decisions |
| `Test: retries` | Transport/status classification, budgets, Retry-After, partial outputs and exhaustion |
| `Test: RustFS runtime` | Explicit image input; isolated TLS/S3/credentials/restart tests |
| `Test: orchestrator qualification` | Exact consumer native checks plus custom/native version identity |
| `Test: RustFS cluster` | Explicitly selected three-member recovery fixture, with bounded resources |
| `Lint: Dockerfile`, `Lint: shell scripts`, `Lint: GitHub Actions` | Pinned Hadolint, ShellCheck and actionlint containers |
| `Trivy: scan CVE` | Same scanner selection and security gate as CI; retained local reports |
| `Test: all` | Sequential standard checks; document whether a build is required and keep costly cluster acceptance explicit |

Prefer `/usr/bin/python3` with the standard library for host policy/resolver tools,
as in RabbitMQ, and a pinned disposable client container for S3 tests. Do not
require or alter the application's virtual environment. Final commands and
prerequisites must be documented when the entrypoints actually exist.

## Retry analysis and requirements

1. **Package operations:** PostgreSQL/Qdrant `build/retry.sh` and RabbitMQ
   `scripts/retry.sh` use five attempts with 30/60/90/120-second pauses. Promotion
   uses 60/120/180/240 seconds, supplementing skopeo's short internal retries.
   This handles mirror synchronization failures and registry interruptions and
   preserves final failure. The generic wrappers retry all failures and do not
   supply a wall-clock budget or classify permanent errors. Do not transplant
   apt assumptions into apk or retry checksum/policy failures.
2. **Registry absence:** PostgreSQL/Qdrant `tools/pull_active_image.sh` distinguishes
   specific manifest-not-found responses from EOF/5xx failures before deciding to
   bootstrap. Reuse that separation, preferably with structured registry errors;
   diagnostics-string matching depends on Docker versions. Authentication and
   permission failures must not mean that an image is absent.
3. **Python API/registry calls:** RabbitMQ `tools/transient.py` centralizes growing
   pauses and recognizes transient HTTP statuses, but treats every
   `CalledProcessError` and `URLError` as retryable. Command failures can include
   permanent authentication/configuration errors, and URL errors can wrap TLS
   validation failures. Preserve the shared interface but classify at the operation
   boundary, set subprocess timeouts, and budget nested retries.
4. **Trivy catalog:** `scripts/trivy/fetch-tags.sh` in the references is the most
   precise HTTP example: four attempts, a 150-second total budget, five-second
   connection timeout, at most 30 seconds per request, exponential pauses,
   Retry-After seconds/date support, per-attempt temporary bodies, HTTPS guards
   and immediate rejection of certificate failures. Its retryable 404 is scoped
   to the Trivy catalog; never generalize it to manifests or release assets.
   The resolver validates successful JSON separately rather than hiding malformed
   metadata behind retries.
5. **Rate limits and authentication:** RabbitMQ's resolver uses existing
   GH_TOKEN/GITHUB_TOKEN or GitHub CLI credentials, with explicit reset guidance
   when quota is exhausted. For RustFS, honor reset hints only within a bounded
   budget; fail with actionable diagnostics if waiting would exceed it. Never
   forward credentials to untrusted redirects/pagination hosts or log tokens.
6. **Safe replay:** resolve once and retry downloads to fresh temporary files;
   verify before atomic acceptance. Registry copies may replay the same immutable
   digest and skip uploaded blobs. A lost publish response needs inspection of
   the existing tag before replay: identical digest can confirm this operation's
   success; another digest is a collision. Never choose a different release or
   allocate another custom tag merely because the response was lost.
7. **Stateful actions:** do not blanket-retry writes, IAM provisioning or healing.
   The consumer's `RustfsAdminKeyProvisioner` already derives deterministic tenant
   identities/secrets so journal replay does not mint extra credentials. Image
   tests should exercise that behavior rather than implement a competing client.
   Destructive cleanup and drive reconstruction remain orchestrator-owned actions.
8. **Regression cases:** simulate transient-then-success, final exhaustion, permanent
   authorization/TLS failures, oversized Retry-After, malformed 200 bodies, partial
   downloads/reports, pagination failures/cycles, lost publication replies and
   unavailable-versus-missing tags. Use injected clocks/sleep/network responses;
   keep real outages and long sleeps out of unit tests. Include bounded jitter
   where concurrent clients can synchronize retries, with deterministic test hooks.

## Implementation sequence and open decisions

1. Approve packaging mode, runtime distribution, initial stable line, architecture
   scope and artifact identity. Measure the real vulnerability baseline and
   distinguish OS fixes from embedded dependency fixes.
2. Implement the shared resolver, verified inputs and recipe, then focused tests
   and local tasks. Agree any internal manifest/schema before emitting it.
3. Implement candidate qualification and the uniform security gate, followed by
   daily/manual/push publication, concurrency and retention, then Renovate.
4. Prepare a separate orchestrator change with tag/native-version handling and
   upgrade/rollback qualification. Publish only after the image gates pass;
   consumer deployment needs its own operator-controlled procedure.

This bootstrap changes documentation only. No test suite or image build is
required or has been run. No dependency update or Python virtual environment is
needed. Review text and permissions before the first user-created commit:

```bash
git status --short
git branch --show-current
git diff --check --no-index /dev/null README.md
git diff --check --no-index /dev/null AGENTS.md
git diff --check --no-index /dev/null CLAUDE.md
git diff --check --no-index /dev/null LICENSE
stat -c '%a %n' AGENTS.md CLAUDE.md LICENSE README.md
```

The no-index checks include new, untracked files. After staging, `git diff
--cached --check` checks the complete proposed commit. The user performs staging,
commit and push from a feature branch, followed by a PR and user-controlled merge.

## License

This repository's original content is licensed under Apache-2.0; see [LICENSE](LICENSE),
following the sibling Qdrant repository's licensing model. RustFS is independently
licensed under [Apache-2.0](https://github.com/rustfs/rustfs/blob/1.0.7/LICENSE).
Preserve upstream copyright, license and any applicable NOTICE files when vendoring
or distributing modified recipes, binaries and assets. OS packages, the `rc` client,
Rust crates and console dependencies retain their respective licenses; do not
represent the complete image as licensed solely by this repository's LICENSE.
