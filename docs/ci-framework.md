# CIF — CI Framework

Refs #292, #293. See [fixed baseline audit](audits/cif/baseline.md).

`ci.yml` remains named **CI - Patch and Build compatibility** and is the ordinary PR entry. `metadata/ci/impact-rules.json` is a conservative allowlist: reviewed text-only paths run L0; platform-local and SOS-only changes run L2; other, shared, deleted/renamed across scopes, empty or unavailable diffs run L3. Actual target IDs/runners come from `metadata/platform/matrix.json` and are checked against the existing qualification planner (13 base + 2 supplemental). Docs with policy/evidence are not assumed safe.

| Level | Scope |
|---|---|
| L0 | Syntax, matrix and active patch integrity, CIF contracts, documentation summary; no native build. |
| L1 | Exact-source compatibility and qualification evidence; explicit manual compatibility/router or post-merge known platform-only changes. |
| L2 | L1 plus affected native targets and targeted auxiliary checks. Historical PR regression checks remain enabled. |
| L3 | Full 15 target fixture plus required auxiliary checks. Shared/unknown changes and weekly schedule. |

Ordinary CIF runs share a concurrency group per head repository and branch, across PR, main push, scheduled and reviewed-source manual requests. New runs replace queued and active predecessors. The existing serialized exact-upstream stable-router compatibility group is separate and is not cancelled by branch CI. Manual full runs use the reviewed exact 1.5.5 candidate, not a moving upstream ref; select `full_validation=false` for exact-ref compatibility. Scheduled runs are weekly Sunday at 03:27 UTC. The exact 1.5.5 CI-only fixture is authorized only for same-repository PRs to main, the explicitly allowlisted same-repository stack edges, or explicit CIF contexts (main push/schedule and manual branch dispatch); forks cannot enter it. Production admission is unchanged.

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

`bfp-linux-pilot.yml` is an explicit CI-only manual measurement, not a CIF native matrix replacement. Select the exact reviewed source SHA, Linux architecture, and `fresh` or `paired`. Both modes compile and independently check Standard and SOS on the same native runner. The paired mode shares the dependency install image within one job and attempt and may reuse vcpkg third-party binary archives through vcpkg’s native ABI matching if the dependency manifests agree. The image is bound to the actual base digest, image ID, rendered install recipe, custom/upstream SHA and architecture. The fresh control builds the image twice without Docker layer cache; both variants use the same pinned base and install recipe. Each variant uses its own fresh source extraction, mutable vcpkg checkout, workspace and package report. Rust/Flutter are still installed per container. No credentials or source enter the image context; retain metadata only. Neither mode authorizes a build skip or release. The pilot records the rendered build recipe digest and optional per-variant host observations, without an extra installed Debian package fingerprint. `bfp-linux-compare.yml` manually accepts two successful exact pilot run IDs (`fresh` and `paired`), validates exact attempts and archive digests, reconstructs both pilot reports from target receipts, and requires matching source, target architecture, runner label and reviewed recipes. Rolling base-image, runner and tool changes (or unavailable observations) are reported as diagnostic differences rather than admission failures; comparisons remain descriptive and cannot establish causal savings. It reports image preparation, inclusive build, worker occupancy, summed job duration and execution span separately; these measures overlap and must not be added together. No billed time is inferred. A single matched pair is exploratory, not a statistical or rollout decision. Repeat cold/warm matched trials and inspect actual provider billing before any scheduling change. It does not attest in-container compilers or authorize reuse. The metrics pilot is permitted on the reviewed `stack/cif-bfp-metrics` and `stack/cif-bfp-pools` branches as well as the existing pilot branch and main. If new workflows cannot be dispatched until they exist on the default branch, collect evidence using an explicitly approved testing entry after integration; do not bypass GitHub's workflow-dispatch restrictions.

Compare fresh and paired for both architectures, with independent workers from the same source as an additional elapsed-time/billed-minutes baseline. Record actual image build count, setup/build duration, runner image, package checks and failure isolation. No automatic rollout until hosted results and safe isolation are reviewed. Prefer upstream-managed SDK/download/dependency caches and native cache invalidation, not an extra manually maintained toolchain fingerprint registry. Cross-run final installation packages remain ineligible for reuse. A failed trial is not an excuse to relax the 15-target gate; rollback is to keep the existing independent worker path. A retry of the pilot must start a whole new attempt, not reuse a partial local pool.

### Exclusive CIF scheduling and draft Stack CI

A single `ci.yml` plan selects exactly one `validation_mode`: NORMAL (L0–L2), FULL (L3), or NONE (deferred verified draft stack ancestor). FULL includes the same baseline checks within its one DAG; it never triggers a second NORMAL pipeline. Exact-ref upstream-router compatibility is a separate source identity and retains its serialization. Manual reviewed-source, main push, PR and scheduled validations share a branch concurrency group independent of SHA and validation mode. This is latest-wins scheduling, not cross-run build evidence reuse.

Each discovered linear draft integration chain is verified against live same-repository PR metadata, exact parent SHAs, Git ancestry and the checked-out merge commit. Only its tip runs FULL against the cumulative main-to-tip changes. Intermediate plans perform classification only (no Fast CI, native jobs, dashboard or acceptance gate), record NONE, and cannot mint a PASS receipt. The tip gate reconstructs the live stack and rejects drift. A separate limited Actions-write control job requests cancellation only for exact active ancestor `ci.yml` PR runs after confirming an active tip run. It does not cancel releases, push/manual runs, other branches or stale identities. The status of cancellation is observable separately; an accepted request is not a completed cancellation.

Discovery uses open same-repository draft PR head/base relationships, not branch names. Only a complete linear chain rooted at main may defer; a standalone PR remains ordinary. Multiple chains remain separate; ambiguous, divergent, non-draft or broken connected chains fail closed. Reconcile/retarget and revalidate against the resulting main before merging individual layers; a passing cumulative tip does not prove every intermediate state or give it independent merge authority. The policy leaves CD and signing unchanged. Hosted validation of cancellation permission, ancestry drift and tip-only scheduling remains required.

### Branch-local latest-wins CI and validation debt

For ordinary non-stack CIF, the newest run replaces the previous run in the same head repository/branch group. NORMAL → NORMAL stays NORMAL (unless the union of outstanding changes itself requires FULL); NORMAL → FULL, FULL → NORMAL, and FULL → FULL all execute FULL when the older FULL is unfinished. Requested, queued, pending, waiting and in-progress runs are superseded through GitHub concurrency; completed failures, timeouts, cancellations and other non-success conclusions do not occupy a slot but do not clear validation debt. A verified successful gate that completed before the new request clears the inherited obligations.

`branch_ci.py` reads bounded exact-attempt prior plan and gate archives using a read-only token, checks source/run identity and archive digest, and records inherited FULL or the union of outstanding NORMAL paths in the current plan. Missing, expired, invalid or incomplete history forces FULL. The final gate rechecks the live head/base and workflow run ordering. No historical build result is promoted or substituted; all required jobs of the new plan still run. Exact-upstream manual compatibility and the stable router deliberately remain separate validation identities. Do not manually rerun an obsolete run: Actions concurrency is arrival-ordered and may cancel a newer run before the obsolete-run check executes. GitHub cancellation is asynchronous and this policy does not claim instantaneous termination. Hosted validation of the new grouping, artifact API shape and cancellation/queue behavior is still required.

### Dynamic stack management

No repository variable or hardcoded branch registry is required. Open the next draft PR against the current tip branch; the classifier enumerates open PRs with bounded pagination, discovers its connected component, and checks exact Git ancestry. The control workflow uses the same discovery and requests cancellation only for live exact ancestor CI runs. A separate ordinary root PR cannot be cancelled as an ancestor of another stack. Native entry independently checks the full tip plan, parent chain and checkout before scheduling any test-only native workers. Branching stacks are not silently collapsed.

Same-branch native Actions concurrency remains immediate. GitHub cannot compute a live PR graph in a workflow-level concurrency expression before a runner starts. Do not share a fixed cross-branch group: a late ancestor event could cancel the newest tip. Cross-branch cancellation therefore remains API-based and depends on a control runner being scheduled; pre-existing runs in legacy groups may need a one-time operator cleanup. The old `CIF_STACK_TIP` variable is ignored by the dynamic policy and can be removed after migration; it may still affect older branch workflow revisions until those are retired. No production workflow participates.

There is no persisted stack registration to clean up on closure/merge. On an unmerged same-repository draft leaf closure, `stack-ci-control.yml` checks the exact live closed child, parent, ancestry and surviving linear chain. It selects only the latest exact parent `ci.yml` PR run; it replays **all jobs** (not just failed jobs) against the original event so classification sees the new graph. If the parent has already started a new exact run after closure it is not replayed. An older active exact parent run is cancelled and must reach a terminal state before replay. After a valid parent request, the controller also cancels active exact closed-child CI. The replayed parent remains FULL as a stack tip; a singleton root with an exact closed-child history at its current head also forces FULL. No child evidence is inherited as acceptance.

Do not replay an older parent event if its head/base changed, a newer branch run exists, the child reopened, the chain branches, a middle layer closes, or the parent is not an open draft. For a merged child, rely on the changed parent's fresh synchronization and reconcile/retarget the stack rather than replaying pre-merge CI. If no exact current PR run exists or GitHub rejects replay (including expired runs), surface a blocked restoration and request a fresh PR validation. Replays use the workflow revision of the original run; older branches must be migrated before this feature can be relied on for singleton FULL restoration. The closure controller requires a runner and Actions write permission; automatic cancellation/replay requests and actual completion are separate. Hosted closure/replay acceptance remains required.

### BFP portable dependency pools (PR A, CI-only rollout candidate)

The existing prepared-source and Bridge artifacts are the GlobalPool; no second source fetch or Common-patch pass is introduced. The portable crate-archive pool partitions by hosted OS/host architecture and exact Cargo.lock, so Android's three target ABIs can restore the same download cache. The architecture pool partitions vcpkg binary archives by host OS/arch, platform, target arch, reviewed vcpkg revision and dependency manifest content. vcpkg itself decides ABI compatibility; there is no manually maintained compiler/SDK fingerprint. These keys omit variant deliberately, while each worker retains its own installed tree, source, build directories and package checks. Cross-run cache entries are optional acceleration, not build evidence. Cold concurrent workers may still compile duplicate dependencies; no claim of same-run cross-runner sharing or measured savings. Linux host Cargo cache is not the Docker compiler's Cargo cache.

Ordinary DRF native CI workers restore/save only these narrowly scoped caches; `CIF_BFP_CACHE=off` disables the new cache steps. Production workers do not consume this cache namespace. Do not cache modified Flutter SDKs, Gradle scripts/compiled transforms or the Gradle user home, prepared source, native client outputs, package/signing material or credentials. Keep the 15-target matrix and all existing qualification gates. A cache miss runs the normal dependency installation; cache service failures are nonblocking for independent workers. The opt-in Linux paired pilot additionally shares local vcpkg archives only after exact manifest match; fresh control disables this pool and both modes build both products.

The Flutter archive pool automatically resolves the existing reviewed SDK version and executable architecture against Flutter's official stable release manifest, restores only the compressed archive, verifies its official SHA-256 before use and extracts a private SDK. Cache keys are derived from the official archive identity, not a maintained version registry. A missing or corrupt archive is fetched again; the original pinned Flutter setup action remains the independent-worker fallback. Windows ARM64 retains its reviewed x64 SDK bootstrap and native Dart/ARM64 engine checks. Android's three ABIs can share the same host Flutter archive and Gradle's `caches/modules-2/files-2.1` dependency downloads (keyed by project Gradle/lock inputs). Gradle still resolves dependencies normally. No Android ABI build directory, NDK-dependent output or APK is shared. GitHub cache visibility and first-run concurrency may limit hits.

#### Optional desktop paired scheduling

`CIF_BFP_DESKTOP_PAIR=on` enables the CI-only same-runner trial when `CIF_BFP_CACHE` is not `off`. Unset it (or set `off`) for the normal independent-worker path. Set variables before starting a new run; do not switch modes by rerunning individual failed jobs. Only a planned Standard/SOS pair with identical platform, architecture and runner can collapse into one scheduling row. Scoped single-variant runs stay independent. Windows x64/ARM64 and macOS Intel/ARM64 have paired paths; Android remains three independent workers. The first variant prepares host tools and a verified Flutter archive; the second independently verifies its source and reviewed recipe, discards installed vcpkg libraries/buildtrees/packages, re-extracts a clean SDK from the same archive and uses a private pub cache. Third-party native archive sharing is allowed only for matching dependency manifests and vcpkg's ABI checks. Windows x64 reuses the same checked custom engine archive and helper; Windows ARM64 repeats the native Dart/engine transformation and checks. The Mac ARM64 Bridge is restored and verified per variant. Both variants run the existing build and package checks and publish separate metadata reports with original artifact names. A first build failure does not suppress the second after common setup succeeds, but shared setup failure blocks the trial. A paired SDK preparation failure requires rollback to independent workers; no partial PASS is issued. All 15 target receipts remain mandatory for FULL. With desktop pairing alone the 15 target workers project to 11 native jobs; Linux remains independent in the regular matrix. This is a scheduling count, not a performance result.

The job summaries record actual cache observations and SDK preparation durations; no hit or duration grants qualification. Compare cold/warm trials and paired/independent runs at the same reviewed source and recipe, record provider job duration and separately inspect billed minutes, and verify variant isolation and failure recovery before changing defaults or extending caches to credential-bearing CD. Hosted validation and measurements are required; no final-package cross-run reuse or production rollout is authorized.

Hosted PR A correction: #310 run 48851854918 restored incomplete NDK trees on Android ARM64 and ARMv7, while the fresh x86_64 NDK compiled successfully. Disable setup-ndk local-cache; verify actual clang and clang++ executables before vcpkg. Other portable download caches remain enabled. No extra version registry or production change.

### BRF dependency recovery

CI-only pinned POSIX Git fetch and formal Intel macOS locked Cargo prefetch retry transient network diagnostics after 10 and 30 seconds within 300 and 600 seconds respectively. Git source verification still runs before checkout. Cargo must preserve the lock. Fetch logs contain status, retry count and elapsed time only. CocoaPods retries only the install command on CDN DNS errors, including in shared CD workers. These local retries do not authorize a fresh job after exhaustion.

The read-only BRF observer recognizes failed Android host APT fetches and rustup distribution DNS errors, along with runner capacity/communication failures and SDK download exhaustion. No job replay or artifact retention prerequisite exists; in-job dependency retry budgets are unchanged. For terminal jobs with exactly one started step still marked in progress by GitHub, the dashboard reports that step separately from a concluded failure. This records the last known phase even if logs are unavailable; it does not prove which command caused a runner disconnect.

### BRF integration (observation only)

The trusted default-branch completion observer records timing and failure categories for same-repository CI and protected-main Stable/Nightly/manual DRF. No historical source/bridge/package download or retained-artifact check, recovery candidate selection, Actions mutation, or attempt correlation. The worker label mapping is independent of recovery and remains available for timing. Stable/Nightly routers own bounded fresh-run dispatch, while explicit DRF requires a new manual dispatch. Historical Proof inspection is a separate metadata-only job. ACF may delete binaries before or after observation without affecting BRF diagnosis.

CIF branch advice independently checks the latest branch run, live PR head/base/merge and stack topology. It deliberately has no Actions write permission: an externally replayed CIF job can enter the latest-wins concurrency group ahead of the latest event, and the REST API has no atomic compare-and-rerun primitive. Do not enable automatic branch-CI replay until the scheduler can preserve newer runs under that race. No production, signing, router, formal CD or existing Tag/Nightly observer policy is changed. No cross-run output reuse; no package promotions. BFP paired workers are not retried automatically when a fixed-name report may already exist.

#### Acceptance checklist (do not confuse local tests with hosted qualification)

- [ ] Exact latest stack tip FULL: 15 independent target receipts and CIF Required Gate; older stack CI inactive.
- [ ] Confirm ARM64/ARMv7 fresh NDK interface and packages pass; observe BFP independent cache hit/miss, then compare cold/warm and optional paired workers before any default change.
- [ ] Hosted native-only DRF success and a failed/cancelled run: verify independent BRF diagnosis and ACF cleanup, then verify fresh-run rather than job replay. Observer must exist on default branch; never fault-inject production.
- [ ] Hosted L0/L2 and latest-wins stack lifecycle checks; normal CIF observation remains read-only. Verify supersession and duplicate events.
- [ ] Ordinary Stable and Nightly CD dry-run completion receipts, formal native-only routes, source/variant integrity, unchanged signing and release boundary; no historical approval renewal or production action without authorization.
- [ ] Compare measured time, queueing, runner occupancy, cache hits, and failures. CD cache rollout, Linux default pairing, and production release remain separate decisions after evidence and review.

### macOS runtime

The shared macOS setup uses the upstream Xcode libclang approach on both architectures. For older recipes it drops LLVM from the create-dmg install command. The 1.5.5 Intel optimization additionally checks Xcode libclang and installs the hash-verified create-dmg archive privately. Validate both Standard and SOS on hosted runners.

### RustDesk 1.5.5 dependency overlays

For c8fcee54fa301850cbe22190e0c2dc38ba4f67bf only, the v4 preparation step checks the original and resulting Cargo.lock hashes before applying common patches. The overlay imports the upstream openssl, openssl-src, openssl-sys, zstd-safe and zstd-sys lock entries. The Linux worker also substitutes the reviewed libdrmtap 0.6.3 commit after verifying the stock build.py. Package reports record the actual library revision. Other upstream commits keep their own dependencies. These overlays are tracked by the custom repository SHA and file inventory, separate from the shared v4.2 patch series. Rebuild and validate both variants before release.

### Nightly live dependency and patch snapshot contracts

Nightly imports only the exact development v4 patch snapshot and validates the generated changelog using explicit UTF-8 on every platform. Never bypass stale content or hash checks.

Unified Linux DRM follows the immutable official RustDesk dependency pin. Known reviewed pins keep their fixed versions (0.6.1 and 0.6.3); for a new pin, derive the version from the committed libdrmtap Meson project declaration, not the package filename or a default version. The build verifies the dependency checkout and its unchanged declaration; fan-in independently resolves the same immutable commit from the fixed official repository, with only a bounded process-local cache. Prepared-source pin, build report, DEB/RPM library name, SONAME link, architecture, upstream ABI gate and test evidence must agree. Unsupported ABI major, unavailable or ambiguous declaration, mismatched commit and modified version file fail closed. No new release or signing authority is granted. This includes upstream libdrmtap 0.6.4 and future compatible 0.x versions, subject to all existing native tests and package gates.

### Post-run observations (#293)

The CI dashboard includes observation.json when API data is available. With
authenticated read-only gh access, compare completed runs using
`python3 -m scripts.ci.run_audit RUN_ID [RUN_ID ...] --output observations.json`.
Record hosted L2 and FULL separately. Check the planned scope before interpreting
the 15 fixture slots. Report names can survive retries. Missing names can also
mean expired or unavailable inventory. Verify report contents, SHA, receipt
and gate independently. Route labels are hints derived from workflow titles.

Collect manual DRF, Stable Formal, Nightly Formal, ordinary Stable (#315) and
ordinary Nightly dry-run independently. Ordinary CD needs its own release
completion evidence. Record BRF recovery, cancellation, parent resumption,
Nightly proof, Stable fallback and negative signing/publication tests separately.
An observation never grants admission or closes an acceptance item.

### BFP observations (#314)

The timing section maps each target to job IDs. Empty or multiple IDs need
review. Each paired worker contributes once. Only the latest execution per
job name survives, grouped by its own attempt. Positive completed intervals
give observed concurrency, span and worker seconds, excluding incomplete
timings. These are neither billing totals nor DAG critical paths. Creation
to start includes possible dependency and scheduling delays. Steps at least
600 seconds are ranked for log review. Missing timings stay null.

#### Partial Formal baseline, reviewed 2026-12-13

Approximate first-to-last available log timestamps in seconds. These samples
lack verified attempt and cache state. Do not compare them as cold/warm trials.

| Run and job | Worker | Log span (s) |
| --- | --- | ---: |
| [49011661331](https://github.com/billradar/rustdesk-custom/actions/runs/49011661331/job/150756235750) | windows · aarch64 · standard | 1991 |
| [49011661331](https://github.com/billradar/rustdesk-custom/actions/runs/49011661331/job/150756235752) | windows · aarch64 · sos | 2091 |
| [49011661331](https://github.com/billradar/rustdesk-custom/actions/runs/49011661331/job/150756235817) | macos · aarch64 · sos | 2266 |
| [49011661331](https://github.com/billradar/rustdesk-custom/actions/runs/49011661331/job/150756235835) | android · aarch64 · standard | 1407 |
| [49011661331](https://github.com/billradar/rustdesk-custom/actions/runs/49011661331/job/150756235852) | macos · x86_64 · standard | 2197 |
| [49011715755](https://github.com/billradar/rustdesk-custom/actions/runs/49011715755/job/150756290612) | windows · aarch64 · standard | 2002 |
| [49011715755](https://github.com/billradar/rustdesk-custom/actions/runs/49011715755/job/150756290677) | windows · aarch64 · sos | 1999 |
| [49011715755](https://github.com/billradar/rustdesk-custom/actions/runs/49011715755/job/150756290680) | android · armv7 · standard | 1322 |
| [49011715755](https://github.com/billradar/rustdesk-custom/actions/runs/49011715755/job/150756290709) | android · aarch64 · standard | 3129 |
| [49011715755](https://github.com/billradar/rustdesk-custom/actions/runs/49011715755/job/150756290717) | macos · aarch64 · standard | 2113 |

Android aarch64 varies by 1,722 seconds. Inspect dependency downloads, 429
responses and Gradle compilation before attributing the gap. Intel Standard
alone cannot establish both DMGs or gate success. Still needed are #1245
final timings, comparable source and recipe IDs, Windows ABI and cache logs,
Linux pilot controls, billing and rollback trials. Production remains out of scope.

## BFP resource, cache and compiler observations (#314)

First batch: observe all shared native entry host CPU/memory/affinity and Linux cgroup v2 limits, repair optional Cargo/vcpkg/Gradle archive saves with explicit restore/save actions and exact admitted keys, and report successful restore misses separately from unavailable observations. CI/CD namespaces and existing cache rollback variables stay unchanged; no client binaries, target directories or compiler outputs are cached. Save only after successful worker steps; no Post Job output lookups.

The bounded Intel macOS formal CI pilot requests Cargo, vcpkg and CMake concurrency based on logical CPUs and a conservative memory budget (2 GiB reserved plus 2 GiB per job). Preserve explicit overrides; unknown resources retain tool defaults. `CIF_BFP_PARALLELISM=off` restores default scheduling. Other architectures, Docker inner recipes, Gradle, Xcode and CD scheduling are intentionally unchanged pending measurements. `CIF_BFP_TIMINGS=off` disables the Intel Cargo diagnostic wrapper. The wrapper adds stable `--timings` only to ordinary `cargo build` invocations, without changing release profiles or compiler flags. Raw HTML stays local and is removed with the fixture source; optional metadata includes numeric unit durations and top crate names only. Host child CPU and RSS are partial observations, not full process-tree or Docker resource accounting; elapsed phase measurements can overlap. No metrics authorize build skip, qualification, release or reuse. Cold/warm and off/balanced comparisons, actual cache-save evidence and full hosted gates are still required before wider rollout. No LTO/codegen/linker experiments in this batch.

Hosted run 49204882885 confirmed Intel CI Cargo timing generation, resource and requested-job observations, and explicit Cargo/vcpkg archive save success for Standard. Both Intel workers were cold for these dependency pools; SOS's later same-key save lost the benign immutable-cache reservation race. The telemetry parser accepts colored Cargo output and vcpkg's `All requested installations completed successfully in: 10 min` format, and records Flutter macOS start-to-success wall time separately from tool-reported Xcode time. This CI run does not establish a controlled release speedup. A subsequent same-scope warm-cache run and same-source off/balanced comparison remain necessary before compiler experiments or production admission.
