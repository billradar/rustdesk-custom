# Stable 1.5.5 admission — evidence checkpoint

- Official release: [1.5.5](https://github.com/rustdesk/rustdesk/releases/tag/1.5.5), exact source `c8fcee54fa301850cbe22190e0c2dc38ba4f67bf`, Patchset v4.2.
- [PR #291 historical full native validation](https://github.com/billradar/rustdesk-custom/actions/runs/48357028053/attempts/2), custom head `744650883b63eb40d6245e3ed572cbc89a50835c`: 29 successful jobs, 3 skipped, 0 failed. Both the 13-target aggregate and independent supplemental Windows ARM64 two-target aggregate succeeded. Successful prior-attempt artifacts were retained in the same run.
- See `review.json` for all 15 target report artifact IDs, archive digests reported by GitHub, both aggregate identities and both Mac ARM64 transformation receipts. Archive bytes were not independently downloaded. The record is historical fixture evidence, not a release attestation. Expiring artifacts must not be mistaken for available evidence indefinitely.

## Reviewed boundaries

The companion `scripts/build/stable_recipe_review.py` independently rechecks the exact checked-out upstream source, current patch hashes, target matrix and runner mapping, common/platform signatures, Windows ARM64 dedicated bridge, Mac ARM64 locked recipe and integrated DRM recipe. The negative contracts reject evidence or authority drift. This is a read-only pre-admission checkpoint; it deliberately leaves all CI-only profiles and signing/publication gates unchanged.

## Remaining work before production dry-run

1. Introduce an explicit Stable-only production-configuration dry-run admission for the exact tag and reviewed recipe, separate from formal fixture receipts and protected-main publishing. Do not broaden the Nightly allowlist or approve a signature across arbitrary sources.
2. Reconcile Stable discovery/patch selection, reviewed common/platform adapters, locked Windows/macOS ARM64 production transforms and receipts, unified DRM production validation, and prepared-source/aggregate provenance. Preserve historical policies.
3. Update the ordinary CI baseline and source-review contract only when the maintained Stable profile is valid. The existing baseline is still 1.5.3/v3.
4. Verify protected workflow dispatch authorization and the complete production-configuration dry-run; keep signing/publication disabled for this test. Only then consider production eligibility, merge and release separately.

Production configuration, real signing, interactive runtime and remote-session testing remain unverified. No release authority is conferred by this checkpoint.

## Candidate integration draft (#315)

The candidate dry-run branch connects a dispatch-bound exact 1.5.5 exception to Stable discovery, same-run source lock, patch selection, common/native adapters, Windows/macOS ARM64 transformations, unified Linux DRM, and DRF plan/execution/completion. It does not set the maintained Profile's stable_allowed flag or alter historical approval files, router authorization, signing, Draft or publication conditions. The old 1.5.4 Nightly path remains separately pinned. Existing fixture receipts cannot supply ordinary CD completion. This is an unvalidated implementation checkpoint, not a production approval; require independent source/worker contract review and actual protected-main CD dry-run before claiming acceptance.
