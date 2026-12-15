# BFP candidate admission bootstrap

This independent approval boundary registers only an inspection command after
a reviewed merge to protected `main`. It doesn't register the compiler pilot,
start an Intel runner, build a binary, accept an execution grant, or authorize
a production change. It doesn't add any token, signer, repository secret,
release permission, CI runner setting or automatic trigger.

When installed, the repository owner can use Actions → **BFP candidate
admission (inspection only)** → **Run workflow**, select `main`, and give
the candidate PR number (0 for current main), latest L3 CIF run ID, full
head/base/merge and upstream SHAs, and recipe digest. For PR 0 all three
custom SHAs are the exact protected main SHA. Exact plan and gate artifacts
must be available from the newest first-attempt run. A recent green job
alone is insufficient. Here's the equivalent command **only after the
separately approved registration**, not a command to launch an experiment:

```bash
gh workflow run bfp-candidate-admission.yml --ref main \
  -f pr="$PR_NUMBER" -f cif_run="$CIF_RUN_ID" \
  -f head="$HEAD_SHA" -f base="$BASE_SHA" -f merge="$MERGE_SHA" \
  -f source="$UPSTREAM_SHA" -f recipe_digest="$RECIPE_DIGEST"
```

The first job checks the repository/owner, workflow/ref/SHA and attempt
before checkout. The inspector additionally checks live GitHub metadata,
including its current exact protected default branch, workflow ID, run ID,
owner, and immutable commit. It fetches only the approved candidate PR
merge ref from public GitHub as data and leaves the protected controller
checkout unchanged. The controller-only token has read access and is not
passed to Git fetch. The shared `bfp_candidate.py` verifier is byte-identical
to the stack's initial Phase A verifier. Do not trust a same-named green
run on a different ref or trust a copied summary as an execution grant.
The result is summary metadata only and always says
`execution_authorized: false`.

A future merge advances protected main. Reconcile main into the three
BFP stack layers without rewriting history and obtain fresh full stack-tip
CIF for the resulting exact identity before inspecting them. If current
`main` has only scoped or post-merge compatibility verification, its
inspection is intentionally denied until there is current exact L3
evidence. Missing, stale, replaced or unreadable evidence also denies.

## Remaining approvals and runtime acceptance

No dispatch was attempted for this draft. Local contract fixtures are not a
hosted proof or authorization to skip protected-branch checks. After approval
of any registration, test the real metadata-only dispatch for main and a
qualified draft tip plus fork/non-tip/stale/changed/failed negatives.

A separate review is required for a statically pinned, immutable Intel-only
executor. The controller must pass a closed, verified identity within the
same trusted caller. The executor must revalidate that identity, compile
the exact admitted checkout (not the controller revision or a PR branch
workflow), bind both variant source and checked package reports to it,
and observe flags at the tool boundary. Run only fresh GitHub-hosted
non-production experiments, with no inherited credentials or signing,
release, cancellation or historical binary authority. Keep the pilot disabled
until these execution and isolation checks pass.
