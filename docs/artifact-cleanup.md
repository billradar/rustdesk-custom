# Artifact Cleanup Framework (ACF)

## Policy
- Stable and Nightly Draft/Dry-run and explicit native DRF accept only the first attempt of a new workflow run. A job or full workflow rerun of a release/DRF is rejected; dispatch a new run instead.
- BRF no longer sends job-rerun API requests. Existing Stable/Nightly router retry budgets and cooldowns remain; explicit manual DRF failures require a new dispatch. Historical read-only recovery/diagnostic code and receipt schemas remain for old evidence and ordinary CIF.
- Same-attempt worker handoff is required. Third-party SDK/dependency caches and the independently verified Standard/SOS pair optimizations are unchanged. No historical package can authorize signing or release.
- Existing qualified historical Proof/Source Locks remain admissible under their original metadata format. No binary download is necessary for the new Draft compatibility gate.

## Cleanup lifecycle
A completed workflow_run for Stable Release Pipeline, Nightly Build Pipeline or Unified Dry-run (native CI only) starts ACF from protected main. ACF verifies the immutable run identity, numeric repository IDs, original workflow path/mode, all jobs terminal, complete artifact inventory and each deletion's current run/ownership. DELETE is restricted to an explicit, anchored name policy and the exact artifact ID. An accepted delete is recorded in a receipt, and the final inventory confirms candidates are absent. Stale, foreign or ambiguous inputs fail closed.

For new runs, aggregate reports/checksums and Windows validation reports are uploaded without binaries. DRF plans/completion, Source Locks, discovery, attestation, diagnostics and metadata remain. Package bundles, unsigned/signed Android bundles, helper DLLs, temporary source and bridge handoffs are removed after completion, including failure or cancellation. Public/private GitHub Release assets, tags and caches are not part of ACF.

Legacy mixed artifacts may contain their only report; ACF holds them and unknown names rather than deleting blindly. They require a separately reviewed metadata extraction/migration. Cleanup cannot revoke earlier downloads. Existing runs launched with older workflow code must not be rerun after cleanup.

## Manual operation and verification
Dispatch ACF on main with the completed run ID and delete=false for a read-only inventory preview. Set delete=true only for an explicitly authorized cleanup of the listed transient types. The automatic completion path deletes the closed-list transient artifacts without manual input. Receipts are retained 30 days; they are not build proofs. The controller does not touch active runs or other workflows, never reads artifact contents and never invokes a release/signing API.

Offline contracts test terminal/foreign/stale runs, ownership, preserved proof, unknown/legacy holds and idempotence. The full cumulative stack CI must still validate workflow structure and all affected contracts. Live hosted cleanup and actual proof admission are separate acceptance steps. No historic artifacts are deleted by creating this PR.
