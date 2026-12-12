# CGS — CIF Global Scheduler v1 (test candidate)

## Scheduling contract

All root CI, CD (including Stable/Nightly Draft and Dry-run), standalone
validation, routers, manual signing tests, and publication workflows use one
repository-scoped Actions concurrency group:

```yaml
concurrency:
  group: rustdesk-custom-global-v1
  queue: max
  cancel-in-progress: false
```

Only one root run owns the lease at a time. The root's independent worker
matrix, job DAG, approvals, timeouts, signing, source locks and evidence
contracts are not serialized or changed. GitHub releases the lease at terminal
completion, not when a cancellation request is accepted. The native queue
holds at most 100 pending requests; excess requests can be cancelled. FIFO
means arrival at the concurrency group, not webhook creation order.

### Latest-task and evidence

Ordinary branch CI retains latest-wins by workflow ID, head repository,
branch and monotonically increasing run number. The trusted default-branch
cgs-control workflow reconciles active requests outside the global lease.
It never cancels CD, exact-ref CI or other unrelated branches. The main
upstream compatibility lane also coalesces equivalent requests. The original
branch validation debt (FULL or outstanding NORMAL paths), Stack ancestry
and leaf restoration, HEAD/base checks, Source Lock, Stable Dedup, DRF
Plan/Execution/Completion and package/signing gates remain authoritative.
Cancellation does not clear validation debt. Preserve failed/cancelled
history while it is relevant to evidence or recovery.

The five dual-use workflows join the global group only when dispatched as
their own root. When called by a root they use a disjoint per-run/file group;
pure reusable workflows never reacquire the root lease. No controller awaits
the completion of another root while holding the global lease.

### Exclusive Draft and publication window

A second, job-level release-write lease preserves the existing Nightly
release-write lock identity and extends it to the other publication jobs:

```yaml
concurrency:
  group: rustdesk-nightly-release-write
  queue: max
  cancel-in-progress: false
```

Protected jobs: Stable draft-preflight and draft; Nightly draft; verified
Stable publish. Every job in cgs-control, stack-ci-control and
build-reliability must also acquire this same job-level lease. Therefore
other root workloads already wait on the global queue for the whole CD run,
and all control-plane jobs wait during actual Draft/preflight/publication
critical jobs. A release writer also waits for any currently running control
job to finish before entering its critical section. No control mutation can
run concurrently with those writers. Controls may still run during the
ordinary compile phases of a CD root, to preserve live latest-CI reconciliation.
This is a job-level critical section, not a claim that every internal platform
job is single-threaded or that controller processes are blocked for the whole
CD pipeline. Existing hardware-signing locks and production authorization are
unchanged. Nightly public publication remains disabled.

The release-write group is never acquired at workflow scope, avoiding
parent/child double acquisition. Any new writer in the three release workflows
must be explicitly classified, including jobs minting contents-write App tokens.
The existing control-specific groups remain for coalescing; control jobs cannot
preempt a release writer. No priority override or queue jump is introduced.

### Recovery and protection

The original BRF and Stack recovery paths verify the immutable original
workflow blob before requesting a rerun. Old definitions without the global
lease are refused; request a fresh current revision. The new controller uses
only trusted default-branch code and fresh API identities; no PR artifact
execution, force-cancel, production signing or release authorization.
Its scheduled sweep covers missed events. The repository inventory contract
runs in Fast CI and rejects new unclassified roots, nested global leases,
unprotected release writers/control jobs and recursive calls.

## Cutover (mandatory)

1. Review the exact test branch, reconcile #316 and any newer main changes,
   and run the complete repository contracts. Do not use historical fixture
   evidence as production acceptance.
2. Freeze new requests and drain all active legacy runs. Rebase all active
   branches and disallow operator reruns/dispatches of old revisions. Existing
   queued legacy definitions cannot retroactively acquire the new group.
3. Deploy the reviewed migration and verify the trusted controller on main.
   GitHub default-branch event handling and native concurrency/retry semantics
   require hosted validation. Do not weaken any existing source or release gate.
4. In a non-production smoke test, verify independent workflows and branches
   serialize, 3+ pending are retained, success/failure/cancel release the lease,
   nested calls do not deadlock, latest-wins never cancels CD, and each
   publication/control job waits for the release-write lease. Test all/failed/
   single-job retries. Do not invoke real signing or publication in the smoke.
5. Verify real scoped CIF, Stack/debt/gate, and an explicitly authorized
   ordinary CD dry-run. If retry behavior bypasses the lease, stop rollout
   and keep automatic recovery read-only until corrected.

Rollback: freeze and drain before reverting the entire migration together;
rebase active branches again. Never change groups during a release attempt.
This is operational scheduling, not protection against a repository writer
who deliberately removes the workflow constraints.

Official semantics:
- https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency
- https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations

Validation at candidate preparation: 25 scheduler and 9 release-queue offline
contracts passed against local modules. Hosted behavior and full checkout
integration have not yet been verified.
