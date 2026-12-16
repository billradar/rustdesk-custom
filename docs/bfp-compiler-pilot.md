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
Intel Standard default vs. `CARGO_BUILD_JOBS=2`, interleaved with at least
three successful independent builds per arm. Compare actual rustc process
overlap and flags, CI recipe and exact dependency cache observations, not
merely the requested environment variable. ARM/Windows/Linux/Android and
candidate-stack execution remain separately unadmitted. Conventional CIF remains
unchanged.
