# BFP Phase 2 — compiler pilot

The first batch (#373–#376) proved dependency archive restore/save and numeric Intel telemetry, not an isolated compiler speedup. The manual `bfp-compiler-pilot.yml` workflow is main-only and fresh-attempt-only, reuses the reviewed CI native DAG with an exact scoped plan, independent variants and normal package verification. It cannot mint CIF Required Gate, release admission, or production signing authority.

Run the same source and custom SHA with `off` and `balanced` first; then compare `thin-lto` and `codegen-16` individually against balanced. These are requested Cargo profile overrides, not measured effective compiler flags. Require matching runner image, tool versions and observed dependency-cache state; collect at least three successful fresh runs per arm. Use package sizes, numeric build durations and independent functional/runtime validation before considering any promotion. Do not toggle shared repository variables during concurrent builds. No raw Cargo timing HTML or installable client bundle is uploaded by the pilot. Existing same-run prepared source/bridge handoffs retain their existing short retention. No default release flags change.

## Cross-platform scope

The explicit pilot can also select macOS ARM64, Windows x64/ARM64, or one Android ABI. These additional targets support only off/balanced, not artifact-changing profile flags. Their default CI and CD settings remain unchanged. Android observes the x64 Linux host, not the target ABI's CPU. Windows vcpkg installation and other setup before the common build entry are outside this tuning scope; do not attribute their time to the requested settings. Windows child memory/CPU may be unavailable. Linux Docker jobs are excluded until container-level limits and forwarding of the actual reviewed recipe are measured; do not silently apply host concurrency to a container. Cargo detailed timings remain Intel-only. This is a conservative experiment, not promotion.

## Admission boundary

`scripts/ci/bfp_trial_compare.py` compares local metadata samples for a single target, one factor at a time, with three or more independent fresh runs per arm and matching observed source, runner image, tool versions, host resources and cache state. It reports descriptive medians/ranges, native-entry wall time and package sizes only; it does not authenticate local files, measure billed time, prove runtime performance or confer release authority. Download only the metadata samples from successful pilot runs and independently verify their GitHub run identities. Unknown cache or required host observations fail comparison.

`CD_BFP_COMPILER_PROFILE` defaults to baseline. The checked-in production policy has an empty admitted profile set, and the shared release worker rejects any non-baseline selector or compiler pilot context. A later separate reviewed change, controlled hosted comparisons, independent review, full 15-target verification, runtime/package regressions, a fresh release dry-run and explicit maintainer authorization are required before admitting any profile. A successful pilot does not change this policy. Existing Stable/Nightly flags, signing, release and artifact boundaries remain unchanged.

## Phase A: inspect a candidate, not a dispatch

The approved controller must first validate the **current** candidate. From a
reviewed checkout, with a controller-only read token in `CIF_STACK_TOKEN` (contents/actions/
pull-requests read) and the exact candidate Git objects available locally, run:

```bash
python3 -m scripts.ci.bfp_candidate \
  --pr "$PR_NUMBER" --cif-run "$CIF_RUN_ID" \
  --head "$HEAD_SHA" --base "$BASE_SHA" --merge "$MERGE_SHA" \
  --source "$UPSTREAM_SHA" --recipe-digest "$RECIPE_DIGEST"
```

Use PR number 0 and the same current protected-main SHA for head/base/merge
to inspect main. The code reads Git blobs without importing candidate code.
For a PR it verifies the authenticated repository ID, live open draft stack
topology rooted at protected main and the ordered PR merge parents. The
newest canonical branch CIF must be a successful first attempt at the exact
identity, no more than seven days old, with the real L3 Required Gate
successful for all 15 targets. It reads only digest-checked, bounded ZIP/JSON
metadata, recomputes the recipe digest from regular blobs at the merge SHA,
and rechecks live topology and newest run before returning. Missing evidence,
newer queued jobs, non-tip, forks, changed PR refs and stale receipts stop.
No historical build output is downloaded. Do not use output from this
inspection as a bearer credential, build input supplied by users, or a
production/CI receipt. It always reports `execution_authorized: false`.

### Before any hosted samples

The pilot workflow is not currently registered on the default branch. There
is no pre-merge launch through the current DRF, Linux-only pilot or a push
event. Registering a placeholder on main and dispatching a mutable branch
would let branch workflow code run before validation; it is not acceptable.
No sample was dispatched by the Phase A inspection.

The smallest safe next integration is a separately reviewed, manually
dispatched **main-pinned** controller and immutable Intel-only experiment
harness. The controller runs on the protected main SHA, requires explicit
dispatch by an authorized maintainer, validates the input identities above
under only contents/actions/pull-requests read access, and rechecks the
result immediately before admitting the experiment. A local JSON file must
not confer admission. Use a statically reviewed reusable-workflow ref
pinned to an immutable full SHA (GitHub cannot choose a reusable workflow ref
from an input). The admitted merge SHA is a separate pinned experiment
checkout identity; prepare/compatibility, package reports and runtime
qualification must bind it without overwriting `GITHUB_SHA` or trusting the
dispatch branch. If this requires separating experiment checkout from caller
identity in the existing native DAG, review that change before enabling
dispatch. Do not substitute the trusted controller SHA for the code actually
built.

The Intel worker must run only on GitHub-hosted runners, with no sign/publish
path, inherited secrets, persisted checkout credentials, actions-write or
production permissions. Derive the closed source and recipe inputs from the
verified controller job; revalidate exact branch/candidate/recipe before use.
Retain only sanitized telemetry and mandatory test package metadata; all
build products are fresh and never promoted. Preserve the existing protected
CIF/DRF and release controllers, baseline-only production and ordinary
workflow concurrency. Dispatch the next off/balanced sample only after its
predecessor is terminal; multiple queued dispatches may replace one another.

After approval and registration of the reviewed controller, test its real
dispatch in admission-only mode with `main` and a validated draft tip before
enabling any execution. Show rejection of a fork,
non-tip, expired/replaced evidence, tampered sources, wrong ancestry,
unreviewed executor ref and rerun. Verify the called job uses the exact
expected experiment checkout even when the runner's caller SHA differs.
Check worker permissions, source-to-package binding and isolation before
collecting any performance samples. Neither inspection nor an environment
variable proves that Cargo, rustc, CMake or vcpkg used a requested flag.
