# Intel BFP source preflight (CI only)

This controller references the independently reviewed and merged reusable worker
at full commit 45866d784d07d6a6a3450a4c226afd7e2e45a9cb. It is a prerequisite check, never a
RustDesk client build, timing sample, signing path or release qualification.
It supports only the Standard/off source recipe and the exact reviewed official
upstream. It has no default, scheduled or PR event and no inherited secrets.

The protected default main, current repository/owner IDs, first-attempt
maintainer dispatch and exact static job graph are required. Linux checks
the latest first-attempt, full 15-target CIF and DRF evidence for the exact
head/base/merge/source/recipe before accepting the request. It checks the
same facts again when the worker returns. Candidate trees are data only on
the read-token jobs; the fresh, hosted native Intel job has no repository
permissions, never receives that token, and rechecks freshness anonymously.
Failed/nonexistent/unverifiable gates fail closed. Registry/API or runner
unavailability does not permit passing a token to the worker.

The independently reviewed preflight-only lock must be committed separately at
`metadata/ci/bfp-intel-executor-lock.json`. No lock is installed by this
integration. An absent/mismatched lock fails before candidate checkout or native
worker startup. Fill the six closed fields only after independently reviewing
the exact post-integration payload and matching restored Linux bridge evidence:
`scope`, `executor_sha`, `tree_sha256`, `source`, `recipe_digest`, and
`bridge_manifest_sha256`. Scope is exactly `bfp-intel-source-preflight-only-v1`.
Use the SHA-256 of `git ls-tree -rz --full-tree <exact-tree-commit>` with only
the identical regular lock entry excluded. Changing other files, caller, worker,
recipe or source reopens review; an older CIF run or branch does not approve the
changed tree. Do not generate or populate this lock from the dispatch inputs,
the candidate, or the first Intel result.

The native worker validates pinned tools, generates all six bridge files in
the same disposable workspace, checks their digest against the independently
verified Linux reference, then creates and checks a local test-only prepared
source. No final-client Cargo target, SDK, bridge, package, report archive,
credentials or candidate output is uploaded. A closed metadata receipt
acknowledges cleanup; cancellation or runner loss does not count as evidence.

Local contracts:
`python3 -B -m unittest scripts.ci.contracts.test_bfp_intel_wiring scripts.ci.contracts.test_bfp_candidate scripts.ci.contracts.test_bfp_admission_only`.
They do not prove GitHub registration, anonymous API capacity,
real Intel toolchain/bridge output or performance. Reconcile the latest CIF
and reviewed source after merge. Only a separately qualified, no-production
preflight may precede the separate off/balanced benchmark. A positive
preflight does not enable production or endorse faster compilation.
