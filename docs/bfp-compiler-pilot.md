# BFP Intel compiler pilot registration

This draft registers a separate CI-only test route on protected main. It does
not restore or use the retired Intel source-only preflight or lock. It cannot
load or execute a draft PR checkout. No placeholder workflow is registered
for use with `--ref <pr>`; the target ref would select that ref's workflow
definition. Do not dispatch against a candidate branch.

A run requires the exact protected-main SHA (head/base/merge), official source,
reviewed recipe digest, and most recent fresh first-attempt L3/FULL CIF. The
existing read-only verifier checks canonical gate/plan and all 15 native
completions. The read credential is only present in the planner and no secrets
are inherited. The tested public main ref is verified again immediately before
compiler work. No production, signing, publication, CIF Gate replacement,
production variable, cross-run final package reuse, or cache-scope change.

After this registration is independently reviewed and integrated through normal
CIF, the new main must pass its own full CIF. Dispatch one trial at a time:
Intel Standard default (fat LTO, one codegen unit) versus either `thin-lto`
or `codegen-16`. Keep default concurrency. The completed jobs=2 experiment
is available for historical comparison only. Interleave at least
three successful independent builds per arm. Compare actual rustc process
overlap and flags, CI recipe and exact dependency cache observations, not
merely the requested environment variable. ARM/Windows/Linux/Android and
candidate-stack execution remain separately unadmitted. Conventional CIF remains
unchanged.

The sample collector refuses missing runner image and actual Rust/Cargo/Flutter/
Xcode/CMake/vcpkg versions, unresolved Pub package inventory, unclassified
vcpkg restores, and unobserved or ineffective Rust treatment even when package
checks pass. Flutter SDK archive status is separate from Pub: record actual
resolved cached package roots before/after and the Pub lock digest, not a
download-banner guess. Vcpkg compares actual installed, restored and source-built
port evidence, not merely the archive hit.
Run `python3 -m scripts.ci.bfp_trial_evidence sample1.json ...` on downloaded
metadata from independently verified successful Actions runs. It rejects
duplicate, unbalanced or mismatched arms, and never grants promotion.

Stable and Nightly use baseline only. Keep `CD_BFP_COMPILER_PROFILE` unset
or set to `baseline`. Any other value blocks the platform entry point.
The production allowlist is empty. Local comparison output cannot change it.
For rollback, restore baseline and start a fresh run under the normal release
policy. Do not reuse trial packages.
