# RustDesk 1.5.4 Nightly production-admission review

Status: **P0d integration / review pending** (Issue #200). This packet is not a production approval, a release authorization, or a substitute for new exact-run evidence.

## Verified candidate

- Upstream repository: rustdesk/rustdesk
- Upstream SHA: `7c980dfa24fedfc700df196adfe2d6db1912a7d8`, 1.5.4
- hbb_common: `4aa4ed26519b15ede45ca3fa5b955c687b4cd3ae`
- Candidate PR #287, custom head `c5752059d50b5e1bb507aa1b78c3803da792c85e`
- Patchset v4.2: Common `7cd6ac399f1c3e5b68bedd730c7b0dd541d5bfa10b0fe549cf0ae95b6fd81eea`, SOS `076a08c0d4a710e19ce08fd6e77f0c207293868b98c83a6471ab9a77e5d40813`
- [Hosted candidate validation](https://github.com/billradar/rustdesk-custom/actions/runs/47748161982), attempt 3, 13/13 targets and aggregate job 146460748765 passed. Aggregate report archive 16036564429, SHA-256 `3f9f18c4951a580dde44efe5fafa1269bf75c42ec666e499b9b044b2048dcf5a`. The log and artifact metadata were checked; the archive bytes have not been independently downloaded.
- CI 47748161952, API 47748161941, Mac recipe 47748162041, action runtime 47748161915 passed.

## Integration boundary

Integrate the validated patch, exact-source CI candidate registry, platform/Bridge worker changes and associated contracts independently on current main `27ca6caeaf0c6c423ecdf977ffc8678c00484b6c`. Preserve #286 official task-level Nightly admission. Re-anchor the v4.2 revision allocation to this base, retain v4.1 history, and re-run the candidate fixture for the same-repository development PR. No other upstream source is promoted. No protected-main write, signing, release dispatch or merge is part of this work.

The previous v4.1 recipe decision remains immutable historical evidence and must reject the new patch content. The historical formal manual entry for the old source will consequently fail closed; do not falsify its evidence or bypass its gate.

## P0d outstanding checks (before production admission)

| Gate | Status |
| --- | --- |
| Current-base PR CI and fresh 13-target aggregate | PASS on `455e9b6` (5/5 workflows, 13/13 targets) |
| Common/SOS patch semantics, provenance and exact source/recipe digests | Candidate tested; integration recheck pending |
| Production configuration and prepared-source receipt path | NOT TESTED |
| Windows ARM64 Standard/SOS (experimental default-build targets) | NOT TESTED |
| Unattended Wayland Standard/SOS x64/ARM64 (separate workflow policy) | NOT TESTED |
| Exact-source production build/platform/Bridge recipe admission | NOT APPROVED |
| Nightly-only profile admission, independent of Stable eligibility | NOT APPROVED |
| Production signing, runtime UI and real remote sessions | NOT TESTED |

Keep all existing required/default-build target gates. Do not turn an experimental failure into a pass, drop a required target, or mark the CI-only candidate stable_allowed. Review and test the normal production worker paths, including the macOS dedicated Bridge/transform and Windows ARM64 helper, not just the test workers. Add exact-source Nightly-specific admission only after the relevant evidence and review, separately from Stable and final signing/publication. The production path must regenerate and validate its own artifacts; never relabel test-only receipts as production.

## Next steps

1. Check the fresh integration run and review differences from current main.
2. Audit and validate the additional Windows ARM64 and Wayland recipes/targets on the exact source, with production-equivalent but credential-free validation where supported.
3. Propose the narrow production-recipe / Nightly-only gate changes with positive and negative contracts; no automatic approval or merge.
4. Obtain explicit merge authorization, then verify the actual guarded Nightly dry-run before restoring the automated Draft path. Do not modify Upstream Main compatibility until Nightly is restored.

Related: #200, #286, #287.


## P0d gate audit — 2026-12-07

Integration baseline `455e9b62656dae571177a4f4e56fa348982eae5f`: [run 47770000476](https://github.com/billradar/rustdesk-custom/actions/runs/47770000476) attempt 1, aggregate job 146505306576, report archive 16043701512, SHA-256 `6e7523916a19e16f2c307c4c841503366165fb158d1f6b7b2ae685bc2606af3e`. All five workflows succeeded. Archive metadata checked, archive bytes not independently downloaded.

Observed exact upstream recipe differences:

- Windows ARM64: Flutter 3.44.9 dedicated bridge replaces 3.44.8, official helper blob `7152b77bcc503c635cdab88a94ca1c212bbad4cf`. Existing production Windows transform receipt only covers common.dart and pubspec.yaml plus Bridge files; official helper also transforms dialog.dart, connection_page.dart and pubspec.lock. Candidate Mac validation already covers the five-file transform. Windows-specific native/PE/MSI/engine gates and production receipt validation still need an exact-source adaptation and real two-variant build.
- Wayland: official flutter-build.yml blob `33f31d09270e51e2cdd1bb25cb766e4e1de275d9` no longer contains build-rustdesk-linux-drm. Ordinary Linux job now compiles drm/drm-wake and supplies a prebuilt libdrmtap. Official build.py blob `96132345204824482d527e579cdecadfa8b5bcdd` pins libdrmtap `12600215d37ae66417a8dcef1e56c01ccf2933ac`, not either reviewed policy pin. Do not restore the removed job or blindly reuse the existing policy. Audit new dependency ABI, upstream license/build flags/test filters and package identity; adapt dedicated Wayland recipe separately. The already-tested stock Linux opt-out must remain intact.
- Common and native adapter approvals still deny this exact source in the normal production path. Do not set stable_allowed or append broad signature approvals to make the audit green.

New PR-only diagnostic workflow records actual production gate outcomes, target signatures/runners, DRM job structure and pin, and the actual changed-file inventory when the pinned Flutter helper runs in a scratch official checkout. It has contents:read only and produces no native packages, signing or release credentials. Its success means the audit ran, not that production admission passed. The next implementation must address the reviewed gaps and actually build Windows ARM64 and dedicated Wayland targets. No production admission or Upstream Main changes.

### Windows ARM64 phase 1 — receipt inventory adaptation

Read-only audit [47784220716](https://github.com/billradar/rustdesk-custom/actions/runs/47784220716) passed with all five production gates correctly BLOCKED. Audit archive 16043447182 (sha256:0298c15c08123dab9393c19e61b684aa1559a465e1efe11a7198ed60f5ad5a32); actual five-file transform matched the expected inventory, no untracked files. Implemented source-specific Windows ARM receipt inventory (five transform inputs plus six bridge files), pinned helper and lock diff verification, explicit rejection of missing/extra/unchanged transform files and formal manifests at production receipt entrypoints. Historical two-file inventory remains unchanged. Mac candidate uses the shared exact-source input list. Dedicated production ARM Bridge uses enforce-lockfile for the new exact source only. All production approval lists remain unchanged. New contract and actual upstream scratch transformation audit must pass; native Windows ARM64 EXE/MSI and production receipt flow remain NOT TESTED. Wayland implementation remains separate and pending.

### Supplemental Windows ARM64 native CI

Two isolated same-repository development PR workers use the same formal Standard/SOS source archive and exact Flutter 3.44.9 Bridge as the baseline fixture. They exercise native ARM64 Python/Dart/Rust/engine, pinned helper, shared build and EXE/MSI packager, PE machine/MSI template/configuration checks, fixture-specific transform receipt and two-target report aggregate. Only metadata is uploaded; installable binaries are removed. The existing thirteen-target aggregate remains independent. No production allowlist change. New native targets remain pending hosted CI evidence.

### Product direction change — unified Linux DRM (2026-12-07)

Owner decision: follow upstream 1.5.4 and combine ordinary Linux and unattended Wayland in the same Standard/SOS binaries. Do not introduce four more independent Wayland builds. Target matrix remains 13 base + 2 Windows ARM64 supplemental = 15. Exact 7c980dfa Linux workers must rebuild with drm/drm-wake, pinned libdrmtap 0.6.1, ABI and nonzero DRM tests, and native DEB/Fedora/SUSE payload checks. Previous stock/no-DRM reports are not evidence for this configuration. Historical Stable and older exact-source policies remain unchanged. Do not admit production until current reports, release routing, legacy DEB migration and runtime limitations are reviewed. Dedicated release routing is still historical and needs a separate source-aware retirement change before production admission.

### Unified Linux production package and Nightly routing preparation

The ordinary production Linux validator selects unified DRM only by the exact reviewed upstream SHA; binds immutable build.py and platform signature to the prepared manifest, requires nonzero DRM test evidence, validates one DEB and both RPMs (native architecture, private versioned capture library, SONAME, EGL/wake, canonical package identities and DEB migration metadata), retains existing configuration/checksum/credential gates. Nightly resolves the separate-Wayland option from exact source, uses the resolved option in prepare/build/aggregate/draft and skips only the redundant legacy lane on 7c980dfa. The legacy attestation Wayland option continues to mean separate experimental assets, not embedded DRM. Historical sources retain the prior option. No Stable approval, new Nightly source admission or production signing change; actual CI and production dry-run still pending.

### Owner correction: ancestry-based Wayland generation routing

`7c980dfa24fedfc700df196adfe2d6db1912a7d8` is the conservative reviewed transition boundary. Exact equality or a verified descendant of that commit selects unified Linux; verified ancestors retain the legacy separate option. Compare the full official Git SHAs using the official Compare endpoint; never order SHA strings or version strings. Divergent, unavailable or inconsistent ancestry fails closed. Discovery records generation and effective separate-lane option. Router, dedup and aggregate separately refuse newer unified sources until the exact DRM recipe is reviewed; never fall back to independent Wayland or no-DRM because the recipe is unreviewed. Existing Stable policy, signing and source admission are unchanged. Actual comparison confirms ae717917 is 12 commits behind the boundary and 634e41c is 5 commits ahead. Hosted CI required.


### P0d native CI acceptance and Mac production receipt preparation — 2026-12-08

Candidate custom commit `1bab956ea5feee73b658918725ae9ed0bc8f889d`: all six PR workflows succeeded after retrying the cancelled independent Mac SDK job. Full native run [47864203036](https://github.com/billradar/rustdesk-custom/actions/runs/47864203036): 13 base + 2 supplemental Windows ARM64 = 15/15 successful. Unified Linux four targets passed. Base aggregate artifact 16087838283, SHA-256 `3ef5adc36a525b9191520925ca48cad9f87e03e7d9912021be0e6a9afe7f2069`; supplemental aggregate artifact 16084278533, SHA-256 `2ce8e7255edcab8b84010e31cb233659bc56e4ff91dbdd381ccc3af9ea488f21`. GitHub job conclusions and artifact metadata checked; archive bytes not independently downloaded. Evidence applies to that exact CI commit and fictional configuration only.

Production Mac receipt preparation: select five exact locked transform inputs plus six Bridge files, reject missing/extra/unchanged transformations, bind source/recipe/manifest, retain historical two-file schema and protect the locked diff. A legacy or CI-only recipe cannot gain production authority from the inventory change. The diagnostic additionally reports the observed exact Mac recipe and its separate blocked production gate. Production recipe approval, exact-source reconstruction and real production worker execution remain pending; no Stable or Nightly approval list is changed. Native CI is not release qualification.

### Explicit Nightly recipe review (next gate)

Latest `f7a45b7991212f7b8aff32b93869928256102590` passed 6/6 workflows and 15/15 native targets (run 47961398312; base aggregate attempt 2, Windows ARM64 aggregate attempt 1). The new exact-source review module binds v4.2 patch hashes, common signature, all nine architecture recipes/15 targets, dedicated Mac and Windows ARM64 Bridge and unified Linux recipe to this evidence. Explicit Nightly review is separated from legacy formal Stable review, and can be exercised by the read-only audit. It sets release_eligible=false and nightly_build_admitted=false. Normal source/recipe admission remains denied; no production receipts, credentials or publication. Next work: integrate the reviewed recipe into actual production preparation, Bridge/worker verification, and artifact qualification with a separate Nightly-only admission decision, then owner-authorized merge and guarded dry-run. No Stable approval or Main scope expansion.

### Nightly worker preparation — shared locked Windows native core and channel propagation

Reuse the exact tested native command sequence in the separate production Windows ARM64 wrapper (five transformed inputs, six Bridge files, pinned build.py, explicit enforced-lockfile resolution and no second implicit pub get). Production wrapper requires native ARM64, PRODUCTION, Nightly identity, exact source/run/custom SHA and the normal production receipt gate; CI receipt and formal manifest remain forbidden. Prepared source verification and Windows package qualification bind the Nightly channel and common signature. The Windows shared helper and dedicated Bridge propagate the selected channel, and exact-source Nightly common Bridge uses the reviewed bridge Rust toolchain. No candidate source or adapter approval has been granted. These are production-path preparation changes, not evidence of successful production builds. Hosted regression tests and further Mac/source/adapter admission integration required.

### Mac Nightly worker integration preparation

Concurrent development head `4c30af3a401a80d07d15e95ef16d46a6e8678cf1` already binds common preparation/Windows workers to the Nightly channel and shares the exact three-stage Windows ARM64 build. This follow-up binds the dedicated Mac Bridge job to the same explicit channel, reconstructs the locked Mac recipe from immutable Git HEAD before and after the upstream helper, and checks the live pristine recipe against that identity. New exact-source Mac Bridge metadata is independently generated rather than routed through the Windows production receipt gate. Locked production receipt serialization preserves the exact recipe while normalizing YAML keys; native rendering retains original key types. The shared Bridge generator rechecks pinned helper/diff bytes before invocation. The old Mac policy still denies the candidate: no production approval or Stable change. The read-only audit and new contracts must pass before a separate Nightly admission decision. Actual production build and signing remain NOT TESTED.

### P0.5 guarded production-configuration dry-run admission

Native evidence on `b9389a428325955fdfd5f5c7a4e7349f9c598f23`: [47997323914](https://github.com/billradar/rustdesk-custom/actions/runs/47997323914), 15/15 targets and 6/6 workflows; base archive 16146920474 and Windows ARM64 archive 16144679459 (API digest metadata, not independently downloaded bytes). Introduce exact-source admission for manual main Nightly workflow_dispatch dry-run only, with pinned official run ID and SHA, no force retry, no separate Wayland and no formal fixture. The existing official-run discovery validates upstream identity and conclusion; human-pinned Dry Run is permitted only by this exact scope. Existing CI and Stable profiles stay unchanged, router skips compatibility-only sources, Draft remains denied. Common/platform/ARM Bridge and receipt fan-in recheck the exact recipe and production-context event, and aggregate validates the production manifests. The CI evidence is not a signing or release approval. No actual production run has been dispatched; official matching Nightly run not yet verified. New contracts and real source audit pending.

### Positive production-path audit after concurrent guarded admission

Development head 2e0d3bdbe4fb80899ffc6c478b412e350a52ef87 independently implemented the exact main-only pinned dry-run entry. This follow-up preserves it and extends the read-only audit to exercise the real exact upstream tree through the actual production adapters under a temporary synthetic dispatch event. The generic CI registry continues to exclude Windows ARM64; the dry-run platform gate checks its independently reviewed dedicated recipe instead, and the preflight checks all nine architecture recipes before dependencies. Locked Mac receipts are explicitly rejected outside the Nightly channel. Audit asserts Stable/Draft denials and marks synthetic context, release_eligible=false, production configuration NOT_TESTED, native builds not executed. The synthetic event is never production qualification or approval to merge or dispatch. Actual main production dry-run still needs owner-approved merge and pinned official run.
