# AGENTS.md

## Purpose and current scope

This repository packages security-refreshed RustFS container images for
`ragtime-rag-orch`. The intended registry is `ghcr.io/carvvf/rustfs-docker`.
It is an image-packaging repository, not a RustFS fork: native source changes
are limited to reviewed patches under `patches/`, each carried until upstream
contains it. Implementation follows the user-approved phased plan: verified source builds of
RustFS and rc, Ubuntu 26.04 builder/runtime, linux/amd64, automatic stable patches
within RustFS 1.0, and separately reviewed minor/major transitions. See README.md
for implemented entrypoints and qualification status. Never imply that unexecuted
checks have passed or that an image has been published.

## Language and communication

1. Discuss work with the user in Italian. Repository content must be English,
   including comments, diagnostics, documentation, test names and commit messages.
   Non-English fixture data is allowed only when language is under test.
2. Use numbered lists for individually reviewable findings and decisions.
3. Classify each proposed fix as exactly one of REAL SOLUTION, PARTIAL SOLUTION,
   WORKAROUND, or UNCONFIRMED / HYPOTHESIS. Separate evidence, cause and symptom.
4. An architectural workaround needs an ADR-lite with context, decision and
   consequences, followed by explicit user confirmation before implementation.
   Never mask errors, weaken safeguards or silently change dependencies.

## Release and compatibility decisions

1. The phased plan was explicitly approved in chat on 2026-12-14, including
   source-built rc, immutable custom tags, schema 1 and tooling version 0.1.0.
   Runtime dependency overrides remain unapproved. Obtain explicit confirmation
   before changing the approved policy. Explain code,
   test, consumer, deployment and migration impact for compatibility changes.
2. Recheck upstream SECURITY.md, stable releases and tagged packaging before
   choosing a line. Upstream currently supports only its latest release and
   excludes versions below 1.0; do not invent an LTS or N/N-1 support promise.
   Reject drafts, previews, alpha, beta and release candidates in automatic
   production selection. Do not assume the first releases API item is stable.
3. After the user approves an automatic patch policy, keep it inside the approved
   line and floors. New minor/major lines, runtime dependencies, recipe changes,
   toolchain policy, implementation/contract/schema versions, supported ranges
   and externally visible behavior require explicit approval. Renovate proposals
   and passing CI do not authorize a merge, rollout or compatibility change.
4. Preserve upstream runtime behavior unless a deviation is reviewed explicitly.
   Qualify both the image entrypoint and the orchestrator's direct binary command.
   Never carry RabbitMQ, PostgreSQL or Qdrant-specific paths, version policies,
   native patches or tests into this repository.
5. Native patches under `patches/` were approved in chat on 2026-12-15 for the
   replacement heal of `.rustfs.sys/config/`; see docs/native-patches.md. Each new
   patch needs explicit approval, an upstream issue or pull request, regression
   coverage and a removal condition. Patches never change dependencies.
6. Keep RustFS native version, packaging release and tooling version distinct.
   Generated manifests must declare schema_version and should declare
   producer_version; unsupported schemas fail explicitly. Independently deployed
   service requests must declare a contract version and responses contract_used.
   Agree initial formats before implementation; do not retrofit invented fields
   into upstream RustFS APIs. Breaking contracts need a new major and migration.

## Consumer contract

1. Read the actual `ragtime-rag-orch` checkout before changing packaging. The
   bootstrap inspection is recorded in README.md; refresh that evidence when
   integration changes. The current consumer selects official stable 1.0.x tags,
   not this custom registry. A registry edit alone cannot enable custom tags.
2. Preserve UID/GID 10001:10001, a usable /bin/sh, curl and rustfs on PATH;
   qualify non-root operation with read-only root, dropped capabilities and
   no-new-privileges. Keep data at /data, writable log/temp mounts and mounted TLS
   and credential files compatible with the consumer.
3. Qualify TLS and authenticated S3, console access, health/ready and health/live,
   three-member one-drive EC:1 topology, orchestrated startup/local endpoint
   identity, restart persistence and recovery. Do not replace dependency readiness
   barriers with repeated writes or disable disk/TLS verification to pass tests.
4. Keep packaging tags out of native version comparisons. The consumer currently
   derives versions from non-latest tags and compares RustFS's full selected
   version to rustfs --version; custom suffix handling needs coordinated review.
5. Do not modify the orchestrator, installed image profiles, live clusters,
   persistent volumes or private credentials as part of this repository's work.
   Source inspection over passwordless SSH is read-only unless separately scoped.

## Security, provenance and publication

1. Resolve inputs once per operation: release tag and source commit, recipe and
   entrypoint revisions, binary checksums where applicable, toolchain, lockfile,
   runtime base digest and scanner identity. Reuse that selection for retries,
   local/CI builds, qualification and publication. Validate all identities.
2. Refresh distribution packages independently of base tag digest changes and
   invalidate the relevant build cache. OS updates cannot repair crates or other
   dependencies embedded in a prebuilt executable. Source builds must retain
   reviewed lockfiles, features, console assets and embedded dependency evidence.
   Any dependency override needs justification, approval and regression coverage.
3. Block publication on HIGH/CRITICAL OS or library findings with a listed fixed
   version, even if pins prevent remediation. Findings without a listed fix allow
   publication with explicit GitHub warnings naming CVE, package, installed
   version and target, plus summary and retained evidence. Initial scans must not
   emit warnings that survive successful remediation. Scanner failures and absent,
   malformed or incomplete reports are errors. Never discard unfixed findings.
4. Apply the same gate to PR candidates, every published architecture, registry
   rescans and manual runs. Keep runtime, unit, build, SBOM and provenance checks
   active. State scanner coverage limits; a clean scan is not proof of no flaws.
5. Build once and promote the qualified OCI artifact by digest. Immutable release
   tags must not be overwritten. Move any consumption alias only after candidate
   qualification and immutable registry verification/rescan. Serialize publication
   and cleanup; retain referenced manifests and attestations. Never retain registry
   credentials, TLS keys or application secrets in artifacts.
6. Preserve upstream license and NOTICE files and all applicable third-party
   attribution. The repository's Apache-2.0 license does not relicense its inputs.

## Reliability and implementation

1. Reuse small shared resolver, policy, retry and pipeline interfaces locally and
   in CI. Keep pure selection logic, integrations and test utilities separate.
2. Use bounded attempts, per-call timeouts and an overall time budget. Retry
   transient transport/rate-limit/server failures only where replay is safe;
   honor Retry-After/reset hints without exceeding the budget. Fail on permanent
   authorization, certificate, checksum, schema and compatibility errors.
3. Distinguish an authoritative missing registry manifest from registry failure.
   An unavailable registry must never trigger bootstrap publication. Validate
   successful bodies outside retry loops; discard partial downloads/reports.
4. Retries must preserve verified inputs, digests and idempotent operation identity.
   Do not wrap an entire deployment, destructive cleanup or test in blanket retries.
   Add focused regression cases for exhaustion, malformed data and partial success.

## Verification and environment

1. Do not automatically run test suites, integration tests or image builds after
   edits. First report what changed, why, exact recommended commands, the expected
   interpreter/environment path and whether dependencies need updating.
2. Run tests only on explicit request or explicit environment-readiness confirmation.
   Never bypass an outdated environment using PYTHONPATH, import-path edits or
   workspace-source substitution. State minimal update steps and wait instead.
3. Host tooling uses /usr/bin/python3 3.12 or newer and its standard library;
   no application virtual environment or host pip installation is required.
   Keep the hash-pinned runtime test client isolated in its own container.
4. Scan modified text for English-only compliance. Directories and executable
   scripts with a shebang must have mode 775; other files mode 664. Never grant
   write access to others. Keep generated evidence out of version control.

## Git and delivery

1. Inspect git status and git branch --show-current before history or remote
   operations. Work only on a dedicated feature branch. If on master, main or
   another integration head, stop edits and ask the user to switch branches.
2. The user authorized intermediate commits on feat/rustfs-image-pipeline for
   this implementation. Outside that authorization, supply English commit suggestions; do not commit,
   push, amend, rebase or change remote state without exact explicit authorization
   naming operation, branch, remote and refs. A request to prepare a commit does
   not authorize creating one.
3. Follow feature branch, user commits, feature push, PR and user-controlled merge.
   Protected-branch exceptions require justification, risks, rollback, exact
   commands and prior written approval. PR merge method needs final approval;
   force pushes need separate authorization and recovery references.
4. Report actual edits and verification separately from proposals. Do not claim
   publication, vulnerability remediation or cluster compatibility without evidence.
