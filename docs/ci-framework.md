# CIF — CI Framework

Refs #292, #293. See [fixed baseline audit](audits/cif/baseline.md).

`ci.yml` remains named **CI - Patch and Build compatibility** and is the ordinary PR entry. `metadata/ci/impact-rules.json` is a conservative allowlist: reviewed text-only paths run L0; platform-local and SOS-only changes run L2; other, shared, deleted/renamed across scopes, empty or unavailable diffs run L3. Actual target IDs/runners come from `metadata/platform/matrix.json` and are checked against the existing qualification planner (13 base + 2 supplemental). Docs with policy/evidence are not assumed safe.

| Level | Scope |
|---|---|
| L0 | Syntax, matrix and active patch integrity, CIF contracts, documentation summary; no native build. |
| L1 | Exact-source compatibility and qualification evidence; explicit manual compatibility/router or post-merge known platform-only changes. |
| L2 | L1 plus affected native targets and targeted auxiliary checks. Historical PR regression checks remain enabled. |
| L3 | Full 15 target fixture plus required auxiliary checks. Shared/unknown changes and weekly schedule. |

PR runs cancel superseded runs only within the same PR. Other runs have unique groups; the existing serialized stable-router compatibility group is preserved and not cancelled. Manual full runs use the reviewed exact 1.5.5 candidate, not a moving upstream ref; select `full_validation=false` for exact-ref compatibility. Scheduled runs are weekly Sunday at 03:27 UTC. The exact 1.5.5 CI-only fixture is authorized only for same-repository PRs to main, the explicitly allowlisted same-repository stack edges, or explicit CIF contexts (main push/schedule and manual branch dispatch); forks cannot enter it. Production admission is unchanged.

`classify` emits `cif-plan-v1`. It binds custom SHA, run/attempt, policy, matrix, native source and planned direct jobs. `CIF Required Gate` executes after all planned/skipped dependencies and rejects failures, missing statuses, unplanned skips, source/target mismatch and mismatched receipts. The native reusable DAG validates scoped package receipts through the existing formal checks; cross-lane fan-in checks variant/source identity and exact planned target coverage. Scoped reports use `cif-native-*` schemas and are always `release_eligible=false`. Historical approvals and their original aggregate schema are preserved for record interpretation; new Formal Dry-run callers use the reviewed CI-only plan.

Specialist workflows are reusable/manual; private release audit remains manual and its offline contract is part of full CIF. Separate baseline, candidate and native compatibility calls keep source-specific artifacts isolated. Fixed-source subjobs within different compatibility calls may still repeat; generalized identity deduplication and cross-run evidence reuse remain for PR B. No Ruleset changes or release authorization.

Local: `PYTHONPATH=. python -m scripts.ci.fast` and `PYTHONPATH=. python -m unittest discover -s scripts/ci/contracts`. Hosted acceptance must verify L0/L2/L3 plan/receipt behavior and the 15-target full run before merge; local mocks are not native build evidence. Rollback: revert PR A as one change to restore previous triggers and worker DAG. Do not alter signing or production gates.

## DRF migration (PR B, local development)

The CI-only reusable `dry-run.yml` contains the existing native DAG, not a second set of workers. CIF L2/L3 call it directly; the old `build-validation.yml` forwarding wrapper is removed in the retirement stack after the current callers have been migrated in code. Historical artifact names and immutable review records remain unchanged. The legacy v4.1 Formal Dry-run approval continues to reject current v4.2 content; neither the migration nor a new CI receipt can reapprove it.

The native gate emits `drf-ci-evidence-v1` as an additional artifact and binds its canonical digest to `cif-gate-v1`. The configured identity includes exact upstream/custom SHA, both patch hashes/revision, reviewed common/platform adapter signatures and Windows ARM64 supplemental recipe, target/runner/configuration, recipe/policy digest and CIF plan digest. Same-run aggregate report digests and distinct variant prepared-source manifests are required. Actual runner image and installed toolchain observations, artifact archive provenance, freshness and trusted cross-run lookup are not yet captured. Cross-run reuse and Release Dry-run reuse are explicitly disabled; no production artifact promotion is implemented.

The remaining migration must unify the actual Stable/Nightly dry-run build entrypoints with existing shared CD workers, collect complete runtime/toolchain and artifact identities, preserve signing/publication authority, and test all consumers before retiring the wrapper.

### Independent native-only DRF entry (PR B candidate)

The read-only `dry-run-manual.yml` entry and the isolated Stable/Nightly `formal_source_sha` route both plan the exact current reviewed 1.5.5 candidate (`c8fcee54fa301850cbe22190e0c2dc38ba4f67bf`) and call the reusable `dry-run.yml`. Stable/Nightly Formal requires non-main `dry-run`, no legacy Wayland, force retry or router inputs. It does not renew the historical v4.1 approval. A manual native-only plan has an explicit purpose and caller kind, cannot pass `CIF Required Gate`, and cannot authorize release. The retirement stack removes the compatibility wrapper; it must not merge until hosted acceptance of the replacement callers. Ordinary production-configuration CD dry-run and draft jobs are unchanged; secret-dependent configuration validation remains isolated in CD. No cross-run or production evidence reuse is enabled.

### Ordinary Release Dry-run planning

Stable/Nightly ordinary `dry-run` invokes the same read-only planning module in the source-resolution job. It records `drf-release-plan-v1` in `drf-release-plan-<run>-attempt-<attempt>` before dedup, including the exact resolved source, patch hashes, recipe digest and expected target set. Existing channel admission and the real CD workers remain mandatory; the plan is not a native receipt and never authorizes production release or reuse. Dedicated legacy Wayland targets stay Nightly-only. No secret or worker credential is passed to the planning step. Full extraction and authenticated execution evidence remain separate acceptance work.

The shared read-only `release-execution.yml` entry is required before ordinary Stable/Nightly source preparation. Dry-run checks exact same-run artifact selectors before downloading, reconstructs the plan from the resolved identity and requires complete canonical equality. Draft does not consume DRF plan evidence; existing main/preflight/signing/aggregation gates remain mandatory. This verifies the execution plan, not native completion, production credentials, or release eligibility. Existing shared platform workers still perform the builds.

### Native completion evidence (CI-only)

`native_completion.py` records observed worker OS/architecture, image metadata, Rust/Cargo/CMake, vcpkg commit, platform-specific Flutter/Xcode/NDK versions when observable, and the actual Docker image ID for Linux after real fixture package verification. The Linux compiler container's effective tools and Windows ARM64 embedded bridge/engine are not attested by these host observations. Null means unavailable, not inferred; Linux image identity is mandatory. Reports bind the exact target, same run and actual worker attempt, prepared-source digest and package inventory digest. Scoped aggregates require these records for every planned target; the final receipt binds the per-target digests and attempts. Historic non-CIF callers retain their previous report shape. No installable fixture or production secret is retained, and cross-run and production reuse remain disabled. Ordinary CD completion receipts are a separate remaining migration.

### Ordinary CD completion and stacked development

After existing Stable/Nightly package qualification, ordinary dry-run records a metadata-only `drf-release-completion-v1` receipt. It rechecks the exact resolver plan, source/run identity, required full target coverage, worker metadata and package checksums against the qualification inventory (and legacy Wayland report where applicable). It is not a producer-attempt attestation, a credential-safe production cache key, or permission to reuse any artifact. The existing credential-bearing CD worker and draft/signing routes remain unchanged. Only the explicit same-repository CIF stack edges in `native_scope.py` admit native CI fixtures on non-main PR bases; production and fork contexts remain denied.

Historical DRF metadata may be inspected by the read-only BRF `drf-observe` job (`scripts/ci/evidence_admission.py`). It accepts only successful same-repository main history with the exact unexpired current-attempt artifact and validated archive/receipt identity. `OBSERVED_METADATA_ONLY` never grants build skips, cross-run reuse or production eligibility. Actual effective-toolchain attestation and verified producer/package provenance remain prerequisites for any future reuse.

### Retirement stack

The current CIF, standalone manual, Stable Formal and Nightly Formal callers all use `dry-run.yml` with a required explicit plan. The old forwarder and the empty-plan source-selection fallback are removed. Scoped and full native evidence checks are mandatory; the Linux worker retains its existing implementation and prepared-source reuse. Historical workflow paths, artifacts and recipe review records are not rewritten. The ordinary CD secret-dependent build, signing and release gates remain unchanged.

Merge this stack only after hosted verification of the new caller graph, scoped/full native evidence, standalone and Formal dispatch, and ordinary Stable/Nightly dry-run. Until effective toolchain and producer provenance are established, historical metadata observation does not authorize reuse. Roll back by reverting the retirement commit, not by weakening evidence gates.

### BFP Linux dependency-image pilot (stack 4)

`bfp-linux-pilot.yml` is an explicit CI-only manual measurement, not a CIF native matrix replacement. Select the exact reviewed source SHA, Linux architecture, and `fresh` or `paired`. Both modes compile and independently check Standard and SOS on the same native runner. The paired mode shares only the dependency install image within one job and attempt, bound to the actual base digest, image ID, rendered install recipe, custom/upstream SHA and architecture. The fresh control builds the image twice without Docker layer cache; both variants use the same pinned base and install recipe. Each variant uses its own fresh source extraction, mutable vcpkg checkout, workspace and package report. Rust/Flutter are still installed per container. No credentials or source enter the image context; retain metadata only. Neither mode authorizes a build skip or release.

Compare fresh and paired for both architectures, with independent workers from the same source as an additional elapsed-time/billed-minutes baseline. Record actual image build count, setup/build duration, runner image, package checks and failure isolation. No automatic rollout or cross-run admission until the hosted results, effective toolchain provenance, and safe invalidation are reviewed. A failed trial is not an excuse to relax the 15-target gate; rollback is to keep the existing independent worker path. A retry of the pilot must start a whole new attempt, not reuse a partial local pool.
