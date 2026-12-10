# CIF — CI Framework

Refs #292, #293. See [fixed baseline audit](audits/cif/baseline.md).

`ci.yml` remains named **CI - Patch and Build compatibility** and is the ordinary PR entry. `metadata/ci/impact-rules.json` is a conservative allowlist: reviewed text-only paths run L0; platform-local and SOS-only changes run L2; other, shared, deleted/renamed across scopes, empty or unavailable diffs run L3. Actual target IDs/runners come from `metadata/platform/matrix.json` and are checked against the existing qualification planner (13 base + 2 supplemental). Docs with policy/evidence are not assumed safe.

| Level | Scope |
|---|---|
| L0 | Syntax, matrix and active patch integrity, CIF contracts, documentation summary; no native build. |
| L1 | Exact-source compatibility and qualification evidence; explicit manual compatibility/router or post-merge known platform-only changes. |
| L2 | L1 plus affected native targets and targeted auxiliary checks. Historical PR regression checks remain enabled. |
| L3 | Full 15 target fixture plus required auxiliary checks. Shared/unknown changes and weekly schedule. |

PR runs cancel superseded runs only within the same PR. Other runs have unique groups; the existing serialized stable-router compatibility group is preserved and not cancelled. Manual full runs use the reviewed exact 1.5.5 candidate, not a moving upstream ref; select `full_validation=false` for exact-ref compatibility. Scheduled runs are weekly Sunday at 03:27 UTC. The exact 1.5.5 CI-only fixture is authorized only for same-repository PRs to main or explicit CIF contexts (main push/schedule and manual branch dispatch); forks cannot enter it. Production admission is unchanged.

`classify` emits `cif-plan-v1`. It binds custom SHA, run/attempt, policy, matrix, native source and planned direct jobs. `CIF Required Gate` executes after all planned/skipped dependencies and rejects failures, missing statuses, unplanned skips, source/target mismatch and mismatched receipts. The native reusable DAG validates scoped package receipts through the existing formal checks; cross-lane fan-in checks variant/source identity and exact planned target coverage. Scoped reports use `cif-native-*` schemas and are always `release_eligible=false`. Legacy Stable/Nightly formal dry-runs retain their original admission context and aggregate schema.

Specialist workflows are reusable/manual; private release audit remains manual and its offline contract is part of full CIF. Separate baseline, candidate and native compatibility calls keep source-specific artifacts isolated. Fixed-source subjobs within different compatibility calls may still repeat; generalized identity deduplication and cross-run evidence reuse remain for PR B. No Ruleset changes or release authorization.

Local: `PYTHONPATH=. python -m scripts.ci.fast` and `PYTHONPATH=. python -m unittest discover -s scripts/ci/contracts`. Hosted acceptance must verify L0/L2/L3 plan/receipt behavior and the 15-target full run before merge; local mocks are not native build evidence. Rollback: revert PR A as one change to restore previous triggers and worker DAG. Do not alter signing or production gates.
