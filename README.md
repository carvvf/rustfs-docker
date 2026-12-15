# rustfs-docker

RustFS and `rc` compiled from verified upstream source on security-refreshed
Ubuntu 26.04, initially for `linux/amd64`. The intended public image is
`ghcr.io/carvvf/rustfs-docker`.

## Status and release policy

Build/resolution tooling, image qualification, VS Code tasks, GitHub Actions,
Renovate and retention are implemented. An initial local source candidate passed image/Cargo
scans, native qualification, TLS/S3/IAM/persistence, three-member recovery and
rolling migration from the official 1.0.7 image. See [the validation record](docs/validation.md)
for exact inputs, evidence and limits. The first GitHub publication failed during
source compilation because of memory exhaustion; see
[CI memory qualification](docs/ci-build-memory.md) for the locally verified correction and remaining GitHub acceptance.
No image has been published from this repository.

1. RustFS follows stable patches of 1.0, at or above 1.0.7. Drafts and prereleases
   are rejected, including a newer preview that appears first in the releases API.
2. The initial `rc` version is 0.1.38 and console version is 0.1.48. Both are
   independent verified inputs. `rc` is source-built; the console is a published
   release ZIP with a verified SHA-256 digest, never an unversioned download.
3. Rust follows verified stable patches of 1.99. Builder and runtime use the same
   resolved Ubuntu 26.04 digest. Cargo lockfiles and default upstream features
   are retained; no dependency overrides are applied.
4. New RustFS minor/major lines, compiler lines, distribution releases and runtime
   dependency changes require compatibility review and explicit approval. The
   upstream [security policy](https://github.com/rustfs/rustfs/blob/main/SECURITY.md)
   supports only its latest release; keeping a minor does not establish upstream
   security support after a newer stable line appears.
5. Published tags are `<rustfs-version>-custom.<N>` and `latest`. Custom tags are
   immutable. Native and packaging versions have separate labels. A clean rebuild
   is not a guarantee of no vulnerabilities or byte-for-byte reproducibility.
6. Upstream sources are rebuilt unchanged except for reviewed native patches in
   `patches/<component>/`, listed with their checksums in the resolved inputs and
   in the `<component>.patches` labels. A patch that no longer applies, or that
   upstream already contains, fails the build. See [native patches](docs/native-patches.md)
   for the decision and the carried RustFS replacement heal correction.

The initial source revisions and checksums are resolved into `build/inputs.json`.
Its schema is 1 and tooling producer version is 0.1.0; neither is a RustFS release.
Unsupported schemas fail explicitly. All retries retain the same resolved inputs.

## Local entrypoints

Requirements: `/usr/bin/python3` 3.12 or newer, Bash, curl, jq, Git, OpenSSL,
Docker Engine with its containerd image store and Buildx, plus network access to upstream registries, GitHub,
Rust distribution servers and Ubuntu mirrors. Host Python uses only its standard
library. No application virtual environment or host pip installation is required.
Local qualification used Docker 29.10.2. CI explicitly provisions that engine with
the containerd image store enabled. Direct OCI loading preserves the exact image
index and attestations; unsupported stores fail before compilation.

Resolve without compiling:

```bash
/usr/bin/python3 -m tools.build_inputs --output build/inputs.json
```

Build `rustfs-custom:local` without publishing or claiming runtime qualification:

```bash
/usr/bin/python3 -m tools.build
```

The build creates a dedicated `rustfs-source-builder` Buildx builder without
changing the developer's selected builder. The build tool also honors an
explicitly selected `BUILDX_BUILDER` for isolated resource
qualification. Cargo uses one compiler process at a time in the builder stage
(`CARGO_BUILD_JOBS=1`), including source generation and both native builds, to
bound concurrent compiler memory demand on GitHub runners. This scheduling
setting leaves upstream features, optimization settings and lockfiles unchanged.
See [CI memory qualification](docs/ci-build-memory.md) for measured limits,
current qualification status and the workflow timeout policy.
Downloaded compiler/console archives are checksum-checked before reuse.
BuildKit records SBOM and provenance in
`build/candidate.oci.tar`; extracted statements and metadata stay under `build/`.
The loaded image ID must match the verified OCI index. `build/runtime-identity.json`
records the index and its distinct runtime configuration digest. CI releases its
own completed Cargo cache mounts after exporting the candidate; local builds
retain them. The runtime contains the binaries, their Cargo lockfiles/metadata, upstream
entrypoint/bootstrap assets, required libraries and license files. It contains
no Rust compiler or host Python environment.

Build, scan and qualify a candidate using the same pipeline as CI:

```bash
/usr/bin/python3 -m tools.pipeline check
```

Also run the three-member fixture:

```bash
QUALIFY_CLUSTER=true /usr/bin/python3 -m tools.pipeline check
```

The pipeline scans before qualification and enforces the final security gate
after runtime checks, so a vulnerability does not silently disable the tests.
Local checks never publish. Publication is restricted to trusted master workflow
events in this repository; a local `auto` invocation is rejected.

## Verification

Offline unit and Trivy resolver tests:

```bash
/usr/bin/python3 -m unittest discover -s tests -p 'test_*.py'
/usr/bin/python3 -m unittest discover -s scripts/trivy -p test_resolver.py
```

Qualify an already built image:

```bash
/usr/bin/python3 -m tests.runtime --native-only
/usr/bin/python3 -m tests.runtime
/usr/bin/python3 -m tests.runtime --cluster
```

Use `--image <reference>` to select another candidate. For retained-volume
qualification, add `--previous-image <pinned-reference>`; official baselines must
match the resolved `build/inputs.json`, while previous custom images must belong
to this repository. The fixture writes using the old image, replaces members one
at a time, verifies new writes through mixed old/new readers, and checks retained
tenant credentials. CI uses the active immutable custom digest, or the resolved
official digest during bootstrap/PR qualification.

`--upstream-baseline --cluster` runs the same diagnostic scenario against the
resolved official image. It cannot qualify a custom release for publication.
The official image is expected to fail the replacement check on system
configuration, which documents the defect corrected by the carried native patch.

The native check requires
this repository's upstream-version label. Runtime tests build a disposable AWS
SDK client image with hash-pinned dependencies; they install nothing on the host.
SDK retries are disabled, so repeated PUTs cannot conceal startup/readiness bugs.

The standard test covers non-root/read-only execution, TLS trust rejection,
health and console endpoints, authenticated S3 CRUD/multipart, the compiled rc
client, tenant IAM isolation and persistence after restart. The cluster test
adds three one-drive EC:1 members, degraded writes, missing-peer restart, rejoin
and empty-directory reconstruction, which must restore every object shard and
every `.rustfs.sys/config/` object, then removes another writer to require the
recovered member's shards. Degraded object deletion must retain its receipts;
bucket reclamation is checked only after every participant returns and RustFS
automatically settles those receipts. The test only observes this settlement,
then submits one bucket deletion. See [the runtime contract](docs/runtime-contract.md).
Disk and TLS checks stay enabled.

Fixtures use private credentials and temporary directories, an internal Docker
network, bounded memory/CPU and no host port publication. Cleanup targets only
resources created by that fixture. Public logs/check results are retained in
`reports/runtime/`; credentials and TLS private keys are removed. Docker tests on
one host do not certify Kubernetes placement, physical node loss or power-loss
durability. Storage-format upgrades need separate acceptance.

Scan an already built local image and both lockfiles:

```bash
/usr/bin/python3 -m tools.scan_local --image rustfs-custom:local
```

Reports are retained in `reports/trivy/`; the scanner cache is `.cache/trivy/`.
Scanner selection follows the reviewed Trivy line/floor in its resolver and pins
the actual scanner image digest for the operation. Usage telemetry and version
announcements are disabled without disabling database downloads or security checks.
Cargo scans conservatively include locked dependencies, including build/test
entries; they do not prove which crates were linked into every executable.
Rust's standard library and opaque bundled assets can have incomplete scanner
coverage, so the recorded compiler/assets and reviewed release-line updates remain
part of the security policy.

## Security and automatic publication

PRs run offline policies, linting, strict Renovate validation, build, image/Cargo
scans and both runtime fixtures. They receive no publication permissions.
Daily, manual and master-push executions share the same pipeline. They inspect
the active image and both embedded Cargo inventories, resolved inputs, source
revision, vulnerability findings and
available Ubuntu package upgrades. Package checks refresh indexes even when the
base digest has not changed. A documentation-only change does not require an
image rebuild. A fixable finding or changed build input triggers reconstruction;
unfixed findings alone do not trigger identical daily rebuilds.

1. HIGH/CRITICAL OS/library findings with a listed fix block publication, even
   when an approved version policy prevents applying the fix automatically.
2. Findings without a listed fix permit publication with explicit GitHub warnings
   naming CVE, package, installed version and target, plus summary and evidence.
3. Scanner failure and missing, malformed or incomplete reports are errors.
   Cargo scans must contain both lockfiles and image scans an OS inventory.
4. Initial observations emit no residual warnings. Only the applicable final
   result emits warnings. Successful remediation completes successfully.
5. One OCI candidate is built, scanned and qualified, then copied with its digest
   preserved to an immutable tag. Registry identity/platform and a registry rescan
   must pass before `latest` is moved to the same artifact.
6. Publication and retention use the same concurrency group. Registry credentials
   are created in a private temporary directory outside retained build evidence
   and mounted separately read-only for promotion.

Manual rebuild after the workflows have been merged and configured:

```bash
gh workflow run scan-active-image.yml --repo carvvf/rustfs-docker -f force_rebuild=true
```

No local invocation or VS Code task publishes. Operators separately select and
deploy a published image through the orchestrator's supported update procedure.

## Retry behavior

HTTP requests use curl with native retries disabled: four bounded attempts,
five-second connection timeout, at most thirty seconds per transfer and a
150-second total retry budget. Exponential pauses include bounded jitter and
honor Retry-After/reset hints; an excessive hint fails instead of waiting forever.
Partial bodies are discarded. Successful metadata is validated outside retries.
Authorization, certificate, checksum and schema errors fail immediately.

Remote command retries are restricted to recognized transient diagnostics,
with five attempts and an overall budget; subprocess timeouts are bounded.
Package updates use five attempts and 30/60/90/120-second pauses within twenty
minutes, with apt index errors treated as errors. Compiler failures are not
retried as network failures. Registry promotion uses longer pauses and the same
immutable artifact. An existing tag must match the candidate digest.

Only an authenticated, authoritative GHCR NAME_UNKNOWN response on the first
tag page means an absent package. Outages, authorization failures and later-page
errors never trigger bootstrap publication. The Trivy catalog's specific 404
retry policy is not generalized to release assets or registry manifests.

## VS Code tasks

Only the main tasks appear in the task picker:

1. `Docker: build and qualify local image`: shared candidate pipeline without publication.
2. `Test: all`: offline tests, linters and standard runtime in sequence; build the
   image first.
3. `Trivy: scan CVE`: scan an already built image and its two Cargo inventories.
4. `Test: RustFS cluster`: explicitly run the more expensive three-member fixture.

Unit, focused policy/retry tests, linters, standard runtime and native
qualification tasks use `hide: true`. They remain defined for dependencies and
focused invocation; their checks are covered by the main tasks.

## Renovate and retention

Renovate runs weekly, manually, after authorized human dashboard edits and after
merged Renovate PRs. Configure repository variable `RENOVATE_APP_CLIENT_ID` and
secret `RENOVATE_APP_PRIVATE_KEY` for the existing GitHub App. Automerge is off.
New runtime/toolchain release policies await dashboard approval and separate PRs;
CI tools share an update PR and qualification-client dependencies a separate group.
Daily RustFS/compiler/base patch resolution is not duplicated as pin-update PRs.
The App installation, repository variable and private-key secret are all required
for scheduled runs. After the first publication, verify GHCR
package visibility/access for the orchestrator's pull identity.

Retention supports a manual dry-run. It preserves releases younger than sixty
days, the ten newest custom releases, `latest`, other protected tags, unknown
ages and the transitive OCI manifest/attestation closure of every kept image.
It records plan/results, rechecks identities before deletion, and removes only
old completed workflow runs. Failure to inspect referenced manifests blocks cleanup.

## Orchestrator adoption

The existing consumer selected official 1.0.x image tags. Custom adoption requires
its separately prepared integration: select custom tags numerically, verify
upstream/native identity and retain existing official profiles without rewriting
digests. The integration worktree is on `ailab03` at
`/home/carlo/ragtime-rustfs-image-integration`, branch `feat/rustfs-custom-images`.
No installed profile or live cluster is changed by this repository.

The consumer contract includes UID/GID 10001, /bin/sh and curl, read-only root,
mounted /data, /logs, /tmp, TLS and credentials, direct `rustfs server` startup,
EC:1, orchestrated local identity and native admin/replacement-recovery behavior.
Do not merge/deploy the integration before custom image qualification/publication.
Do not remove data volumes as part of an image update. Rollback requires verified
on-disk compatibility and a recovery plan, not merely an older image tag.

## Attribution

Original repository content is Apache-2.0; see [LICENSE](LICENSE). RustFS and rc
retain their upstream license files in the image. Components and distribution
packages retain their own licenses. The complete container is not licensed solely
by this repository's license.

The report-policy, OCI-evidence, retention and Trivy resolver code/tests reuse the
sibling RabbitMQ repository's implementation. Its MIT notice is retained in
[LICENSES/rabbitmq-docker-MIT.txt](LICENSES/rabbitmq-docker-MIT.txt). Preserve that
notice when redistributing those portions.
