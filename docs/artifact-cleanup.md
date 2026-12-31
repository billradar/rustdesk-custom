# Artifact Cleanup Framework (ACF)

## Policy
- Stable and Nightly Draft/Dry-run and explicit native DRF accept only the first attempt of a new workflow run. A job or full workflow rerun of a release/DRF is rejected; dispatch a new run instead.
- BRF no longer sends job-rerun API requests. Existing Stable/Nightly router retry budgets and cooldowns remain; explicit manual DRF failures require a new dispatch. Historical reports remain readable as diagnostic records; the obsolete BRF job replay modules and next-attempt correlation are removed.
- Same-attempt worker handoff is required. Third-party SDK/dependency caches and the independently verified Standard/SOS pair optimizations are unchanged. No historical package can authorize signing or release.
- Existing qualified historical Proof/Source Locks remain admissible under their original metadata format. No binary download is necessary for the new Draft compatibility gate.

## Cleanup lifecycle
A completed workflow_run for Stable Release Pipeline, Nightly Build Pipeline or Unified Dry-run (native CI only) starts ACF from protected main. ACF verifies the immutable run identity, numeric repository IDs, pinned numeric workflow ID and original workflow path/mode (not the mutable run name), all jobs terminal, complete artifact inventory and each deletion's current run/ownership. DELETE is restricted to an explicit, anchored name policy and the exact artifact ID. An accepted delete is recorded in a receipt, and the final inventory confirms candidates are absent. Stale, foreign or ambiguous inputs fail closed.

For new runs, aggregate reports/checksums and Windows validation reports are uploaded without binaries. DRF plans/completion, Source Locks, discovery, attestation, diagnostics and metadata remain. Package bundles, unsigned/signed Android bundles, helper DLLs, temporary source and bridge handoffs are removed after completion, including failure or cancellation. Public/private GitHub Release assets, tags and caches are not part of ACF.

Known legacy binary-containing aggregate artifacts are deleted as whole artifacts without extracting or migrating reports. Independent metadata-only artifacts remain in their original run. Some legacy names could refer to report-only uploads: retain Nightly channel-validation reports and hold ambiguous legacy Nightly dry-run or failed aggregate artifacts. Unknown names remain held. Cleanup cannot revoke earlier downloads. Existing runs launched with older workflow code must not be rerun after cleanup.

## Manual operation and verification
Dispatch ACF on main with the completed run ID and delete=false for a read-only inventory preview. Set delete=true only for an explicitly authorized cleanup of the listed transient types. The automatic completion path deletes the closed-list transient artifacts without manual input. Receipts are retained 30 days; they are not build proofs. The automatic controller does not touch active runs or other workflows, never reads artifact contents and never invokes a release/signing API.

Offline contracts test terminal/foreign/stale runs, ownership, preserved proof, unknown/ambiguous holds and idempotence. The full cumulative stack CI must still validate workflow structure and all affected contracts. Live hosted cleanup and actual proof admission are separate acceptance steps. No historic artifacts are deleted by creating this PR.

## Historical inventory and batch cleanup (Stack 5–6)

Use the ACF historical artifact scan and cleanup workflow on main:

| Input | Default | Purpose |
| --- | --- | --- |
| run_ids | empty | Explicit comma-separated completed run IDs, at most 20. Empty selects bounded recent preview only. |
| scan_limit | 10 | Preview the most recent 1–20 completed runs across the three entry workflows. |
| delete | false | Apply the verified inventory plan; requires explicit run IDs. |

The read-only preparation job lists artifact metadata only; it never downloads historical archives. It produces a single JSON plan. The Actions-write job is enabled only by explicit delete=true and IDs, checks the same-run plan artifact identity and exact SHA-256 from the preparation job, then rechecks terminal jobs and the complete live inventory before deleting known transient IDs. Unknown artifacts and ambiguous old report-only/mixed names remain held. Independent non-binary metadata keeps its original retention; reports inside a deleted mixed artifact are intentionally discarded. No migration or replacement proof is generated.

Plan and cleanup receipts are metadata-only and retained for 90 days. Failed deletes are confirmed against a fresh inventory, and a fresh dispatch can compensate. An incomplete result or hold requires review. No historic deletion before the stack is deployed and reviewed.

## BRF retirement (Stack 8)

BRF only records job scheduling, failure categories and first failed step. It no longer checks retained source/bridge/client packages, selects replay candidates or requests Actions mutations. The observer works before or after ACF cleanup. Old BRF reports and new observation reports are metadata and remain retained. In-job dependency download retries and the independent Stable/Nightly router fresh-run policy are unchanged. The worker label mapping is isolated in worker_labels.py; same-run historical timing is not evidence of reusable bytes.

## Cumulative acceptance (Stack 7–8)

CIF discovers the ACF unit contracts in scripts/ci/contracts. The lifecycle tests use mocked GitHub APIs and real compatibility verification of a historical multi-attempt Stable receipt both before and after removal of a binary artifact; check retention for the Nightly Dry-run and Draft proof sources; check fresh dispatch, retry budgets, worker guards, metadata-only aggregate paths, and publication/signing privilege separation. These are offline acceptance contracts, not real hosted build, hardware signing or publication results.

Hosted acceptance after merging the stack:
- First run a read-only historical scan; inspect the uploaded plan, counts, unknown holds and classification.
- On separately authorized historical IDs, verify the inventory and cleanup receipt, confirm the remaining original artifacts include all required proofs, and verify Stable proof discovery still accepts the intended historical run.
- Exercise a fresh unsigned Dry-run, then check ACF deletion and verify retained proof; separately authorized Draft/signing and publishing remain governed by their own gates.
- Verify cleanup on a failed or cancelled run, and demonstrate a fresh run rather than a failed-job replay. Never intentionally publish or sign for the purpose of a cleanup test.

### Nightly dry-run recovery (#317)

A protected-main Nightly dry-run can run one missing independent Linux, macOS or Android
worker again **before cleanup**, within run attempt 1. The classifier requires
the complete unpaired platform job list, one failed target, successful peers
and a matching reviewed runner. It reads Actions and Checks metadata and, for
started jobs, the job log. No raw log is printed or persisted. Only explicit
hosted capacity, runner loss or selected transient transfer errors qualify.
A second failure needs fresh evidence. Delays are 15 and 45 seconds, with
three executions total. Missing evidence, an existing upload, manual cancellation,
paired jobs and multiple failures stop recovery.

The replacement uses the original prepared source and ordinary package gates.
Only its diagnostic name gets a suffix. Package verification may run after a
successful replacement. GitHub can still report the original failed job and
a failed workflow. Do not convert that result to release qualification.
No historical replay, retention extension, signing or release retry is authorized.
For rollback revert the recovery change. Existing cleanup and first-attempt
rules remain in effect.

For the same dry-run route, Windows x64 and ARM64 helper clones retry
explicit transport errors in a fresh directory before the first checkout.
The official detached commit checkout and MSBuild still run only once.
Windows runner loss, signing and validation are not replayed.
