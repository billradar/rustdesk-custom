# CIF baseline audit — Phase 0

Base: `8a77e1802fea4001927b341309dd8985cae79e13`. Measured historical samples, not billing minutes. No production operation is authorized by this report.

| Run | Success | Skipped | Successful job-minutes | Successful jobs wall span |
|---|---:|---:|---:|---:|
| [#48472705168](https://github.com/billradar/rustdesk-custom/actions/runs/48472705168) | 33 | 4 | 54 | 38.8 |
| [#48472705166](https://github.com/billradar/rustdesk-custom/actions/runs/48472705166) | 29 | 3 | 752.4 | 147.5 |
| [#48472705172](https://github.com/billradar/rustdesk-custom/actions/runs/48472705172) | 3 | 0 | 5 | 4.3 |
| [#48445520050](https://github.com/billradar/rustdesk-custom/actions/runs/48445520050) | 24 | 4 | 26.9 | 7.7 |
| [#48445520061](https://github.com/billradar/rustdesk-custom/actions/runs/48445520061) | 29 | 3 | 705.1 | 100.6 |
| [#48445519993](https://github.com/billradar/rustdesk-custom/actions/runs/48445519993) | 3 | 0 | 5.2 | 4.3 |
| [#48445519991](https://github.com/billradar/rustdesk-custom/actions/runs/48445519991) | 3 | 0 | 7.7 | 3.7 |
| [#48445520039](https://github.com/billradar/rustdesk-custom/actions/runs/48445520039) | 3 | 0 | 2.3 | 2.1 |

#290: 65 successful jobs and 811.4 job-minutes. #291: 62 successful jobs and 747.2 job-minutes across the five listed runs. No estimate of charges or savings is implied.

The three #290 source identities were baseline 1.5.3 (`95cca3f6`), Nightly 1.5.5 master (`3f009d16`) and the 1.5.4 native fixture (`7c980dfa`). These are not interchangeable evidence.

## All 27 baseline workflow definitions

| Workflow | Triggers | Jobs | Calls | Concurrency |
|---|---|---:|---|---|
| `action-runtime.yml` | pull_request, push, workflow_dispatch | 3 | — | none |
| `android-yubikey-signing-test.yml` | workflow_dispatch | 5 | compat-check.yml, prepare-source.yml, build.yml | defined |
| `api-failover.yml` | pull_request, workflow_dispatch | 1 | — | none |
| `build-platform.yml` | workflow_call | 1 | — | none |
| `build-reliability.yml` | workflow_run | 2 | — | defined |
| `build-stable-android.yml` | workflow_call | 2 | build-platform.yml | none |
| `build-stable-platforms.yml` | workflow_call | 3 | build-platform.yml | none |
| `build-stable-windows.yml` | workflow_call | 6 | — | none |
| `build-validation-linux.yml` | workflow_call | 3 | compat-check.yml, prepare-source.yml | none |
| `build-validation.yml` | pull_request, workflow_call | 8 | compat-check.yml, prepare-source.yml, build-validation-linux.yml | none |
| `build-wayland-target.yml` | workflow_call | 1 | — | none |
| `build.yml` | workflow_call | 7 | build-platform.yml, build-platform.yml | none |
| `ci.yml` | workflow_dispatch, pull_request, push | 13 | compat-check.yml, compat-check.yml | defined |
| `compat-check.yml` | workflow_call | 9 | — | none |
| `diagnostic-logs.yml` | pull_request | 1 | — | none |
| `macos-arm64-compatibility.yml` | pull_request, workflow_dispatch | 3 | — | defined |
| `nightly-admission-audit.yml` | pull_request | 1 | — | none |
| `nightly.yml` | workflow_dispatch | 11 | build-validation.yml, prepare-source.yml, wayland.yml, build-stable-windows.yml, build-stable-platforms.yml, build-stable-android.yml | defined |
| `prepare-source.yml` | workflow_call | 1 | — | none |
| `publish-stable.yml` | workflow_dispatch | 1 | — | defined |
| `release-asset-verification.yml` | pull_request, workflow_dispatch | 2 | — | none |
| `tag.yml` | workflow_dispatch | 11 | build-validation.yml, prepare-source.yml, build-stable-windows.yml, build-stable-platforms.yml, build-stable-android.yml | defined |
| `test-android-v3-signing.yml` | workflow_dispatch | 1 | — | defined |
| `upstream-main-compatibility.yml` | workflow_dispatch, schedule | 5 | compat-check.yml | defined |
| `upstream-nightly.yml` | schedule, workflow_dispatch | 2 | compat-check.yml | defined |
| `upstream-stable.yml` | schedule, workflow_dispatch | 1 | — | defined |
| `wayland.yml` | workflow_call | 2 | build-wayland-target.yml | none |

## Baseline job dependencies and artifact edges

The following is mechanically derived from the fixed tree. Artifact names are expressions, not actual artifacts; caches include explicitly declared cache actions and cache inputs. Secrets values were not accessed.

### `action-runtime.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `windows-tools` | — | windows-2022 | — |
| `windows-arm64-flutter` | — | windows-11-arm | — |
| `local-contract` | — | ubuntu-22.04 | — |

### `android-yubikey-signing-test.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `resolve` | — | ubuntu-22.04 | — |
| `compatibility` | resolve | ./.github/workflows/compat-check.yml | — |
| `prepare` | ['resolve', 'compatibility'] | ./.github/workflows/prepare-source.yml | — |
| `build` | ['resolve', 'compatibility', 'prepare'] | ./.github/workflows/build.yml | — |
| `android-sign` | ['resolve', 'compatibility', 'prepare', 'build'] | ['self-hosted', 'linux', 'arm64', 'rustdesk-signing', 'android-signing', 'yubikey'] | — |

### `api-failover.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `transport` | — | ${{ matrix.runner }} | actions/upload-artifact api-transport-${{ matrix.runner }}-${{ github.run_id }}-${{ github.run_attempt }} |

### `build-platform.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `platform-build` | — | ${{ inputs.runner }} | actions/download-artifact ${{ inputs.source_artifact }}; actions/download-artifact ${{ inputs.macos_bridge_artifact }}; actions/upload-artifact ${{ inputs.platform == 'android' && 'android-build-input' \|\| 'rustdesk' }}-${{ inputs.channel }}-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-${{ inputs.variant }}-${{ inputs.platform }}-${{ inputs.arch }}; actions/upload-artifact diagnostic-${{ inputs.platform }}-${{ inputs.arch }}-${{ inputs.variant }}-${{ github.run_id }}-${{ github.run_attempt }} |

### `build-reliability.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `observe` | — | ubuntu-22.04 | actions/upload-artifact build-reliability-${{ github.event.workflow_run.id }}-${{ github.event.workflow_run.run_attempt }}-${{ github.run_id }} |
| `ci-dashboard` | — | ubuntu-22.04 | actions/upload-artifact ci-dashboard-${{ github.event.workflow_run.id }}-${{ github.event.workflow_run.run_attempt }}-${{ github.run_id }} |

### `build-stable-android.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `plan` | — | ubuntu-22.04 | actions/upload-artifact target-plan-android-${{ github.run_id }} |
| `android-platforms` | plan | ./.github/workflows/build-platform.yml | — |

### `build-stable-platforms.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `plan` | — | ubuntu-22.04 | actions/upload-artifact target-plan-platforms-${{ github.run_id }} |
| `macos-arm64-bridge` | — | ubuntu-22.04 | actions/upload-artifact macos-arm64-bridge-${{ github.run_id }} |
| `platforms` | ['plan', 'macos-arm64-bridge'] | ./.github/workflows/build-platform.yml | — |

### `build-stable-windows.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `windows-helper` | — | windows-2022 | actions/download-artifact ${{ inputs.standard_artifact }}; actions/upload-artifact windows-helper-${{ github.run_id }} |
| `build` | windows-helper | ${{ matrix.runner }} | actions/download-artifact ${{ matrix.variant == 'standard' && inputs.standard_artifact \|\| inputs.sos_artifact }}; actions/download-artifact windows-helper-${{ github.run_id }}; actions/upload-artifact rustdesk-${{ inputs.channel }}-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-${{ matrix.variant }}-windows-x86_64 |
| `validate` | build | ubuntu-22.04 | actions/download-artifact rustdesk-*-windows-x86_64; actions/upload-artifact channel-validation-${{ github.run_id }} |
| `arm64-bridge` | — | ubuntu-22.04 | actions/upload-artifact windows-arm64-bridge-${{ github.run_id }} |
| `build-arm64` | arm64-bridge | windows-11-arm | actions/download-artifact ${{ matrix.variant == 'standard' && inputs.standard_artifact \|\| inputs.sos_artifact }}; actions/download-artifact windows-arm64-bridge-${{ github.run_id }}; actions/upload-artifact rustdesk-${{ inputs.channel }}-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-${{ matrix.variant }}-windows-aarch64 |
| `validate-arm64` | build-arm64 | ubuntu-22.04 | actions/download-artifact rustdesk-*-windows-aarch64; actions/upload-artifact channel-validation-arm64-${{ github.run_id }} |

### `build-validation-linux.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `compatibility` | — | ./.github/workflows/compat-check.yml | — |
| `formal-prepare` | — | ./.github/workflows/prepare-source.yml | — |
| `native` | ['compatibility', 'formal-prepare'] | ${{ matrix.runner }} | actions/download-artifact ${{ matrix.variant == 'standard' && (inputs.reuse_prepared && inputs.prepared_standard \|\| needs.formal-prepare.outputs.standard_artifact) \|\| (inputs.reuse_prepared && inputs.prepared_sos \|\| needs.formal-prepare.outputs.sos_artifact) }}; actions/upload-artifact v4-linux-x86_64-standard-runtime-${{ github.run_attempt }}; actions/upload-artifact v4-linux-x86_64-standard-session-${{ github.run_attempt }}; actions/upload-artifact v4-linux-deb-rpm-${{ matrix.arch }}-${{ matrix.variant }}-smoke-report |

### `build-validation.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `compatibility` | — | ./.github/workflows/compat-check.yml | — |
| `formal-prepare` | — | ./.github/workflows/prepare-source.yml | — |
| `macos-arm64-bridge` | — | ubuntu-22.04 | actions/upload-artifact macos-arm64-ci-bridge-${{ github.run_id }}; actions/upload-artifact macos-arm64-formal-bridge-${{ github.run_id }} |
| `package` | ['compatibility', 'macos-arm64-bridge', 'formal-prepare'] | ${{ matrix.runner }} | actions/download-artifact ${{ matrix.variant == 'standard' && needs.formal-prepare.outputs.standard_artifact \|\| needs.formal-prepare.outputs.sos_artifact }}; actions/download-artifact macos-arm64-formal-bridge-${{ github.run_id }}; actions/upload-artifact v4-formal-mac-arm64-${{ matrix.variant }}-receipt; actions/upload-artifact v4-fixture-${{ matrix.platform }}-${{ matrix.arch }}-${{ matrix.variant }}-report |
| `linux` | ['compatibility', 'formal-prepare'] | ./.github/workflows/build-validation-linux.yml | — |
| `formal-summary` | ['compatibility', 'formal-prepare', 'macos-arm64-bridge', 'package', 'linux'] | ubuntu-22.04 | actions/download-artifact v4-fixture-*-report; actions/download-artifact v4-linux-deb-rpm-*-smoke-report; actions/download-artifact v4-formal-mac-arm64-*-receipt; actions/upload-artifact formal-v4-dry-run-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `windows-arm64-fixture` | ['compatibility', 'formal-prepare', 'macos-arm64-bridge'] | windows-11-arm | actions/download-artifact ${{ matrix.variant == 'standard' && needs.formal-prepare.outputs.standard_artifact \|\| needs.formal-prepare.outputs.sos_artifact }}; actions/download-artifact macos-arm64-formal-bridge-${{ github.run_id }}; actions/upload-artifact supplemental-windows-arm64-${{ matrix.variant }}-report |
| `windows-arm64-summary` | ['windows-arm64-fixture'] | ubuntu-22.04 | actions/download-artifact supplemental-windows-arm64-*-report; actions/upload-artifact supplemental-windows-arm64-${{ github.run_id }}-attempt-${{ github.run_attempt }} |

### `build-wayland-target.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `platform-build` | — | ${{ inputs.runner }} | actions/download-artifact ${{ inputs.source_artifact }}; actions/upload-artifact rustdesk-wayland-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-${{ inputs.variant }}-${{ inputs.arch }}; actions/upload-artifact diagnostic-wayland-${{ inputs.variant }}-${{ inputs.arch }}-${{ github.run_id }}-${{ github.run_attempt }} |

### `build.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `plan` | — | ubuntu-22.04 | actions/upload-artifact target-plan-${{ github.run_id }} |
| `windows-helper` | — | windows-2022 | actions/download-artifact ${{ inputs.standard_artifact }}; actions/upload-artifact windows-helper-${{ github.run_id }} |
| `build` | ['plan', 'windows-helper'] | ${{ matrix.runner }} | actions/download-artifact ${{ matrix.variant == 'standard' && inputs.standard_artifact \|\| inputs.sos_artifact }}; actions/download-artifact windows-helper-${{ github.run_id }}; actions/upload-artifact rustdesk-${{ inputs.channel }}-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-${{ matrix.variant }}-windows-x86_64 |
| `platforms` | plan | ./.github/workflows/build-platform.yml | — |
| `android-platforms` | plan | ./.github/workflows/build-platform.yml | — |
| `validate` | build | ubuntu-22.04 | actions/download-artifact rustdesk-*-windows-x86_64; actions/upload-artifact channel-validation-${{ github.run_id }} |
| `aggregate` | ['plan', 'build', 'validate', 'platforms', 'android-platforms'] | ubuntu-22.04 | actions/download-artifact rustdesk-${{ inputs.channel }}-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-*; actions/download-artifact diagnostic-*; actions/upload-artifact platform-aggregate-${{ github.run_id }}-attempt-${{ github.run_attempt }} |

### `ci.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `stable-155-patch-probe` | — | ubuntu-22.04 | actions/upload-artifact stable-155-delta-${{ matrix.variant }}-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `nightly-v4-candidate` | — | ./.github/workflows/compat-check.yml | — |
| `classify` | — | ubuntu-22.04 | — |
| `docs-only-summary` | classify | ubuntu-22.04 | — |
| `resolve` | classify | ubuntu-22.04 | actions/upload-artifact channel-discovery-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `compatibility` | resolve | ./.github/workflows/compat-check.yml | — |
| `qualification` | ['resolve', 'compatibility'] | ubuntu-22.04 | actions/upload-artifact ci-qualification-${{ github.sha }}; actions/download-artifact test-bridge-${{ github.run_id }}; actions/upload-artifact ci-bridge-${{ github.sha }} |
| `dashboard` | ['classify', 'resolve', 'compatibility', 'qualification'] | ubuntu-22.04 | actions/upload-artifact ci-dashboard-snapshot-${{ github.run_id }}-${{ github.run_attempt }} |
| `historical-patch-applicability` | classify | ubuntu-22.04 | — |
| `historical-hbb-compile` | ['classify', 'historical-patch-applicability'] | ubuntu-22.04 | — |
| `admitted-source-patch-probe` | classify | ubuntu-22.04 | — |
| `historical-linux-interface` | classify | ubuntu-22.04 | actions/upload-artifact build-adapter-drm-review-51f94394 |
| `historical-platform-interface` | classify | ubuntu-22.04 | actions/upload-artifact v4-${{ matrix.platform }}-interface-review |

### `compat-check.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `resolve` | — | ubuntu-22.04 | actions/upload-artifact patchset-selection-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }}-attempt-${{ github.run_attempt }} |
| `contracts` | — | ubuntu-22.04 | — |
| `update-verifier` | — | ubuntu-22.04 | — |
| `stable-update-source` | — | ubuntu-22.04 | — |
| `preflight` | resolve | ubuntu-22.04 | actions/upload-artifact preflight-${{ matrix.variant }}-report-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }}-attempt-${{ github.run_attempt }} |
| `bridge` | ['resolve'] | ubuntu-22.04 | actions/upload-artifact test-bridge-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }} |
| `windows-helper` | resolve | windows-2022 | actions/upload-artifact windows-helper-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }} |
| `flutter-analyze` | ['resolve', 'bridge'] | ubuntu-22.04 | actions/download-artifact test-bridge-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }}; actions/upload-artifact flutter-${{ matrix.variant }}-report-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }}-attempt-${{ github.run_attempt }} |
| `validation-report` | ['resolve', 'contracts', 'preflight', 'bridge', 'flutter-analyze', 'windows-helper'] | ubuntu-22.04 | actions/download-artifact ${{ inputs.isolate_artifacts && format('*report-{0}-{1}-attempt-*', github.run_id, inputs.upstream_sha) \|\| format('*report-{0}*', github.run_id) }}; actions/upload-artifact generation-compatibility-${{ github.run_id }}${{ inputs.isolate_artifacts && format('-{0}', inputs.upstream_sha) \|\| '' }}-attempt-${{ github.run_attempt }} |

### `diagnostic-logs.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `diagnostics` | — | ${{ matrix.runner }} | actions/upload-artifact diagnostic-results-${{ matrix.runner }}-${{ github.run_id }}-${{ github.run_attempt }} |

### `macos-arm64-compatibility.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `source-and-sdk` | — | macos-26 | — |
| `intel-runner` | — | macos-26-intel | — |
| `runner-policy-contract` | — | ubuntu-22.04 | — |

### `nightly-admission-audit.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `audit` | — | ubuntu-22.04 | actions/upload-artifact nightly-admission-audit-${{ github.run_id }}-attempt-${{ github.run_attempt }} |

### `nightly.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `formal-gate` | — | ubuntu-22.04 | — |
| `formal-dry-run` | formal-gate | ./.github/workflows/build-validation.yml | — |
| `resolve` | — | ubuntu-22.04 | actions/upload-artifact nightly-discovery-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `prepare` | resolve | ./.github/workflows/prepare-source.yml | — |
| `wayland-build` | ['resolve', 'prepare'] | ./.github/workflows/wayland.yml | — |
| `windows-build` | ['resolve', 'prepare'] | ./.github/workflows/build-stable-windows.yml | — |
| `platforms-build` | ['resolve', 'prepare'] | ./.github/workflows/build-stable-platforms.yml | — |
| `android-build` | ['resolve', 'prepare'] | ./.github/workflows/build-stable-android.yml | — |
| `android-sign` | ['resolve', 'android-build'] | ['self-hosted', 'linux', 'arm64', 'rustdesk-signing', 'android-signing', 'yubikey'] | — |
| `aggregate` | ['resolve', 'windows-build', 'platforms-build', 'android-build', 'wayland-build', 'android-sign'] | ubuntu-22.04 | actions/download-artifact rustdesk-nightly-*; actions/download-artifact rustdesk-wayland-*; actions/download-artifact android-build-input-nightly-*; actions/upload-artifact release-attestation-nightly-${{ github.run_id }}-attempt-${{ github.run_attempt }}; actions/upload-artifact nightly-qualification-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `draft` | ['resolve', 'aggregate'] | ubuntu-22.04 | actions/download-artifact rustdesk-nightly-*; actions/download-artifact rustdesk-wayland-*; actions/download-artifact android-build-input-nightly-* |

### `prepare-source.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `prepare` | — | ubuntu-22.04 | actions/upload-artifact ${{ steps.identity.outputs.standard_artifact }}; actions/upload-artifact ${{ steps.identity.outputs.sos_artifact }} |

### `publish-stable.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `publish` | — | ubuntu-22.04 | actions/upload-artifact stable-publication-${{ github.run_id }}-attempt-${{ github.run_attempt }} |

### `release-asset-verification.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `offline-contracts` | — | ubuntu-22.04 | — |
| `release-assets` | — | ubuntu-22.04 | — |

### `tag.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `formal-gate` | — | ubuntu-22.04 | — |
| `formal-dry-run` | formal-gate | ./.github/workflows/build-validation.yml | — |
| `resolve` | — | ubuntu-22.04 | actions/upload-artifact ${{ steps.lock.outputs.lock_artifact }} |
| `draft-preflight` | resolve | ubuntu-22.04 | actions/download-artifact ${{ needs.resolve.outputs.lock_artifact }}; actions/upload-artifact release-preflight-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `prepare` | ['resolve', 'draft-preflight'] | ./.github/workflows/prepare-source.yml | — |
| `windows-build` | ['resolve', 'draft-preflight', 'prepare'] | ./.github/workflows/build-stable-windows.yml | — |
| `platforms-build` | ['resolve', 'prepare'] | ./.github/workflows/build-stable-platforms.yml | — |
| `android-build` | ['resolve', 'prepare'] | ./.github/workflows/build-stable-android.yml | — |
| `android-sign` | ['resolve', 'android-build'] | ['self-hosted', 'linux', 'arm64', 'rustdesk-signing', 'android-signing', 'yubikey'] | — |
| `aggregate` | ['resolve', 'draft-preflight', 'windows-build', 'platforms-build', 'android-build', 'android-sign'] | ubuntu-22.04 | actions/download-artifact ${{ needs.resolve.outputs.lock_artifact }}; actions/download-artifact rustdesk-stable-${{ needs.resolve.outputs.upstream_version }}-${{ needs.resolve.outputs.upstream_sha }}-*; actions/download-artifact android-build-input-stable-${{ needs.resolve.outputs.upstream_version }}-${{ needs.resolve.outputs.upstream_sha }}-*; actions/upload-artifact release-attestation-stable-${{ github.run_id }}-attempt-${{ github.run_attempt }}; actions/upload-artifact platform-aggregate-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `draft` | aggregate | ubuntu-22.04 | actions/download-artifact ${{ needs.aggregate.outputs.lock_artifact }}; actions/download-artifact rustdesk-stable-${{ needs.aggregate.outputs.upstream_version }}-${{ needs.aggregate.outputs.upstream_sha }}-*; actions/download-artifact android-build-input-stable-${{ needs.aggregate.outputs.upstream_version }}-${{ needs.aggregate.outputs.upstream_sha }}-* |

### `test-android-v3-signing.yml`

Workflow permissions: `{'contents': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `runtime-preflight` | — | ['self-hosted', 'linux', 'arm64', 'rustdesk-signing', 'android-signing', 'yubikey'] | — |

### `upstream-main-compatibility.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `resolve` | — | ubuntu-22.04 | actions/upload-artifact upstream-main-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `compatibility` | resolve | ./.github/workflows/compat-check.yml | — |
| `compatibility-receipt` | ['resolve', 'compatibility', 'interface-review'] | ubuntu-22.04 | actions/upload-artifact main-route-compatibility-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `interface-review` | resolve | ubuntu-22.04 | actions/upload-artifact upstream-interface-review-${{ github.run_id }} |
| `propose-interface-review` | interface-review | ubuntu-22.04 | actions/download-artifact upstream-interface-review-${{ github.run_id }} |

### `upstream-nightly.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `route` | — | ubuntu-22.04 | actions/upload-artifact nightly-route-${{ github.run_id }}-attempt-${{ github.run_attempt }} |
| `compatibility` | route | ./.github/workflows/compat-check.yml | — |

### `upstream-stable.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `route` | — | ubuntu-22.04 | — |

### `wayland.yml`

Workflow permissions: `{'contents': 'read', 'actions': 'read'}`.

| Job | Needs | Runner / reusable | Artifact/cache declarations |
|---|---|---|---|
| `build` | — | ./.github/workflows/build-wayland-target.yml | — |
| `aggregate` | build | ubuntu-22.04 | actions/download-artifact rustdesk-wayland-${{ inputs.upstream_version }}-${{ inputs.upstream_sha }}-*; actions/upload-artifact wayland-qualification-${{ github.run_id }} |

## Migration boundaries

- Keep the `ci.yml` workflow name for workflow-run consumers and historical evidence. Retain manual exact-ref compatibility, automatic stable-router compatibility, upstream-main monitor, and independent production workflows.
- Reuse platform workers and canonical matrix. 13 base plus 2 supplemental targets; no legacy Wayland lane in CIF.
- Preserve private release asset audit manual permissions; invoke only its offline contract from CI.
- Retain same-run prepared-source/bridge validation and artifact paths on legacy formal dry-run. Scoped receipts use new CI-only schemas.
- Cross-run artifact reuse, generalized compatibility identity reuse, required branch protection change, and runtime/production admission are outside this PR.
- Exact savings require hosted runs and measured successful job timings after implementation.
