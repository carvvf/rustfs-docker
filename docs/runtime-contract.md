# Native runtime and deletion contract

The image preserves RustFS behavior except for the reviewed native patches in
[native patches](native-patches.md), each carried only until upstream contains
it. The qualified source is RustFS 1.0.7, commit
`03c8a1733d57a6ffc3095f63f765d396f5d04a3a`.

## Console routing

The console SPA is served under `/rustfs/console/` on port 9001. That listener
also exposes the protected S3 surface: its anonymous `/` request is denied.
Qualification requires embedded HTML on the SPA route and HTTP 403 at the S3
root, with verified TLS for both. The initial test incorrectly expected HTML
at the protected root; the corrected assertions retain both positive and
negative checks. See the tagged upstream
[console smoke test](https://github.com/rustfs/rustfs/blob/03c8a1733d57a6ffc3095f63f765d396f5d04a3a/crates/e2e_test/src/console_smoke_test.rs).

## Quorum acknowledgement and physical reclamation

RustFS can acknowledge an object deletion at quorum while retaining transaction
receipts and payload state until every participant has converged. The tagged
[delete recovery implementation](https://github.com/rustfs/rustfs/blob/03c8a1733d57a6ffc3095f63f765d396f5d04a3a/crates/ecstore/src/set_disk/ops/delete_recovery.rs)
requires a complete inventory before settling a key. The
[operational contract](https://github.com/rustfs/rustfs/blob/03c8a1733d57a6ffc3095f63f765d396f5d04a3a/docs/operations/delete-transaction-recovery.md)
describes retention of receipts and automatic reconciliation when peers return.

```mermaid
flowchart LR
    A[Object deletion acknowledged at quorum] --> B[Retain commit receipts]
    B --> C{Every participant converged?}
    C -->|No| D[Bucket reclamation remains blocked]
    C -->|Yes| E[Native recovery retires data and receipts]
    E --> F[Bucket deletion succeeds]
```

The initial fixture requested bucket deletion with a member still stopped.
Both the official digest and the custom candidate returned BucketNotEmpty after
33 acknowledged object deletions and an empty S3 listing. The server recorded
`bucket_delete_blocked`, classified the remaining files as `orphan_directory`,
and named a `delete-quorum-committed` receipt as an example. That observation
alone did not establish a packaging defect: the participant requirement was
still unmet.

The final fixture retains the full check: it asserts the degraded refusal,
returns the missing participant, observes every member's test-bucket file count
without issuing another object DELETE or an administrator mutation, and requires
native convergence within five minutes. It then submits one successful bucket
deletion. In the retained successful run the observation converged in two samples,
five seconds apart, ending at `[0, 0, 0]`. This validates completion of the native
protocol rather than overriding its retention guard.

Consumers must distinguish deletion acknowledgement from completed bucket/space
reclamation during a fault. Existing lifecycle journals remain responsible for
incomplete operations; the image does not change those application semantics.
This qualification covers isolated Docker processes on one host. It does not
certify physical node loss, Kubernetes placement or arbitrary storage-format
migrations.
