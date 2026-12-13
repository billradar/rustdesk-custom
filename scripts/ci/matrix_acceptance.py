"""Check a freshly generated receipt against the exact current run and inventory."""
from scripts.ci.evidence_admission import verify_receipt
from scripts.ci.planner import enabled_targets
from scripts.ci.workflow import canonical_matrix


def check(receipt, env, channel=None, separate=False):
    run = dict(id=int(env['GITHUB_RUN_ID']), run_attempt=int(env['GITHUB_RUN_ATTEMPT']),
               head_sha=env['GITHUB_SHA'], path=env['GITHUB_WORKFLOW_REF'].split('@')[0])
    kind = 'ci-evidence' if channel is None else 'release-completion'
    upstream, ids, identity = verify_receipt(receipt, run, kind)
    base = sorted(row['id'] for row in enabled_targets(canonical_matrix()))
    if len(base) != 15 or len(set(base)) != 15:
        raise ValueError('Expected 15 distinct core targets')
    expected = base
    if channel is not None:
        from scripts.ci.release_dryrun import planned_targets
        if channel not in ('stable', 'nightly') or channel != receipt.get('channel'):
            raise ValueError('Unexpected channel')
        expected = sorted(row['id'] for row in planned_targets(channel, separate))
        if not set(base) <= set(expected) or len(expected) != (19 if separate else 15):
            raise ValueError('Release and native target inventories diverged')
    if ids != expected:
        raise ValueError('Incomplete or unexpected matrix')
    return dict(route=channel or receipt['identity'].get('entry_kind') or 'ci', run=run['id'],
                attempt=run['run_attempt'], custom_sha=run['head_sha'], upstream_sha=upstream,
                targets=len(ids), digest=identity)


def record(receipt, env, channel=None, separate=False):
    from scripts.validation.summary import publish, card
    result = check(receipt, env, channel, separate)
    print('Full matrix verified', result)
    publish('matrix-acceptance', card, 'Verified dry-run targets', list(result.items()))
