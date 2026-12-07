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
| Current-base PR CI and fresh 13-target aggregate | PENDING |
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
