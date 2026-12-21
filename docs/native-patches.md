# Reviewed native patches

The image normally rebuilds upstream RustFS unchanged. A native patch is an
explicitly reviewed deviation, carried only until upstream releases the same
correction. This document records the mechanism and every carried patch.

## Decision (ADR-lite)

**Context.** Qualification of `ragtime-rag-orch` on a three-member EC:1 cluster
found a RustFS replacement heal defect with no upstream fix or issue as of
2026-12-15. Waiting for an upstream release would leave every member
replacement able to disable IAM writes.

**Decision.** The user approved on 2026-12-15 a native source patch plus a
verified patch mechanism, an upstream issue and an upstream pull request. Patches
live in `patches/<component>/NNNN-name.patch` and are applied in name order to
the verified source checkout, before compilation.

**Consequences.**

1. The resolved inputs (`build/inputs.json`, schema 1) list every patch name and
   SHA-256 under `rustfs.patches` and `rc.patches`. The input fingerprint,
   therefore the rebuild decision, changes with any patch.
2. The builder verifies each checksum and refuses a patch that changes
   `Cargo.toml`, `Cargo.lock` or a dot-path (for example `.cargo/`): dependency
   overrides remain unapproved.
3. A patch that no longer applies fails the build with a request to refresh it.
   A patch whose reverse applies is already contained upstream and fails the
   build with a request to remove it. An automatic RustFS patch release can
   therefore stop publication until the patch is reviewed again.
4. Labels `io.github.carvvf.rustfs-docker.rustfs.patches` and `...rc.patches`
   name each applied patch with its digest, or `none`. The native version and
   `rustfs --version` stay the upstream version: the packaging tag, not the
   native version, distinguishes patched builds.
5. Remove a patch as soon as the selected upstream release contains the fix.

## 0001: replacement heal restores system configuration

File: `patches/rustfs/0001-heal-replacement-system-config.patch`, against
RustFS 1.0.7 (`03c8a1733d57a6ffc3095f63f765d396f5d04a3a`).
Upstream issue: [rustfs/rustfs#10556](https://github.com/rustfs/rustfs/issues/10556),
opened on 2026-12-16; fix proposed in
[rustfs/rustfs#10557](https://github.com/rustfs/rustfs/pull/10557), with the
scenario check in [rustfs/auto-testing#323](https://github.com/rustfs/auto-testing/pull/323).

**Evidence.** On a three-member cluster, one member drive was replaced twice in
sequence (two different members). After both replacement heals reported
completion, `.rustfs.sys/config/iam/format.json` existed only on the one drive
that was never replaced. Reads of IAM objects still succeeded, but every IAM
write failed on every member with `Storage metadata not ready: probe object
'config/iam/format.json' not found`, because the readiness probe needs a read
quorum (two of three) of that object. User buckets and `.rustfs.sys/pool.bin`
were identical on all drives. Restarting the first member rewrote the object
on all drives and restored IAM writes.

**Cause.** The replacement erasure set heal walks user buckets and heals
`.rustfs.sys/pool.bin`, but never `.rustfs.sys/config/`. The IAM format object
is written once, by the first node, when IAM starts and cannot read it; nothing
else rewrites it. Other configuration objects may be repaired later on read,
but the format object is read only at startup.

**Correction.** Classified as a REAL SOLUTION in RustFS. After the user bucket
pass and the pool metadata heal, a replacement (automatic or target-scoped
recreate) walks `.rustfs.sys/config/` on the erasure set and heals every object
version, with the same identity fence, read-back of the replacement targets,
checkpoint, retry and receipt handling as the pool metadata. An object deleted
since the listing is accepted; an unverified target keeps the replacement
incomplete and schedules a retry. Ordinary heals are unchanged.

The listing reads only the replacement's source drives. Upstream review of the
first version found that the union disk walk accepts a page once any drive
answers: with the source drives timing out and the blank target empty, it
returned an empty, complete listing and the replacement was verified without
its configuration. The walk now leaves the targets out and needs
`sources - read_quorum + 1` answering sources, so the failed ones cannot hide
an object the others could rebuild; below that bound the listing counts as a
skipped object and the replacement retries. The patch carries both commits of
the upstream pull request, backported to 1.0.7: there `Endpoint`'s `Display`
replaces `display_name()`, and the store walk stays an `async fn`.

**Qualification.** Upstream heal unit tests cover completion, read-back failure,
transient failure, concurrent deletion and the ordinary heal path; since the
review they also cover an incomplete source listing and an absent
configuration, and ecstore tests cover the source walk's quorum bound and the
reviewed case. The runtime qualification's empty-drive reconstruction now also
requires every `.rustfs.sys/config/` object of member 0 on the replaced drive;
the official upstream image is expected to fail that check.

Status on 2026-12-15, Rust 1.99.1, patched 1.0.7 source:

1. `cargo fmt --all --check` passed.
2. `cargo test -p rustfs-heal --lib erasure_healer`: 98 passed, including the
   five new tests. The test storage fake no longer reports `.rustfs.sys` as a
   user bucket, matching the real store.
3. `cargo test -p rustfs-heal --lib`: 1043 passed, 5 failed in unrelated
   modules (heal manager, MRF partial write, runtime initialization); all five
   passed when rerun serially. Upstream marks plain `cargo test` as not
   authoritative because CI serializes test groups with nextest.
4. `cargo clippy -p rustfs-heal --all-targets -- -D warnings` passed with no warning.
5. `1.0.7-custom.2`, the first rebuild with the patch, passed the CI qualification,
   including the replaced drive's system configuration check, and was published.
6. On the official image the same cluster scenario (`--upstream-baseline --cluster`,
   2026-12-16) failed that check, as expected. After the empty drive rejoined, its
   33 object shards were rebuilt, and `config.json` and the tenant's IAM user, policy
   and mapping reappeared within a few samples, through other repair paths. Only
   `config/iam/format.json` stayed missing, in all 46 later samples until the
   300-second deadline. This reproduces the defect outside Kubernetes with one
   replacement: two of three copies remain, so IAM writes still succeed until a
   second replacement.
7. On a three-member `ragtime-rag-orch` cluster, two replacements in sequence with
   `1.0.7-custom.2` left every `.rustfs.sys/config/` object on the three drives and
   IAM writes working without any restart.

Status on 2026-12-17 and 2026-12-18, Rust 1.99.1, refreshed patch on 1.0.7
source (items 5-7 of the previous list exercised the first version only):

1. `cargo fmt --all --check` passed.
2. `cargo nextest run -p rustfs-ecstore -E 'test(source_walk) | test(heal_walk)'`:
   15 passed, including the five new source walk tests. On a three-drive set
   with both sources offline and the blank target empty, the union walk returns
   an empty, complete page and the source walk fails.
3. `cargo nextest run -p rustfs-heal -E 'test(system_config) | test(replacement)'`:
   116 passed, including the two new tests for an incomplete source listing
   (retry scheduled, replacement not verified) and an absent configuration.
4. `cargo clippy -p rustfs-ecstore -p rustfs-heal --all-targets -- -D warnings`
   passed with no warning.
5. `1.0.7-custom.4`, the rebuild with the refreshed patch (`f13ae80`), passed the
   CI qualification and was published on 2026-12-17.
6. On a three-member `ragtime-rag-orch` cluster on 2026-12-18, an update from
   `1.0.7-custom.3` and two replacements in sequence left
   `config/iam/format.json` on every drive and IAM writes working, with no
   restart of the first member (record
   `docs/validation/k3s_rustfs_refreshed_heal_2026-12-18.md` there). The replaced
   drives' configuration matched the sources, except three IAM objects of a
   tenant deleted while the second replacement's new member was starting: they
   remained on that member's drive only. Their cause is not established.
7. That cluster cannot produce the case the refresh adds, source drives that
   time out while the configuration is listed; items 2 and 3 cover it.
