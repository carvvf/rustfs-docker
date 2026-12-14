# CI compiler memory qualification

## Observed failure

The first master publication attempt,
[run 49296755083](https://github.com/carvvf/rustfs-docker/actions/runs/49296755083),
failed while compiling RustFS 1.0.7. The first fatal diagnostic was a SIGKILL
of the `rustfs-ecstore` compiler process at source-build elapsed second 1036.
Cargo waited for other jobs before exiting 101 at second 2341; BuildKit
reported `ResourceExhausted` and `cannot allocate memory`. Compilation did not
reach the image security or runtime gates and no image was published.

The local qualification host has approximately 62 GiB RAM. GitHub's standard
public Linux runner has 16 GB RAM. The original recipe inherited Cargo's
CPU-count-based compiler concurrency without accounting for the aggregate
memory demand of simultaneously compiled crates. See the
[runner specification](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
and [Cargo build.jobs interface](https://doc.rust-lang.org/cargo/reference/config.html#buildjobs).

## Implemented scheduling correction

The builder stage sets `CARGO_BUILD_JOBS=1`. This caps concurrent compiler
processes for source generation, RustFS and rc. It does not change source
revisions, Cargo lockfiles, crate features, LTO, codegen units, optimization
levels or runtime behavior. Cargo also coordinates backend parallelism through
its jobserver, so this limit can increase native code-generation time as well as
serializing crates. The build log reports the effective Cargo setting.

The shared build entrypoint honors the standard `BUILDX_BUILDER` variable,
allowing the same recipe and pipeline to use an isolated builder without
changing the developer's selected builder or existing caches.

## Resource-constrained validation

The test uses a newly created builder, initially empty caches, four CPU cores,
14 GiB of RAM and no swap. The remaining 2 GiB relative to a 16 GiB machine
allows headroom for the host, Docker and the runner agent. This exercises the
source build under a stricter container budget; it does not emulate GitHub's
entire virtual machine, disk layout or cache service.

```bash
docker buildx create --name rustfs-memory-qualification \
  --driver docker-container \
  --driver-opt memory=14g --driver-opt memory-swap=14g \
  --driver-opt cpuset-cpus=0-3 --bootstrap
BUILDX_BUILDER=rustfs-memory-qualification QUALIFY_CLUSTER=true \
  /usr/bin/python3 -m tools.pipeline check
```

The builder's `memory.max` is `15032385536` bytes and `memory.swap.max` is
zero. Samples of memory usage and OOM counters are retained locally in
`build/memory-samples.jsonl`. The working-tree recipe patch used by this run
is retained as `build/memory-qualification.patch`; the parent revision was
`91cc43f1c9724ea77889580744c2197e165464bd`. This local check does not publish.

75 repository unit tests, Hadolint and actionlint passed. Eight resource
provisioning regressions cover host guards, existing swap, file collisions,
capacity verification and shared-filesystem disk reservations. The first 14 GiB
attempt failed after approximately 61 minutes, now while compiling the `rustfs`
library itself. The cgroup recorded three OOM events and two OOM kills;
the sampled anonymous-memory maximum was `14778564608` bytes. No image was
exported and subsequent security/runtime checks were not reached. Limiting
Cargo concurrency is therefore only a partial mitigation at this budget.

A second attempt uses the same builder name with its retained cache state,
16 GiB RAM (`17179869184` bytes), no swap and the same four CPUs. This is a
warm-cache diagnostic continuation, not a second cold-build claim. Its initial
RAM-only evidence is `build/16g-memory-samples.jsonl`, `build/16g-memory-qualification-limits.json`
and `build/16g-memory-qualification.patch`. Before the memory-heavy library
phase reached the RAM ceiling, the user suggested swap and the builder's combined
memory/swap allowance was increased to 20 GiB: 16 GiB RAM plus 4 GiB swap.
This uses the local host's existing swap without allocating a new host swapfile.
The transition time is retained in the limits report, and subsequent RAM/swap
samples are in `build/swap-memory-samples.jsonl`. The user subsequently activated
an additional temporary 4 GiB host swapfile, and the same running builder was
raised to the intended 24 GiB combined ceiling: 16 GiB RAM plus 8 GiB swap.
That transition is also recorded in the limits report. No completed RAM-only
16 GiB qualification is claimed. The complete combined-budget pipeline passed.
RustFS native compilation took 85m07s and rc took 9m51s. The full pipeline,
including scans and both runtime fixtures, completed in approximately 101m03s
from input preparation. This second run retained caches from the first attempt;
it is not a cold-runner timing guarantee.

The kernel recorded a 16 GiB RAM peak, a swap peak of `2746572800` bytes
(approximately 2.56 GiB), and zero OOM events/kills. Raw final counters are in
`build/memory-qualification-result.json`. The qualified OCI index and loaded
image ID are `sha256:6ed04fb2bab7b1d46adabec080250952ae305c6dc03e5cad96c78014af88972d`;
the configuration digest is
`sha256:32b8d332ac5082a29334ba010496fecf082de35ca03f749e4b8a360540e773b8`.

Image and verified RustFS/rc Cargo scans reported zero HIGH/CRITICAL findings,
including unfixed findings. Retained-volume migration from the pinned official
image passed in both standard and three-member recovery fixtures. Their evidence
is `reports/runtime/rustfs-qualify-aefb9894fc79/` and
`reports/runtime/rustfs-qualify-e363be2b491f/`. Qualification resources were cleaned
up and the dedicated resource-test builder was stopped. Publication was disabled.
The updated GitHub resource preparation and publication path still require their
first real GitHub run.

The CI jobs now print their actual CPU, RAM, swap and disk resources before the
pipeline starts, so future failures can be assessed against the runner's
observed configuration rather than assumed image defaults.

## Timeout policy

| Scope | Limit | Purpose |
| --- | --- | --- |
| Runner cleanup and swap preparation | 10 min | Allocate only the swap deficit after SDK cleanup and disk checks |
| Offline CI checks job | 20 min | Unit tests, lint and strict configuration validation |
| Native compilation / source generation / local source command | 180 / 15 / 5 min | Bound Cargo separately from source generation and Git setup |
| Complete Buildx build | 240 min | Bound all builder/runtime work and OCI export |
| PR candidate pipeline step / job | 270 / 300 min | Reserve 30 min outside the pipeline for setup, evidence and cleanup |
| Publication pipeline step / job | 300 / 330 min | Additional active-image scans, package inspection and registry promotion |
| Runtime standard / cluster subprocess | 20 / 30 min | Bound isolated functional and recovery qualification |
| CI qualification evidence upload | 10 min | Retain diagnostics before the job deadline |
| Renovate App token / update step / job | 5 / 45 / 60 min | Bound external API work with setup/cleanup headroom |
| Retention cleanup / evidence / job | 50 / 5 / 60 min | Preserve time to upload the deletion plan and result |

The daily workflow calls the same CI jobs and inherits their deadlines. The
limits apply equally to manual runs. All job limits stay below GitHub-hosted
runners' [six-hour execution ceiling](https://docs.github.com/en/actions/reference/limits).
Source-command, network retry and scanner budgets remain local ceilings; they do not reserve additive time beyond the
enclosing build, pipeline step or job. Prolonged cumulative failures therefore
fail at the outer deadline rather than extending a workflow indefinitely.

The first constrained run used the previous two-hour native compilation
ceiling and four-hour Buildx ceiling. The 16 GiB run uses the final deadlines
above. Both runs use the same source versions and native optimization profile.

## Ephemeral runner preparation

Both CI candidate and publication jobs call `tools.ci_resources` before the
pipeline. Following PPSv3's cu12/cu13 runner preparation, it removes only the
unused preinstalled Android, .NET, Haskell and CodeQL directories. It does not
prune the active builder or suppress cleanup errors.

It preserves all existing swap devices and adds only the deficit needed to
provide approximately 8 GiB usable swap. A new private swapfile is placed in
`/var/tmp` outside the checkout and runner-managed temporary directory; there is
no fstab modification or attempt to remove an active swapfile during job cleanup.
GitHub discards the VM and its swapfile when the job ends. The helper is guarded against local and self-hosted
execution. It must not be added to local VS Code build tasks.

Before allocating swap, the helper checks each distinct filesystem hosting the
checkout, Docker storage and temporary files. It reserves 20 GiB of free space
for the build in addition to the proposed swap allocation. This covers the
observed approximately 12.7 GB source-builder volume plus loaded images,
scanners, OCI export and working headroom. Insufficient space,
failed allocation/activation, an existing target file or insufficient observed
swap capacity fails the job before source compilation. The preparation step has
a ten-minute deadline, and `build/ci-resources.json` is retained as public evidence.
The local combined-budget pipeline passed with a peak of approximately 2.56 GiB
swap. CI provisions at least 8 GiB to retain headroom. The SDK/swap provisioning
helper passed its offline regression cases and workflow linting; it has not been
executed on a real GitHub runner yet. Existing source-integrity, vulnerability,
runtime, provenance and publication gates remain active.
