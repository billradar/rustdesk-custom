# DRF migration inventory — PR B development

Baseline exact main `54e8c21f80c6a44b64378f807cd0d54bfaac0f4f`, Git tree `1f869b9aae688e77ba84df3f0cc18b233a520c4c`. This is a local implementation checkpoint, not hosted acceptance or production approval. The separate PR A hotfix #297 (tree `dc50b7320207965c9e0414ec8bf53b38039fb65a`) is applied locally for regression testing; it is not yet merged.

| Caller / dependency | Current transition | Required next work |
| --- | --- | --- |
| `ci.yml` native | Calls one credential-free `dry-run.yml` | Hosted scoped/full gate and receipt tests |
| `build-validation.yml` | Read-only compatibility forwarder, no duplicate workers; no live CD callers in the local candidate | Retire only after hosted migration validation |
| `build-validation-linux.yml` | Shared existing Linux fixture lane | Preserve DEB/RPM/runtime and unified DRM checks; rename only after consumer inventory |
| `tag.yml`, `nightly.yml` Formal | Direct DRF native-only caller, pinned current candidate, strict dispatch envelope; historic approval untouched | Validate both hosted entrypoints; ordinary CD path unchanged |
| `tag.yml`, `nightly.yml` ordinary dry-run/draft | Shared `prepare-source.yml`, `build-stable-windows.yml`, `build-stable-platforms.yml`, `build-stable-android.yml` and `build-platform.yml` | Extract channel-specific non-signing execution and release-mode evidence gates; no third build stack |
| `dry-run-manual.yml` | Dedicated manual entry, exact reviewed SHA, native-only plan and final native receipt; no CIF or release qualification | Hosted dispatch acceptance; workflow must exist on default branch for ordinary manual dispatch |
| BRF | Parent workflow names unchanged; recovery authorization unchanged | Verify explicit DRF route and retries; no production recovery expansion |
| BFP | Existing worker recipes/ZIP preflight retained | Align runtime toolchain, runner and cache provenance before reuse |
| Existing historical evidence | Original workflow names, artifact names and review JSON unchanged | Preserve immutable record interpretation |

Live direct path consumers: `ci.yml`, `tag.yml`, `nightly.yml`, `formal_entry_contract.py`, `formal_worker_contract.py`, `source_integration_contract.py`, `action_runtime_contract.py`, `test_workflow.py`. `stable_recipe_review.py` intentionally continues to expect the historical workflow path from historical evidence; do not rewrite it. The exact v4.1 recipe approval fails closed for v4.2 before compilation. It is not renewed here. The explicit Formal input now selects only the current reviewed CI-only SHA. Historical callers on the current branch fail closed instead of reusing expired approval; old commits and evidence are unchanged.

Evidence scope at this checkpoint: configured identities and same-run aggregate evidence only. Runtime toolchain measurements, authenticated cross-run source verification, artifact archive digest readback, expiry/partial reuse and ordinary Release Dry-run remain open. No new production gate or credentials are introduced. Local staged patch must not be promoted as hosted validation.

## Second checkpoint: independent and CD Formal dispatch

- Standalone `Unified Dry-run (native CI only)` uses `dry-run-manual.yml`, a thin, read-only dispatch entry. It invokes the shared `dry-run.yml` native DAG with an exact full 15-target plan. Stable/Nightly `formal_source_sha` also invokes that DAG only for the exact reviewed CIF candidate, non-main, explicit `dry-run`, no Wayland, force retry, router inputs or release credentials. A mixed Nightly Main Route + Formal request executes the gate and fails rather than silently skipping.
- Entry kind and native-only purpose are included in the deterministic plan and DRF configured evidence. Workers reconstruct the caller plan from the actual event and reject source/plan/caller mismatch. Native-only execution cannot satisfy `CIF Required Gate`; it never grants production eligibility. All historical recipe gates/records remain byte-for-byte unchanged.
- Ordinary Stable/Nightly dry-run currently uses `PRODUCTION` configuration and passes `RUSTDESK_KEY` and `RUSTDESK_PASSWORD` to its existing shared production workers. Moving that call into a credential-free DRF would contradict the agreed isolation. Keep ordinary routes unchanged at this checkpoint. Next separate the actual channel/configuration preflight and credential-bearing CD build lane, then design a release-mode validation receipt that cannot be confused with CI-only evidence. Do not put passwords or their unsalted fingerprints in artifacts; do not claim a non-production build proves the secret-dependent compiled configuration. Runtime toolchain evidence and trusted cross-run reuse are still not implemented. BRF observes existing CD/CIF workflow names; dedicated manual DRF recovery policy remains open.

## Third checkpoint: ordinary channel planning (no production authority)

Baseline main `31b9d33fda2ef1e456260782d85ef8963a0d9b5f` contains #297; PR B head `68ccfd9b02b772884e009279d8cfbd19218687b0` has tree `add544f75a213f55fd9f36850300367177f725a1`. The first hosted Plan B run was blocked by incomplete macOS ARM runner execution; downstream gates refused abandoned evidence. No gate relaxation is justified.

Both ordinary CD `resolve` jobs invoke the shared `scripts/ci/release_dryrun.py` after source resolution (and Stable lock creation), only in `dry-run` mode, before dedup. The module validates the actual dispatch envelope and read-only context, binds the selected channel/source, exact resolver outputs, current patch revision and hashes, Stable lock digest or Nightly discovery / already authenticated Main Route identity, and canonical target/recipe configuration. The 15 ordinary targets and four optional legacy Nightly Wayland targets are separate. The plan artifact contains an explicit `PLAN_READY` result, `native_build=NOT_RUN`, `production_configuration=NOT_VERIFIED`, and all release and cross-run reuse flags false. It excludes credential values, secret fingerprints and full environment snapshots.

The plan neither replaces existing source admission nor attests real build configuration. Native production-configuration workers, Stable draft preflight, aggregation, signing and publishing are unchanged; a completed production-configuration dry-run receipt and credential isolation remain outstanding. This is a preflight substage, not completion of ordinary CD Dry-run extraction. The artifact is not accepted by CIF or release gates as compilation evidence.
