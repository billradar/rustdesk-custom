# AGENTS.md — RustDesk Custom Project Guide and Agent Contract

When Codex contributes to a change, preserve the original author and other co-authors. Include the following trailer exactly once in the final trailer block of the commit or squash message, separated from the body by a blank line.

    Co-authored-by: Codex <noreply@openai.com>

This file is the first-stop guide for AI agents working in `billradar/rustdesk-custom`. It must explain both **what this repository actually is** and **how an agent is allowed to change it**. Read it before editing code, metadata, patches, workflows, release logic, or documentation.

Treat this as a project map, not a substitute for source inspection. If a detail here disagrees with the live workflow, script, contract, or canonical metadata, verify the implementation and update this guide in the same scoped change.

## 1. Project identity: what this repository is

`billradar/rustdesk-custom` is a **maintenance, patching, build, qualification, signing, and release-automation repository** for customized distributions of the official `rustdesk/rustdesk` project.

It is intentionally **not a full copy of the RustDesk upstream source tree** and should not evolve into an independently maintained source fork. The official upstream source is fetched at a specific revision when a workflow runs. Custom behavior is carried as reviewed patchsets in this repository. Build and release automation then prepares source trees, builds configured targets, validates artifacts and provenance, records qualification evidence, and optionally performs a separately gated Android production-signing operation.

The project optimizes for:
- explicit upstream and custom-repository revision identity;
- small, reviewable, version-bounded customization patches;
- repeatable source preparation and build configuration;
- platform/variant policy defined in machine-readable metadata;
- artifact integrity and provenance validation;
- executable architecture and security contracts;
- a strict separation between ordinary CI and privileged production signing;
- release gates that fail closed instead of silently bypassing missing evidence.

A green compile is only one stage. It does not by itself prove a valid artifact, a qualified release, a production signature, a published release, or working remote sessions on real devices.

## 2. Product and customization model

### Variants

- **Standard** uses the shared/common customization patchset.
- **SOS** uses the same shared/common patchset plus the SOS-specific patchset.
- Standard and SOS must be prepared from the same locked upstream source identity for a comparable build batch, but each variant must use an independent prepared source tree so variant-specific changes cannot leak into the other variant.
- Do not assume SOS exists for every platform. The platform matrix, not the variant name or README table alone, determines enabled/required targets.

Current patchset layout:
- `archive/abandoned-patchsets/v1/common/`: `0001-hbb-server-defaults.patch`, `0002-client-defaults.patch`, `0003-hide-cm-setting.patch`, `0004-cm-background-window.patch`, `0005-custom-release-updates.patch`, `0006-public-branding.patch`.
- `archive/abandoned-patchsets/v1/sos/`: `0001-sos-mode.patch`, `0002-sos-home.patch`, `0003-sos-settings.patch`.
- `archive/abandoned-patchsets/v2/` contains the corresponding common and SOS customization generation for the newer upstream API boundary.

Common `0004` gives the Flutter CM a hidden native startup, serialized manual-only visibility policy and a local tray “Current connections” command. It keeps the main window on upstream logic. Manual requests are latched in CM Rust state and polled through the existing bridge; no bridge API regeneration is needed. `scripts/validation/cm_window_contract.py` guards prepared-source wiring and executes the pure-Dart policy when Dart is available. Native UI/real remote sessions remain unverified until exact-package testing.

These filenames are useful orientation, not a complete semantic specification. Read the patch before changing or describing its behavior.

Common `0005-custom-release-updates.patch` in both generations implements latest-only client updates from the build repository embedded via `GITHUB_REPOSITORY`; forks use their own latest Release without editing URLs. Missing/invalid identity fails closed. No client Nightly channel or beta opt-in exists. Stable prepared-source identity must receive the patch revision from Tag preflight; the source inventory binds its embedded identity, including repository ownership. Exact package/flavor matching and GitHub API size/SHA256 verification precede a user-confirmed system-installer handoff. Historical v1/v2 updater signatures remain deferred. Current v3.4 verifies GitHub native immutable Release proofs with the service CA/TSA and exact schema-v2 typed package selectors; numeric repository/owner IDs are embedded during preparation. Android production signing stays unchanged. Keep the upstream verifier separate and disable unattended official/root installers for custom builds. Read `docs/client-updates.md` and run `scripts.validation.client_update_contract` with affected contracts; policy tests do not prove device installation.

Common `0006-public-branding.patch` adds display-only branding with 20 base repository Variables, 24 optional language overrides and five reserved image inputs. Missing/empty values use upstream or documented derived defaults; empty image inputs preserve assets, nonempty reserved inputs fail explicitly. Freeze public variables once, apply before source inventory, and verify `branding_sha256`; never route Secrets into branding. Keep internal APP_NAME/package/service/URI/configuration/signing identity and original attribution intact. Existing completed-release deduplication is unchanged; Variable edits apply to a fresh eligible build, not an overwrite. Read `docs/branding.md` and run `scripts.validation.branding_contract` and affected source/package contracts. The installer heading helper preserves the title/description order across upstream Row/Table layouts. Wayland DEBs apply branding before the mandatory variant summary label, which remains independently validated.

About pages derive display-only `version-custom.patch-revision` and Standard/SOS labels from the validated prepared-source update identity. CI/Nightly never claim a Stable revision. The Wayland lane alone sets its generated display flavor before compilation; package and prepared-source checks bind the display to actual source identity. Keep native/package/protocol versions and update comparison logic unchanged.

Windows x64 packaging stages checksum-pinned official printer driver and adapter archives through `scripts/build/windows_printer.py` before EXE/MSI generation; `scripts.validation.windows_printer_contract` covers integrity and missing payload failures. The official INF supports NTamd64 only; ARM64 records printer support as unsupported and must not ship the x64 driver as native ARM64. About variant labels follow the existing branding language resolver.


### Legacy Nightly Wayland unattended build flavor

Stable 1.5.5+ uses the ordinary Standard/SOS Linux targets with integrated DRM and DRM Wake; no independent build flavor or assets. Exact 1.5.5 unified DRM remains CI-only until production admission. The old split workflow and its negative/provenance contracts are retained solely for historical Nightly compatibility; do not dispatch them from Stable.

- `.github/workflows/wayland.yml` is a reusable internal legacy Nightly build selected by resolved source ancestry, using the same-run prepared Standard and SOS sources. Unified sources must not dispatch it. No separate manual trigger remains. Stable rejects dedicated Wayland aggregation.
- `build-wayland-target.yml` reuses the matching verified Standard/SOS source and records `build_flavor: unattended-wayland` separately from the source variant.
- Canonical legacy x86_64/ARM64 targets are isolated in `metadata/platform/legacy-wayland-targets.json`, excluded from the generic matrix and explicitly opted into the historical workflow (`workflow_enabled: true`). Do not promote without real build evidence.
- `metadata/build/wayland-policy.json` pins the DRM job, packaging interface and libdrmtap dependency. `scripts/platform/wayland.py` and `wayland_contract.py` own recipe, source, package and four-target aggregate gates.
- The resolved `separate_wayland` flag selects Standard/SOS × x86_64/ARM64 together. Variant-aware filenames, Actions artifacts and source-peer checks prevent collisions or a Standard binary being labeled SOS. Both variants keep the same Debian package identity and replace one another; never claim parallel installation. The native ABI probe checks the compiled `sos-mode` flag before packaging. Policy schema v2 and its digest require a fresh four-target batch; old two-package releases remain immutable.
- Follow `docs/wayland-unattended.md`; run the new contract and affected release contracts. ARM means ARM64 here; upstream's dedicated DRM job directly defines only x86_64.

Both Common patch generations force `allow-always-software-render=N` via `OVERWRITE_SETTINGS`, overriding saved/custom settings in all variants and platforms. Keep the structural, native-helper and compiled-MIR gates aligned; do not reduce this to a default that persisted `Y` can override.

### Patch Profile selection and abandoned generations

v3 is maintained for its registered profiles. v4 has separate pinned and live Nightly uses. Check the selected source, channel and content hashes before applying a revision. v1 and v2 have been abandoned at the user's explicit request and moved byte-for-byte to `archive/abandoned-patchsets/`. Do not edit, fix, adapt or allocate revisions for them. `metadata/abandoned-patchsets.json` freezes their complete byte inventory. Their former version mappings remain historical information in `metadata/patch-profiles.json`, but its `retired_patchsets` list blocks all CI/Nightly/Stable selection, including 1.5.0/1.5.1. There is no fallback from a retired version to v3. Historical Tags, Releases and signed artifacts are immutable and untouched. This supersedes the earlier requirement to preserve 1.5.1 rebuild availability.

The exact RustDesk 1.5.4 source `7c980dfa24fedfc700df196adfe2d6db1912a7d8` has a v4.2 **CI-only** candidate Profile. The integration PR replays the 13-target test-only fixture on the current main base; it does not grant Nightly or Stable admission. Historical v4.1 recipe approval must fail closed against the changed Common content hash. See `docs/audits/nightly-1.5.4/production-admission-review.md` for the outstanding production gates. Keep official Nightly router admission separate from compatibility and release authorization.

Official 1.5.3 selects `rd-1.5.3` / v3; v3 currently uses revision 9 with `validation_pending` lifecycle status. Revision 9 reanchors the unified diagnostic `on_close` hook after an upstream Windows privacy-cleanup insertion, preserving both the Stable 1.5.3 and later Nightly source semantics. Other unadapted versions (including 1.5.2) retain latest-maintained compatibility testing and cannot enter Stable. Existing v3 history remains append-only; run Profile, content-version and retirement contracts. Read `docs/patch-profiles.md` and `archive/abandoned-patchsets/README.md`.

v3.5 adds `0007-api-failover.patch`. Actions `prepare-source.yml` reads public `RUSTDESK_API_SERVER` and optional `RUSTDESK_API_FALLBACK_SERVER` only for v3, freezes a validated HTTPS origin pair, renders Rust/Dart policy, and binds its snapshot digest plus rendered files to the prepared-source inventory. Missing fallback disables failover; do not hardcode production endpoints or silently reuse mutable build-stage values. Account identity stays primary; strict TLS, conservative pre-send-only replay and cooldown recovery apply. Native ID/Relay dual-stack behavior is intentionally unchanged: user scope is Web/API only. Read `docs/api-failover.md`; run policy, actual-selector TLS and source/retirement contracts. Current follow-up remains serial (2s shared DNS/connect budget, 15s cooldown); 250ms connection racing, retained pooling and nonblocking recovery are blocked/pending as documented in `docs/audits/ipv6-api-failover/race-audit.md`. TLS InvalidData is terminal, and primary body-read failures affect only later requests. Desktop transport CI does not prove full clients, Android or production network availability.

v3.6 adds Common `0008-hide-deploy-ui.patch`: one default-disabled Dart UI policy omits the Android Deploy settings tile and server-triggered prompt, and guards both dialog entry points. Device provisioning APIs, CLI, server requirements, installation/update/service behavior and desktop menus stay unchanged. Run `scripts.validation.deploy_ui_contract` against prepared v3 sources; existing compatibility CI analyzes the policy/dialog files. See `docs/audits/deploy-ui/report.md`. No workflow or production configuration is changed.

### Unified diagnostic logs (v3.7 draft)

`0009-unified-diagnostic-logs.patch` adds `libs/radar_diagnostics` and the shared Logs settings page; the v3 `0001` submodule patch adapts the existing global logger instead of initializing a second one. Optional persistence is off by default. Never import or export arbitrary legacy text, payloads, exception messages, tokens or keys. The new store accepts closed typed fields, HMAC identifiers and validated build metadata. Android uses private active storage and the existing SAF export channel. Legacy app-managed error files are metadata-only; OS-owned crash/driver reports and historical raw files are outside the managed exporter. This is a Draft with acceptance gaps, not a claim of complete module diagnostics or four-platform runtime success. Read `docs/audits/unified-logs/report.md`; run `scripts/validation/diagnostic_logs.py` on actual prepared source. No deployment, signing, production workflow dispatch, router re-enabling or merge is authorized for this work.

### CI Framework (CIF)

ACF (Artifact Cleanup Framework): Stable/Nightly ordinary Draft/Dry-run and explicit manual/formal DRF accept only the first attempt of a new Run; no targeted replay or historical client binary reuse. The BRF observer is read-only; release routers keep their existing bounded fresh-dispatch policy, while a failed explicit native Dry-run requires a fresh manual dispatch. Ordinary CIF stack lifecycle replay is separate and is not a release/DRF worker. Preserve within-attempt source preparation, compile, signing, qualification and release handoff, and vetted dependency caches. Do not tighten the historical Proof reader to reject already-qualified older multi-attempt receipts. ACF runs from trusted main after the selected workflow completes (including failure/cancellation), inventories the exact run and all terminal jobs, verifies numeric repository and artifact ownership, and deletes only closed-list transient artifacts by ID with live-state checks. Retain Source Lock, Nightly discovery, DRF receipts, release attestation, metadata-only qualification/checksums and diagnostics. Delete known legacy binary-containing aggregates as whole artifacts without migration; retain independent metadata and hold unknown or ambiguous report-only/mixed artifacts. The explicit main-only artifact-history.yml workflow previews bounded historical inventories and, only with explicit IDs and delete=true, verifies the same-run inventory plan and applies exact-ID deletion with compensation receipts. No historical artifact contents are downloaded. Proof artifacts remain in the original run. Never mutate Release assets, Git tags, signing keys or caches. See docs/artifact-cleanup.md.

Ordinary PR validation is orchestrated by `ci.yml` and `scripts/ci/` from `metadata/ci/` and the canonical platform matrix. The reusable CI-only `dry-run.yml` owns the native validation DAG; the obsolete `build-validation.yml` compatibility forwarder is removed in the retirement stack. Every current caller must supply a verified explicit `cif_plan`; the Linux fixture worker and historical approval paths remain intact. `scripts/ci/dryrun_evidence.py` binds configured recipe, source, patch, matrix and aggregate evidence to the exact CIF plan and same run. Each planned fixture worker now attaches a metadata-only `drf-native-completion-v1` record after real package checks and before deletion. It binds source, target, attempt, package inventory digest, observed host runner and tool versions, and Linux build image ID; missing optional version probes remain null. Aggregate and final gates require exact completion coverage. These are partial worker observations, not a compiler attestation, and do not permit cross-run or production reuse. Preserve release boundaries until Release Dry-run migration is independently verified. Keep the workflow name and `CIF Required Gate` stable. Unknown changes fail closed to the full CI-only fixture; scoped receipts never grant production authority. See `docs/ci-framework.md` and `docs/audits/cif/baseline.md`.

The local PR B candidate adds explicit native-only dispatch through `dry-run-manual.yml` and isolated non-main Stable/Nightly Formal calls. All use the reviewed exact CIF candidate and full matrix, bind caller purpose in the plan, and cannot satisfy the full CIF gate or production release admission. Never renew historical approvals to make a test green. Ordinary Stable/Nightly dry-run invokes the shared `scripts/ci/release_dryrun.py` plan check inside the read-only resolve job, before dedup and native workers. Its `drf-release-plan-v1` artifact is a configuration plan only, never a build or release receipt. Ordinary CD dry-run and draft still own credential-bearing production configuration; do not pass these secrets to DRF. The shared read-only `release-execution.yml` entry must succeed before ordinary source preparation: validate exact same-run selectors before downloads and recompute the complete plan for dry-run; draft accepts no dry-run planning evidence and retains existing main/preflight/release gates.

Ordinary CD dry-run completion is recorded only after the existing full package qualification using `scripts/ci/release_completion.py`. Its metadata receipt binds the exact same-run plan, package and manifest digests to the qualification inventory; no producer-attempt attestation, cross-run reuse, or production eligibility is granted. Only verified same-repository draft stack tip plans may run non-main CIF native fixtures; native entry independently checks the chain and exact merge checkout.

CIF selects exactly one validation mode per plan: NORMAL (L0–L2), FULL (L3), or NONE for a verified draft stack ancestor. FULL contains baseline checks in the same DAG, not a second normal CI run. The stack tip must run full cumulative validation; deferred parents emit no PASS gate receipt. The separate Actions-write stack control may cancel only exact active ancestor PR CI runs after live ancestry and tip validation; never cancel release workflows or change protected rules. Ordinary CIF runs (PR, main push, scheduled, and manual reviewed-source) use one concurrency group per head repository and branch, independent of SHA or validation mode. New runs cancel superseded running/pending runs. Carry unfinished FULL obligations through cancellation, failure, timeout and queue replacement; union outstanding NORMAL change paths. Unknown or missing prior plan/gate metadata forces FULL. Clear debt only after an exact successful branch-local gate; reject stale heads and superseded run numbers. Do not manually rerun a superseded run; GitHub may cancel the latest run before the stale-run check can reject it. Preserve separate exact-upstream compatibility and router serialization. Do not treat a tip pass as independent qualification of each parent.

The optional `bfp-linux-pilot.yml` manual CI-only trial compares fresh versus paired dependency images using two independent Linux variant builds on one hosted runner. Share only the pinned local install image; never share variant workspaces, native artifacts, mutable vcpkg state or production credentials. Keep all 15 normal targets and their gates unchanged. Trial evidence cannot authorize a release, build skip or cross-run reuse. Require both real package reports and compare hosted cost/elapsed-time results before rollout (#289). The read-only `bfp-linux-compare.yml` verifies successful exact pilot attempts and reconstructs both reports before comparing exact source, target, runner label and reviewed recipe. Rolling runner/tool/base-image changes and missing optional host observations are diagnostic differences, not approval conditions. Do not maintain extra toolchain or installed-package fingerprints; keep upstream reviewed pins, source identity, same-job image identity and package checks. Report inclusive build duration and job occupancy separately (not actual billed minutes). One pair cannot authorize rollout, cross-run reuse or build skipping.

BFP PR A adds CI-only portable Cargo crate archives, vcpkg ABI archives, official checksum-verified compressed Flutter SDK archives and Android Gradle download caches (NDK unpacked cache disabled after incomplete hosted restores; verify real clang/clang++ before vcpkg), scoped by compatible host/target architecture and reviewed recipe or existing lock/manifest inputs; no extra toolchain version registry. Native tools validate dependencies. Never cache unpacked/patched SDKs, Gradle user home or client outputs. `CIF_BFP_CACHE=off` rolls back optional caches and paired scheduling. `CIF_BFP_DESKTOP_PAIR=on` is an opt-in same-runner Windows/macOS trial; each planned variant independently verifies source, resets mutable SDK/dependency workspace, compiles and uploads its own report. Keep all 15 FULL targets, independent variant qualification, signing and production isolated. Linux paired pilot may share third-party vcpkg archives with matching manifests, not mutable trees. Keep Android ABI workers separate. See `docs/ci-framework.md`; hosted acceptance and cold/warm performance evidence remain required before default pairing or CD rollout.

BRF is a trusted default-branch read-only observer. The obsolete CD/DRF recovery modules, retry-outcome correlation and job replay tests are removed. Worker labels are mapped by the independent worker_labels.py module for audit/timing. Historical diagnostic records may describe retired recovery behavior. Fresh release dispatch remains the responsibility of the bounded Stable/Nightly routers. An explicit DRF failure requires a new complete dispatch. See docs/artifact-cleanup.md.

### Intel CI follow-up for #314

The main CIF 52011068221 failed on its first attempt. Its Intel Standard job timed out after Flutter startup output. The exact wait is unknown. The user-authorized experiment sequence tied to that run is stopped at 0/9. Do not substitute a PR run or a later attempt for that baseline.

PR #391 isolates the Intel CI timeout change from Nightly patch data. Both Intel jobs succeeded in CIF 52049486809. The ARM64 SOS job was cancelled for lack of hosted capacity and the overall gate failed. Check the latest run and exact head before reporting status. For the proposed Intel path, startup, Pub resolution and the macOS build have separate limits of 180, 900 and 4500 seconds. Keep the original Stable, Nightly and ARM64 paths. Recheck the recipe digest after integration before starting any newly authorized trial.

## 3. Repository map: where to look first

| Path | What it owns | Start here when... |
| --- | --- | --- |
| `.github/workflows/` | Workflow triggers, inputs, permissions, job graph, conditions, artifact handoff | CI/CD routing or a skipped/failed job is in question |
| `.github/actions/` | Reusable action implementation | A workflow delegates behavior to a local action |
| `patchsets/vN/common/` | Customizations shared by Standard and SOS | Shared UI/default/server behavior changes |
| `patchsets/vN/sos/` | SOS-only customizations | SOS-specific behavior changes |
| `patchsets/vN/patchset.json` | Patchset baseline, hashes, variant mapping, validation record | Patch selection or patch integrity changes |
| `scripts/upstream/` | Upstream/patchset policy and selection | Version boundary or patchset identity changes |
| `scripts/source/` | Fetch, prepare, patch, and verify clean upstream source | Prepared source, submodules, or patch application fails |
| `scripts/build/` | Platform build entrypoints and build configuration | Toolchain invocation or build flags change |
| `scripts/platform/` | Adapter checks, target execution, packaging and artifact validation | Platform matrix/build adapter/package behavior changes |
| `scripts/release/` | Channel identity, naming, preflight, aggregation, qualification and publication | CI qualification or Stable release behavior changes |
| `scripts/signing/` | Android signing identity/configuration and signing workflow helpers | Android signing policy or certificate validation changes |
| `tools/android-signing-bridge/` | Java bridge for hardware-backed Android signing; includes mock and production interfaces/tests | PKCS#11, PIN handling, ECDSA encoding or signing flow changes |
| `scripts/validation/` | Repository, compatibility, change-classification and native configuration contracts | Architecture policy or change classification changes |
| `metadata/platform/matrix.json` | Canonical enabled/required/support-status target matrix | Whether a target participates in a build |
| `metadata/platform/adapter-profiles.json` | Approved signatures for official upstream platform build definitions | An upstream build interface/profile changes |
| `metadata/build/adapter-profiles.json` | Reviewed build adapter profiles and critical input fingerprints | Toolchain/build configuration drift is detected |
| `metadata/release/identity.json` | Legacy numeric revision consumed by the legacy production adapter; distinct from patch-scoped Stable channel revisions | Legacy adapter identity changes |
| `metadata/release/patch-revision-record.json` | Historical immutable Stable revision record and compatibility evidence; current custom tag revision comes from reviewed Patchset content metadata | Patch revision compatibility changes |
| `metadata/signing/android-standard.json` | Android Standard package and signing identity evidence | Package/certificate/legacy-identity claims change |
| `metadata/baselines/` | Known build/source/UI baselines used by checks | A regression baseline changes |
| `requirements.txt` | Python tooling dependencies | Python dependency/import failures occur |
| `docs/README.md` | Documentation index | You need the detailed explanation of a subsystem |

The tree may evolve. Check whether a path exists at the target revision before relying on it. Do not resurrect removed files or old workflow names just because an older document mentions them.

## 4. Source-to-artifact data flow

The intended conceptual pipeline is:

```text
Official rustdesk/rustdesk
  │ resolve ref/tag and lock exact 40-character commit SHA
  ▼
Upstream compatibility and reviewed build-interface checks
  │ select exact Patch Profile or compatibility-test-only latest fallback
  ▼
Clean prepared source + recursive submodules + verified patch hashes
  │ prepare Standard and SOS in separate source trees
  ▼
Platform matrix + reviewed adapter profile
  │ build target-specific artifacts
  ▼
Package / ABI / checksum / build-info / configuration / provenance checks
  ▼
Aggregate required target set + CI qualification record
  │
  ├── optional, separately authorized Android production signing
  ▼
Stable dry-run / draft / explicitly authorized publication
```

Each stage has its own inputs, outputs, and gates. Do not skip stages by hand-editing a manifest or reusing an artifact from a different build batch.

### Source preparation invariants

The core source preparation lives under `scripts/source/`:
1. Fetch the official upstream repository at the requested ref.
2. Resolve the actual commit SHA and compare it to `UPSTREAM_EXPECTED_SHA` when supplied.
3. Check out the exact SHA detached from a moving branch/tag.
4. Initialize recursive submodules and verify their checked-out commits match the parent repository's gitlinks.
5. Require a clean source tree.
6. Select and verify the expected patchset; apply patches to the intended upstream tree.
7. Generate source identity/provenance from actual inputs.

Important: `scripts/source/prepare.sh` requires an **empty destination directory** and deliberately refuses to reset/delete files already there. Never “fix” this safety behavior by adding a destructive clean/reset. Never claim the source SHA from a tag name alone.

### Provenance identity

A build/qualification must preserve the association among:
- custom repository commit SHA;
- official upstream repository, ref/version, and resolved SHA;
- patchset ID and common/SOS patch hashes;
- Standard/SOS variant;
- target platform and architecture;
- reviewed build profile/toolchain inputs;
- build run identity;
- artifact checksums, build-info, and validation reports.

A filename, release label, branch name, or manually edited JSON field is not sufficient evidence of artifact identity.

## 5. Platform support: how to interpret it correctly

The exact `3ccb4c4b5b5a8422276dd5f6f211b42e05ec9534` native interfaces are
reviewed in `docs/audits/nightly-interfaces-3ccb4c4b/review.json`. Linux and
Wayland render only the reviewed `inputs.upload-artifact` expression as literal
`false`, preserving the upstream x86_64 CI test branch without upstream uploads.
Android runs the reviewed JNI validation step before dependencies when present;
older approved recipes keep their original behavior. Mac ARM64 additionally
requires its exact source-workflow hash and recipe policy. Run
`scripts.platform.platform_adapter_contract` with the affected platform contracts.
This static approval does not prove native compilation, signing or runtime.

`metadata/platform/matrix.json` is the authority for enabled targets, required targets, support status, runner, and experimental eligibility. `metadata/platform/adapter-profiles.json` and `metadata/build/adapter-profiles.json` hold separate reviewed build-interface/profile data; they are not interchangeable with the target matrix.

The exact Nightly source `95cca3f661f635b3cc85c04935fe8d96d8f432ef` has a static native-interface review in `docs/audits/nightly-interfaces-43062159481/review.json`. Its native jobs/toolchains match the prior reviewed source; macOS ARM64 also binds the new full workflow hash in its independent policy. This does not grant candidate v3 Stable eligibility or claim native build/runtime validation.

The README currently summarizes these intended platform/variant families:
- Windows x86_64: Standard and SOS;
- Windows ARM64: Standard and SOS as experimental Tag/Nightly targets; builds and release assets are enabled, runtime qualification is pending;
- Linux x86_64 and ARM64: Standard and SOS;
- macOS x86_64 and ARM64: Standard and SOS;
- Android ARM64, ARMv7, and x86_64: Standard;
- Web is blocked by the reviewed upstream build definition; iOS is not a normal supported release target unless the live matrix says otherwise.

Always confirm these summaries against the current matrix before changing support claims or workflow behavior.

Support status meanings:
- `SUPPORTED`: meets the repository's configured build/validation requirements for that target; does **not** imply runtime UI, real remote-session, upgrade, or production-signing validation.
- `EXPERIMENTAL`: only eligible through the explicit experimental path; never silently promote it to a required Stable target.
- `PLANNED`: not enabled for normal builds.
- `BLOCKED`, `UNSUPPORTED`, or `DISABLED`: do not treat as a normal available target.

Do not set `enabled: true`, `required: true`, or `support_status: SUPPORTED` by itself to make a platform “supported.” The adapter/profile must match the reviewed official upstream build interface, required validation must pass, and the evidence scope must be accurately recorded. Do not copy historical run IDs or PASS labels forward as if they validate a new source SHA.

Keep these evidence levels separate:
1. configured in metadata;
2. selected by the target planner;
3. successfully built in a specific run;
4. artifact validated for package/architecture/checksum/provenance;
5. UI/runtime or real remote-session tested;
6. production-signed with the intended identity;
7. published and, where relevant, installed/upgraded on a real device.

Only state the level that evidence supports. The current patchset records say runtime UI validation was skipped by the user and real remote sessions were not tested; do not turn build evidence into runtime claims.

## 6. Workflow map and channel boundaries

Workflow names and interfaces are live contracts. Read the YAML and the scripts it calls before changing an input, dispatching a workflow, or explaining a failure.

- `.github/workflows/ci.yml`: classifies changes. Documentation-only changes take a lightweight path; functional or ambiguous changes take the full source/compatibility/qualification path. Its current `workflow_dispatch` inputs include `upstream_ref`, `force_rebuild`, and internal `automation_source`.
- `.github/workflows/compat-check.yml`: reusable compatibility/contracts path for explicit upstream identity and channel.
- `.github/workflows/prepare-source.yml`: prepares the locked patched source artifact for downstream builds.
- `.github/workflows/build.yml` and `.github/workflows/build-platform.yml`: build orchestration and target-level platform execution.
- `.github/workflows/build-stable-windows.yml`, `build-stable-platforms.yml`, and `build-stable-android.yml`: Stable target-build entry points.
- `.github/workflows/publish-stable.yml`: manual main-only promotion of a verified Stable or explicitly pinned Nightly Draft and post-publication native proof verification; never rebuild, sign, upload or enable settings.
- `.github/workflows/tag.yml`: Stable resolve/preflight/build/aggregate/qualification and private Draft creation. Only `dry-run` and `draft` are supported; legacy `release` admission is rejected. Default is `dry-run`.
- Nightly was explicitly restored and then requested to match Tag signing/Draft behavior by the user on 2026-10-25. `nightly.yml` reuses the Tag build cores; protected-main `draft` mode uses the same direct Environment-bound YubiKey signer and creates a validated prerelease Draft. `dry-run` stays build-only. The build workflow cannot publish. The separate owner-only publisher verifies GitHub native Release attestations. `nightly_contract.py` enforces these boundaries.
- `.github/workflows/upstream-main-compatibility.yml` owns the shared upstream scheduler and read-only change history. Scheduled Nightly Draft routing runs only at 06:00 UTC (14:00 Asia/Shanghai); Stable retains the hourly :41 and 07:17/19:17 UTC polls. Manual both/nightly/stable/history routing remains available, and existing deduplication and bounded retry policy still apply. Keep signing on the protected downstream jobs. Stable automatic admission accepts verified full-matrix same-upstream-SHA compatibility evidence from Stable dry-run, Nightly dry-run or Nightly Draft (verified attempt-bound attested manifest); trusted full-matrix manual/formal DRF remains supported; producer custom SHA, patchset hashes and recipe digests are recorded and checked within that historical run, not compared to the new Draft. Non-main proof producers still require trusted Git provenance. Missing proof triggers an unsigned exact-tag test; the legacy exact-revision Nightly compatibility job remains a fallback only. A protected-main manual Draft with blank proof runs admission only, resolves the exact official tag, finds verified compatibility evidence and automatically dispatches a second Tag run with the frozen selector; no extra dry-run, signing, publication or build occurs in the admission-only run. Missing evidence fails closed; scheduled routing owns probes. Admission-only runs do not count towards build retry history and cannot authorize publication. The canonical selector is `proof`; immutable historical `nightly_proof` fields are read-only compatibility aliases. Draft dispatch freezes the verified proof selector, then builds anew with current main and its own Source Lock, patch integrity, qualification and signing gates. Never reuse historical package bytes. Only a verified first-attempt Source resolver failure before lock creation with all downstream jobs skipped is excluded from Stable build retry history. Public publication stays manual.
- Nightly resolves the official default branch HEAD, pins its full SHA and deduplicates by build identity. Never wait for an upstream workflow or a reviewed recipe fingerprint on this path. Historical run IDs are dry-run only.
- Keep Stable and Formal policy separate. Verify actual tools, patches, same-run provenance, package integrity and signing identity before refreshing a private Nightly Draft. Never publish Nightly from build automation.
- `build-reliability.yml` observes completed same-repository CI and protected-main Tag/Nightly/manual DRF from trusted main code. It records per-job scheduling, capacity, failure category and first failed step for 30 days. It is strictly read-only (contents/actions/checks read), has no job replay endpoint, historical package prerequisite or recovery switch. Stable/Nightly routers alone own bounded full new Run dispatch; explicit DRF requires manual fresh dispatch. In-job dependency download retries remain bounded and are not historical build reuse. No raw logs are persisted.
- `scripts/validation/summary.py` owns presentation-only Markdown cards, escaping, folded evidence and idempotent sections; `summary_dashboard.py` reads same-run API/Artifacts without executing downloaded content. Compatibility cards must not promote absent/probe-only evidence to full build PASS. `build_reliability_contract` isolates mock scenarios from the real Summary and emits only actual unittest counts. CI completion has a separate read-only dashboard job using the same diagnostic code. Existing gates, JSON, signing sparse checkout and authorization remain authoritative. See `docs/actions-summary.md`; run `summary_contract` alongside all existing domain contracts.
- Android platform jobs run `scripts/platform/android_sdk.py` after prepared-source/profile verification and Flutter setup, before Rust/vcpkg/native compilation. SDK platform requirements combine the app/Flutter compile SDK and reviewed desktop_drop API 33, with up to three installs and 10/20-second backoff plus jar/metadata verification. Failure remains fatal. Diagnostic artifact names include run attempt to avoid partial-rerun collisions.
- `.github/workflows/upstream-main-compatibility.yml`: periodic compatibility signal for the official upstream default branch; it does not build or publish Nightly artifacts.
- `.github/workflows/android-yubikey-signing-test.yml`: manually and explicitly authorized signing smoke test; it is not a Stable release and must not publish one.
- `.github/actions/android-yubikey-sign/`: local reusable signing action implementation.

Never assume a file exists because an old guide mentions it. Nightly is owned by its explicit workflow and contracts; do not restore legacy release behavior. In particular, `.github/workflows/upstream-event-router.yml` is not a current router.

### Channel rules

- Nightly and Stable share exact reviewed build/platform interface policies, including architecture-specific recipe gates. Stable may reuse a matching approved interface; Nightly success or a merged report never grants Stable source/Profile/revision, artifact, signing or publication eligibility. Keep the historical 1.5.1 → v2 revision 8 mapping archived and forbidden for new builds; candidate/fallback Profiles cannot enter Stable or Nightly build/release.

- **CI qualification** is tied to the exact custom commit and upstream identity used by the qualification run.
- Stable manual and automatic dispatch compute identity in `scripts/release/stable_lock.py` without an external identity input. The router recovers identities from run lock artifacts for deduplication and retry limits; unknown active batches block duplicates and missing completed locks require manual review. Tag preflight, aggregation and release gates require the same digest-verified lock artifact, run/source identity and frozen signing selection. No force-rebuild/overwrite option is restored.
- Nightly manual and automatic entrypoints both select the latest successful official run at resolve time; no public run-ID/SHA inputs or wait-for-today behavior remain. Downstream builds use that resolved SHA.
- Stable Draft creation explicitly creates an immutable `v{version}-custom.v{patchset}.{revision}` Git ref at the validated custom-repository build commit after asset gates pass. `scripts/release/stable_tag.py` accepts an existing tag only if it resolves to that exact commit, including annotated tags; it never moves/deletes refs or publishes Drafts. After a successful creation it tolerates only temporarily absent readbacks with five GET probes (1/2/4/8-second backoff); every visible ref must still resolve to the exact commit, and exhausted reads or other API errors fail closed. Both Stable Draft writers explicitly PATCH the canonical `tag_name` and `target_commitish` and fail if GitHub's Release API does not confirm a private Draft with that tag. GitHub may retain an `untagged-*` Draft page URL independently of `tag_name` and the real Git ref; never publish a Draft solely to change its URL. Run `stable_tag_contract`, `channel_contract` and `qualification_contract` when changing this path.
- **Stable** resolves an official Stable version/ref and exact SHA, selects the patchset by version, and uses Coordinator Lite to deduplicate Draft/Release attempts on upstream SHA plus a SHA-256 of Common/SOS patch content. `dry-run` is excluded from Lite historical accounting and incoming suppression, and Stable dry-run always passes the validated locked source into the build regardless of existing Draft/Release records. Wayland/signing/release mode are not Lite dedup inputs. The custom repository SHA remains provenance metadata. Existing downstream signing/provenance/asset integrity gates are independent of Lite dedup. A complete matching revision skips the build; an existing Draft is published only after rechecking identity, completion, exact inventory, uploaded state, sizes, and GitHub SHA-256 digests. Legacy complete releases are reusable only after their recorded v3 identity and current selected patch content are verified.
- Windows ARM64 is opt-in by canonical matrix metadata as an experimental `default_build`: Tag and Nightly run it by default and include successful ARM64 EXE/MSI assets, while CI's normal target plan remains x86_64-only. Do not call it fully supported until exact-run package and runtime evidence justify promotion.
- **Nightly** follows completed official Nightly runs, prepares independent Standard/SOS sources, builds the supported Tag matrix, and aggregates exact-run artifact evidence. Use exactly one moving Git tag `nightly` (create it explicitly for the first Draft and update it in place for later builds), not daily immutable tags; refresh only the latest workflow-owned private Nightly Draft; never clean up published records. Never delete and recreate the moving tag when an update suffices. Do not publish a Draft to work around GitHub's `untagged-*` URL; unsuccessful gates must not begin tag/release mutation. Nightly `dry-run` is excluded from Lite historical accounting and incoming suppression on both main and development, without suppressing later production Drafts. It is not Stable qualification. Protected-main draft mode requires production-signed Android artifacts (both v2 and v3); the write-permission job revalidates the complete package set. Draft mode creates a prerelease Draft. Public prerelease mode is disabled, including direct script calls. Generic `channel.py resolve` remains CI/Stable-only; use `nightly.py` for verified-run resolution.
- **Upstream default-branch compatibility** is a compatibility signal only. It does not automatically mean Stable publication.
- Nightly Router must use the canonical `compatibility_test_only` Patch Profile decision before deduplicating or dispatching Draft builds. An unknown-version fallback or an exact non-Stable candidate is routed only to same-run, exact-SHA, read-only `compat-check.yml` (`channel: ci`); archived versions skip entirely. Direct Nightly resolve/dedup/aggregate must independently reject test-only Profiles, even for dry-run. A passing compatibility check does not promote Profile eligibility. The router records `COMPATIBILITY_TEST_ONLY` without consuming the Nightly build retry budget.
- A router-triggered Nightly batch is not authorization for public publication. Only the owner can explicitly select a signed Nightly Draft for prerelease publication. A successful build or qualification by itself is not publication authorization.
- Preserve duplicate suppression and safe retry behavior. Do not weaken freshness checks, SHA revalidation, run matching, or downstream provenance checks just because the upstream router already performed validation.

`force_rebuild` is a current input of `ci.yml`; do not assume it exists in `tag.yml`. `promote_stable` is not a current workflow interface. Never document or add an input based on memory rather than the live YAML.

### macOS ARM64 Flutter recipe migration

`scripts/build/macos_arm64.py` and `metadata/build/macos-arm64-policy.json` bind the reviewed newer official Mac ARM Flutter 3.44 recipe to its separate same-run bridge, exact source/helper and worker/package transformation receipts. Older sources and macOS x86_64 retain their existing recipe. Never register a newer Mac signature without its bridge/SDK/source receipt gates, reuse the normal 3.24 bridge on a 3.44 SDK, or claim static policy review is native/runtime validation. Read `docs/macos-arm64-flutter344.md`; run `python3 -m scripts.build.macos_arm64_contract` and affected platform/release contracts.

### Stable and Nightly production routing (Coordinator Lite)

Production uses the independent upstream Stable/Nightly routers and the Tag/Nightly workflows described in this document. The former unified Coordinator, its Git-ref reservation/worker guards, Content Identity v2 admission and cutover workflows are retired and must not be re-enabled through runtime imports, new workflow triggers or elevated permissions.

The shared Linux/macOS/Android and Wayland build-target jobs perform a **stateless trusted-caller check** via `scripts.release.coordinator_lite verify-worker` on protected-main Stable/Nightly manual dispatches. It checks the calling workflow's repository/ref/event/channel and commit shape, without requesting an Actions token or reading/writing the retired Coordinator journal, run index or reservation receipt. New release and explicit DRF workers require attempt 1; old Attempts are diagnostic history only. This is not a second build identity: Lite duplicate suppression remains upstream SHA + Common/SOS patch content SHA-256 only. Exact prepared-source, package/provenance, Android signing and release gates are still independent and mandatory.

Stable source locks, reviewed Patchset content revisions (`patchsets/vN/patchset.json.revision`), and Nightly's exact successful official-run discovery and conservative active/unknown/failed-run deduplication remain authoritative. Keep both Standard/SOS patch hashes, Wayland policy selection, Android signing toggle, exact prepared-source validation and immutable build/release provenance. Ordinary routing requires no Coordinator journal write; GitHub Actions dispatch and release-draft reads use only their necessary permissions.

Production YubiKey PIV signing remains gated by protected-main context, dedicated self-hosted runner, Environment and v2/v3 APK checks. Only the manually dispatched `publish-stable.yml` workflow may publish Stable or a pinned Nightly prerelease; build automation creates drafts. Preserve no-overwrite, exact SHA256SUMS/asset digest checks and release App isolation. The retired Coordinator Git-ref namespaces are not production admission sources; their administrative retirement is independent of the signed Release and Tag lifecycle. Never change historical signed releases, tags, signing evidence or verified Patchset revision histories as part of coordinator cleanup. Use validated Patchset content revision for new `vX.Y.Z-custom.vP.R` tags; do not re-enable historical Content Identity v2 admission or cutover guards.

## 7. CI classification and contracts

Action runtime maintenance: current JavaScript Actions use Node.js 24. The local LLVM installer preserves upstream v2.0.9 code with a runtime-only metadata change and hash/Apache-license provenance; read `.github/actions/install-llvm/README.md`. Run `scripts.validation.action_runtime_contract` and the credential-free `action-runtime.yml` Windows smoke workflow when changing these dependencies. Preserve source toolchain versions and signing isolation. Windows ARM64 SDK preparation uses the shared `prepare_windows_arm64_flutter.ps1` and `FLUTTER_ROOT`, never a cache-container output; the Action runtime workflow exercises it on a native ARM64 runner.

`scripts/validation/change_classification.py` classifies a change as:
- `DOCS_ONLY` only when every changed path is recognized as documentation/non-functional;
- `FUNCTIONAL` for functional or ambiguous changes, manual CI dispatch, or a push without a usable previous revision.

The current classifier recognizes Markdown files and the configured documentation/non-functional paths. Changes to scripts, workflows, actions, metadata, patchsets, dependencies, build logic, release logic, or signing logic are functional. A mixed docs + code change is functional. Do not manipulate path names or add broad ignore rules to evade functional CI.

Repository architecture contract:
```bash
python3 scripts/validation/repository_contract.py
```

Relevant domain contracts include (confirm each path exists and inspect its CLI before use):
```text
scripts/release/channel_contract.py
scripts/release/qualification_contract.py
scripts/release/production_contract.py
scripts/build/config_mir_contract.py
scripts/validation/native_config_contract.py
scripts/signing/android_signing_contract.py
```

Run the repository contract and the tests/contracts for every affected domain. Workflow YAML parsing alone does not validate permissions, expression semantics, job dependencies, provenance, release gating, or hardware isolation. A skipped job is not a passed job; determine whether the skip is expected from the workflow conditions.

Use dependencies declared in `requirements.txt`. Do not introduce duplicate dependency files or “fix” missing imports by guessing a package name without checking the declared dependency and module path.

## 8. Android Standard production signing — critical security boundary

Android Standard package identity currently recorded in `metadata/signing/android-standard.json` is `com.carriez.flutter_hbb`. The signing path uses a hardware-backed YubiKey PIV identity and a dedicated bridge. Treat all signing inputs and the identity metadata as security-sensitive.

Current intended configuration, which must be rechecked against live workflow and metadata before any change:
- GitHub Environment: `android-production-signing`;
- Environment Secret: `YUBIKEY_PIV_PIN`;
- dedicated runner labels: `self-hosted`, `linux`, `arm64`, `rustdesk-signing`, `android-signing`, `yubikey`;
- PIV slot: `9C`;
- PKCS#11 object ID: `02`;
- required Android APK signature schemes: v2 **and** v3, each independently verified.

### Non-negotiable isolation

- Ordinary CI, compatibility checks, and ordinary build jobs must not access the production signing Environment, production PIN, YubiKey, PKCS#11 device, or production signing step.
- Production signing must remain behind the intended Tag or protected-main Nightly draft workflow's explicit authorization, branch/event/qualification conditions, dedicated runner and Environment protections.
- The manual signing smoke test is separately gated and must never publish/promote a release.
- Never commit a keystore, private key, PIN, password, token, PKCS#11 credential, or sensitive signing output.
- Never pass the PIN in command-line arguments, echo it, print it in logs, put it in PR comments, or upload it as an artifact. Remove it from the signing script environment before child tools start, pass it to the signer only through standard input, and clear mutable buffers after use. Scope the secret to the minimum step and use the approved Environment secret; do not add a fallback to ordinary repository secrets.
- Do not replace hardware signing with an undisclosed software key or weaken gates to make a run pass.
- A failed PIN preflight, missing device, unavailable key, unexpected certificate, or invalid APK is a stop condition. Do not retry by weakening checks.

### Legacy identity status is not the same as current signing success

The current `metadata/signing/android-standard.json` records:
- legacy APK certificate SHA-256: `a53de75c536ba1431f5e1c0ecaee120a63b5107b563fcdd311efd38297be103c`;
- current production YubiKey certificate SHA-256: `559c1ede0fbe3a01f29bcac9d0b34bd9691df3562c83e3019a930506fbc7b6f5`;
- `legacy_android_signing_identity`: `NOT RECOVERED / NOT VALIDATED`;
- legacy APK runtime upgrade: `NOT TESTED`.

The recorded legacy and current production certificate fingerprints differ. Do **not** claim that the new signing identity preserves the legacy identity or that an in-place upgrade is compatible. A successful hardware-signing operation proves only that the operation succeeded for that input; it does not prove legacy certificate continuity, v3 proof-of-rotation, Play/update compatibility, or successful device upgrade. Those claims require the relevant certificate-chain/signing-lineage and device-level evidence.

For each signed APK, validate package name, certificate fingerprint, version/version code, ABI, hash, signature schemes, and source/artifact provenance. Never weaken the requirement from “v2 and v3” to “either v2 or v3”.

Release asset normalization must be idempotent. Aggregate staging reserves all public names before copying and rejects collisions rather than overwriting. Historical diagnostic readers retain attempt-aware lookup for existing reports and ordinary CIF; new release/explicit DRF workers require attempt 1. Build/signing payload names remain immutable. See `docs/workflows-and-release.md` and run `scripts.release.artifacts_contract` plus affected release/summary contracts.

## 9. Release qualification and publication safety

New Release inventories upload only `update-manifest.json` and installers, without
custom `release-attestation.json` or public SHA256SUMS fallback. Main dispatch
aggregate jobs retain internal SLSA build proofs and registry evidence for Draft
qualification/reuse; writer jobs verify same-run evidence without uploading it.
Current v3.4 clients require immutable published Stable and verify GitHub native
Release v0.2 using the service CA/TSA, exact numeric Release/repository/owner identity,
tag object/commit, manifest digest and complete installer subject inventory.
No build-proof/body/schema-v1 fallback is permitted. Nightly remains Draft-only;
it never enters native publication. Historical v1/v2 and v3.1-v3.3 remain unchanged.
Fresh immutable publication, full native builds and device upgrades require evidence.
Read `docs/release-attestation.md` and run `scripts.release.attestation_contract`
plus affected release contracts.


The separate publisher uses a repository-scoped App token with Contents write and Actions/Attestations/Administration read; Administration read checks the existing immutability policy and never enables it. It has no hardware signing, compiler or asset upload. Only its manual protected-main workflow can publish. Its publication receipt must distinguish published, verified, failed-after-publication and unknown outcomes.

Release writers use `.github/actions/release-app-token` with repository Variable `RELEASE_APP_CLIENT_ID` and Secret `RELEASE_APP_PRIVATE_KEY`; see `docs/release-app.md`. Mint only inside the existing gated main-branch Stable/Nightly write jobs, restrict to this repository with Contents/Workflows write and Actions read, revoke after the job, and expose the token only to the final release step. Never pass the App key/token to CI, compilers or Android signing. Dry-run does not require it. Keep build commit provenance and all publication gates unchanged.

A valid qualification must match the exact:
- custom repository commit;
- upstream version/ref and resolved SHA;
- selected patchset and patch hashes;
- channel and revision;
- required target/variant set;
- build identity and artifact evidence.

Never reuse a qualification record for a different commit, upstream SHA, patchset, revision, target set, or build configuration. Do not manually edit qualification evidence to force a match.

Stable mode semantics:
- `dry-run`: exercise resolution/preflight/build/validation without claiming publication;
- `draft`: create/update only according to the workflow's explicit existing-draft/preflight rules;
- Public publication is absent from the build pipeline. `publish-stable.yml` accepts either all three exact identity inputs or all blank to discover the unique private Stable Draft bound to the latest successful main Tag dispatch. Partial inputs, missing/ambiguous evidence and an unmatched latest run stop; never fall back to older builds. Resolve once, record and lock the Release ID/tag/manifest digest, reverify before publishing once, then verify the native proof. Read `docs/manual-stable-publication.md`.

Before any release action, inspect the live `tag.yml` inputs, conditions, existing draft/release state, and qualification record. Never silently delete/overwrite an existing release, fabricate a revision, bypass preflight, or infer permission to publish from a scheduled router run.

Report separately whether a source revision was prepared, an artifact built, artifact validation passed, qualification passed, signing passed, a draft exists, a release was published, and runtime/device testing occurred.

## 10. Branch, PR, and history rules

The intended long-lived branches are only:
- `main`: protected stable integration/release baseline;
- `development`: shared development/integration branch.

Normal work is done directly on `development`, validated, and proposed to `main` through a PR. Do not create `feature/*`, `fix/*`, `docs/*`, or other temporary branches unless the user explicitly asks or a platform constraint makes one necessary. Do not commit directly to protected `main`.

Before branch-sensitive operations, inspect both branch heads, merge base, ahead/behind counts, unique commits, and changed files. Tree equality does not prove ancestry. Git history is audit evidence: do not routinely squash/rebase away the shared development history.

Never reset, force-push, rebase, replace a ref, delete a shared branch, or rewrite history without explicit authorization. For any authorized destructive operation, inspect the exact expected target SHA and use an expected-old-SHA guard where available.

Creating a PR does not merge it. A green PR check does not merge it. A merged PR does not prove every desired workflow ran. Verify the actual merge state, resulting commit, CI run, and branch comparison. Do not merge a PR unless the user explicitly authorizes merging.

### Codex review for follow-up PR commits

Codex does not necessarily review each new commit pushed to an already-open PR automatically. After pushing a change to an existing PR, request one Code Review for the new PR head by posting the exact comment `@codex review`.

Before posting, read the PR's current head SHA and the latest Codex review summary:
- If a review is already running for that exact head SHA, wait for it; do not post a duplicate request.
- If a review completed for that exact head SHA, do not repeat it unless the user explicitly requests another review.
- If there is no review for the current head, or the latest review targets an older SHA, post `@codex review` once.
- When several commits are pushed together, review the resulting head once. Do not request reviews for intermediate local commits that were never pushed.

Treat a review as current only when its recorded commit SHA matches the PR head. After addressing findings and pushing a follow-up commit, repeat this check for the new head. Report if Codex review cannot be triggered or remains pending; do not infer that an older review covers new commits. Use `@codex security review` only when a security review is specifically needed.

## 11. Documentation rules and project terminology

- `README.md` and `README.zh-CN.md` are separate English/Chinese landing pages with working language links. Do not merge them into one page or move them into `docs/`.
- `docs/README.md` is the documentation index. Update the relevant guide when implementation behavior changes.
- Documentation-only changes should not alter runtime or workflow behavior.
- Describe current behavior from live source. Remove stale paths, inputs, and assumptions rather than preserving obsolete workflow names.
- Distinguish configured support, CI-tested behavior, a real successful run, validated artifacts, production signing, publication, and device/runtime validation.
- Do not make README tables, old phase summaries, old run IDs, or conversation notes a second source of truth for mutable support/configuration data.

## 12. Debugging workflow failures: minimum evidence to collect

When investigating a failed Actions run:
1. Capture the run URL/ID, workflow name, event, branch, head SHA, and status.
2. Identify the first failing job/step, not just the final summary line.
3. Record the exact custom SHA, upstream SHA/version, patchset, target/variant, and artifact/build identity relevant to the failure.
4. Read the workflow conditions and the called script/action before deciding why a job was skipped or failed.
5. Check whether the failure is an infrastructure/transient error or a reproducible project error; rerun only when appropriate.
6. Fix the underlying contract or implementation. Do not hide failures with `continue-on-error`, broad condition changes, skipped required jobs, relaxed assertions, fake manifests, or stale artifact reuse.
7. Re-run the narrow relevant contract first, then the affected workflow/qualification path.
8. Report evidence and remaining uncertainty. Do not claim a fix until a run on the intended commit verifies it.

Useful first checks:
- Repository structure/policy: `python3 scripts/validation/repository_contract.py`
- Change-classification behavior: `scripts/validation/change_classification.py`
- Patch generation/selection/integrity: `scripts/upstream/patchsets.py`
- Source preparation/submodule/patch application: `scripts/source/`
- Target planning/aggregation: `scripts/release/qualification.py`
- Android identity and signing contract: `scripts/signing/`, `tools/android-signing-bridge/`, `metadata/signing/android-standard.json`

Inspect each script's CLI and required environment before running it. Never invoke a release/publish/signing path casually just because it can be run manually.

## 13. Required agent procedure

Before changing anything:
1. Read this guide and inspect the current repository state and target branch.
2. Trace the requested behavior from workflow → script/action → metadata/contract → documentation as applicable.
3. Confirm the actual implementation and affected interfaces; do not guess from filenames.
4. Classify the change as documentation-only or functional.
5. Identify impact on upstream identity, patchset selection, target matrix, qualification, artifact provenance, signing isolation, and release behavior.
6. Make the smallest coherent change directly on `development` unless explicitly instructed otherwise.
7. Run relevant local contracts/tests and inspect exit codes.
8. Review the full diff for unrelated changes, stale references, leaked secrets, and weakened gates.
9. Open/update a PR to `main` when integration is expected; do not merge without explicit authorization.
10. Verify CI on the exact resulting commit and report the files, commit, PR, checks, and remaining unverified claims.

Prepared-source credential scanning permits only the reviewed public upstream WebSocket TLS test-key path plus exact content hash documented in `docs/build-and-validation.md`. Do not generalize this to a test-directory/PEM exclusion or the production payload/input scanner.

Never claim that CI passed, a PR merged, branches synchronized, a release published, an artifact uploaded, a production signature succeeded, or identity continuity was proven unless current evidence establishes that exact claim. Label historical evidence as historical.

## 14. Core non-negotiable principles

- Inspect the live repository; do not invent files, inputs, target support, or workflow behavior.
- Preserve exact source identity, patch integrity, provenance, qualification, and fail-closed validation.
- Preserve the boundary between ordinary CI and production Android signing.
- Do not turn build evidence into runtime, upgrade, or release evidence.
- Do not perform destructive Git operations or merge/publish/sign without the required explicit authorization.
- Keep changes scoped. Report broader audit findings separately instead of bundling unrelated refactors.
- When documentation and implementation disagree, establish the actual behavior first, fix the scoped issue, and update the documentation so future agents do not repeat the mistake.

Patchset content-version metadata and its reviewed CHANGELOG determine the `custom.vP.R` suffix of new Stable releases. `R` increments only when Common/SOS patch content changes and a reviewed revision is committed; merely changing upstream version or rerunning a build never allocates a new revision. Never scan Releases to allocate a content revision. Historical `custom.vP.R` tags that predate `patchset-content-v1` retain legacy meaning: a tag without explicit version semantics must be held for review and must never be overwritten or silently reinterpreted. Coordinator Lite admission uses only upstream SHA plus both patch hashes; signing and release gates retain independent provenance checks. Preserve historical signed releases, Git tags and reviewed Patchset revision history; retired Coordinator-only files and refs are not release inputs.

### Windows ARM64 locked production route

Proof-admitted Stable Draft and live Nightly ARM64 workers must use the same locked native sequence as their pre-build dependency check: `flutter pub get --enforce-lockfile` before compilation, `flutter build windows --release --no-pub`, and immutable production transformation receipts before and after the native stages. Existing fixed-source recipes keep their pinned build.py hash; admitted live sources bind build.py to the verified prepared-source manifest and must match the native command sequence, failing closed on drift. Do not substitute test-only admission or bypass the lockfile gate to create a Draft. Run the Windows ARM64 inventory contracts; hosted build validation remains required.

### Supplemental Windows ARM64 fixture (Nightly 1.5.4 review)

`dry-run.yml` contains two isolated CI-only Windows ARM64 test workers and a separate two-target aggregate. Reuse formal prepared sources, the exact Flutter 3.44.9 Bridge and shared Windows build/installer code; `scripts/build/windows_arm64_fixture.py` checks the isolated native worker context, exact source and recipe, non-production receipts, configuration and package evidence. Keep its metadata artifacts separate from the original 13-target aggregate and production Windows receipts. No test bundle is uploaded; no Stable/Nightly approval, signing or publication is granted. Historical Windows/Mac recipe reconstruction must not require a Git checkout for legacy profiles. Native supplemental CI must actually pass before claiming qualification.

Dynamic stack CI discovers complete linear same-repository draft PR components rooted at main from live head/base relationships and exact Git ancestry. No branch allowlist or `CIF_STACK_TIP` variable is required. Never defer an ordinary PR, a fork, a broken/branching chain or a non-draft component. The exact ancestor cancellation controller is authoritative across branches; per-branch GitHub concurrency handles same-branch replacement. Do not introduce a shared workflow or native-job concurrency group that allows a late ancestor to preempt a newer tip. Cross-branch API cancellation still requires a scheduled control runner. On unmerged draft leaf closure, the lifecycle controller revalidates the surviving parent by replaying all jobs of its latest exact PR run only after checking live topology, unchanged head/base, and no newer run. The restored singleton root at the same head forces FULL. Never replay a merged, reopened, interior, branching or stale child event. No exact current parent run means request a fresh PR validation; no old child receipt confers its approval. Replays use the original workflow revision, so migrate older parent branches before relying on automatic restoration. Never rerun obsolete events or promote CI-only evidence to production.

BFP Intel formal CI for exact upstream 1.5.5 uses `scripts.build.macos_intel_runtime` to validate preinstalled LLVM 20/libclang and privately install checksum-pinned create-dmg. The exact official runtime step is replaced only after preflight; do not silently fall back to Homebrew LLVM source builds or weaken package gates. See `docs/ci-framework.md`. The same exact-source preflight runs in Stable and Nightly macOS Intel production workers following normal worker admission. ARM64 is unchanged. Hosted package evidence remains required.

CD uses the shared BFP algorithms through a separate hosted worker entry point. Only tag.yml and nightly.yml on main may use the CD pools. Stable and Nightly keys are separate from each other and CI. Set CD_BFP_CACHE=off to use the original dependency setup. Archive hits never replace source verification, independent variant verification, package checks or signatures. CD uses BRF read-only failure classification; the release router owns the fresh-Run budget and publication exclusions. The CI pilot remains isolated. CD_BFP_PAIR=on with CD_BFP_CACHE enabled opts Stable and Nightly into same-run Standard/SOS workers for Windows, macOS and stock Linux. Default to independent jobs until hosted qualification. Both variants must have their own prepared source, package checks and uploads. Never retry a partially uploaded pair automatically. The second build resets native installation trees and extracts a clean desktop SDK. Linux shares only the checked local dependency image and approved ABI archives. When a pair fails, use a fresh run with pairing off to isolate individual targets.

### Stable 1.5.5 exact-source ordinary CD dry-run candidate (#315)

Use `scripts/build/stable_dryrun_admission.py` only for protected-main `tag.yml` workflow_dispatch with explicit official tag `1.5.5`, release_mode=dry-run, no Formal/force retry or separate Wayland. Resolver checks official tag and release ID; the source lock, common/platform signatures, independent ARM64 Bridge/transform receipts, unified DRM source/package checks and DRF plan/completion must bind the same exact source, v4.2 hashes, run and custom SHA. Keep `stable_allowed=false`, no router, Draft, production signing, publication or historical package reuse authority. Preserve v4.1 and 1.5.4 historical approvals and existing CI fixture isolation. Run the targeted admission, Stable, Nightly, platform and repository contracts before integration; a code-only checkpoint is not hosted or production acceptance.

### CD retry evidence
BRF diagnosis never selects a job to replay and is independent of ACF deleting the finished run's binary payloads. Historical attempt statistics are observations only; the release routers retain their existing fresh-dispatch budget and gates.

### Shared native execution
Both CI and CD enter scripts/platform/run_platform.py for standard native builds. scripts/build/worker.py selects the same compiler command for each target. Keep the fixture reports in CI and signing, packaging authority and publication gates in CD. Shared worker-sdk and worker-pool actions select separate channel admission and cache namespaces. Pair scheduling projects the original target list onto runners without removing required evidence. Update the shared recipes and their contracts whenever platform setup changes.

### Nightly patch source

At the December 2026 review, main retained v4.2 for pinned fixtures. Development commit `41df03f` introduced Nightly v4.4. The main snapshot loader and source contracts passed locally for Standard and SOS on upstream `747ff95d` and `ed3a570`. These checks cover patch application and source structure only. Native builds, packaging and runtime validation remain open.

PR #390 compares v4.4 with its development predecessor for review only. CIF 52049485983 exposed incompatible older Linux patch contexts and a pinned v4.2 recipe check. Keep the original reviewed hashes and revision checks. Do not retarget this snapshot directly to main. Any Stable promotion must follow the separate reviewed promotion process below.

On main, live Nightly resolves development once in the source job. Propagate its
patch_pin to every patch-consuming worker and recheck the SHA in discovery,
source manifests and attested metadata. scripts/upstream/nightly_snapshot.py
reads only v4 patch data, never development workflows, scripts or signing files.
Keep the YubiKey job on its sparse main checkout. Stable, Stable probes,
Formal and legacy pinned replays keep the coordinator checkout. The router
samples development for deduplication. The dispatched resolver pins the
actual build snapshot. Never use a branch name as a worker pin.

For official versions newer than 1.5.5, the main Stable router stages an
updated v4 candidate only after a successful compatibility proof for that
exact upstream, main revision, patch hashes and target matrix. The router
may request an unsigned dry-run against the pinned development SHA. A staged
patch-promotion artifact contains candidate.patch and receipt.json. Apply
only against its recorded main_base in a reviewed main PR. It carries no
production or merge permission. Recheck the upstream tag and run the existing
Stable proof path after integration. Keep metadata/promotions/ history. A
diverging hotfix must be carried forward first. To roll back content create
a new reviewed revision using the prior main_base, never rewrite old history.

### P46 · Dry-run compatibility for Stable Draft

The Stable router may use successful Stable, Nightly, Unified manual and Stable/Nightly Formal dry-runs as compatibility evidence for a fresh Draft. Validate the official source, trusted coordinator code, complete target matrix and current recipe. A synchronized branch may share the same tree. The initial controller-only rollout also accepts the reviewed pre-rollout main after a constrained diff. Keep the legacy nightly_proof selector (run ID, attempt, source SHA) bound to GitHub metadata. Recheck receipts at Draft and publish, including the original planning attempt after retries. Evidence expires at the earliest artifact expiry or 14 days from its creation. A dry-run signing setting grants no signing authority. Preserve production rebuild, signing, qualification, manual publication and the independent Nightly proof fallback. Never promote dry-run binaries.
