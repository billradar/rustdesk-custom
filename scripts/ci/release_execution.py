"""Check ordinary CD entry before the shared credential-bearing workers.

The receipt is a same-run planning check, not compiled evidence or authority
for signing, release, artifact reuse, or skipping any native worker.
"""
import argparse
import json
import os
from pathlib import Path
import re

from scripts.upstream.patchsets import valid_version
from scripts.ci import release_dryrun as plan


def request(channel, mode, event):
    """Reject absent or foreign artifact selectors *before* downloading."""
    require = plan.require
    require(mode in ('dry-run', 'draft'), 'invalid execution mode')
    inputs = plan.context(channel, event, mode)
    env = os.environ
    require(plan.hex_value(env.get('DRF_EXPECTED_UPSTREAM_SHA'),40)
            and valid_version(env.get('DRF_EXPECTED_VERSION',''),channel)
            and re.fullmatch(r'v[1-9][0-9]*', env.get('DRF_EXPECTED_PATCHSET','')),
            'missing resolver source identity')
    from scripts.build import stable_dryrun_admission as admission
    from scripts.release.compat_proof import dispatch_proof
    if channel == 'stable' and env.get('DRF_EXPECTED_UPSTREAM_SHA') == admission.SOURCE and not dispatch_proof(admission.SOURCE):
        require(mode == 'dry-run' and env.get('DRF_EXPECTED_VERSION') == admission.TAG
                and env.get('DRF_EXPECTED_PATCHSET') == 'v4', 'candidate is dry-run only')
        admission.event_context(admission.SOURCE, env=env, event=event)
    if mode == 'draft':
        require(env['GITHUB_REF'] == 'refs/heads/main' and not inputs.get('main_route_plan'),
                'draft dispatch requires main and no Main Route plan')
        require(not any(env.get(k) for k in ('DRF_PLAN_DIGEST','DRF_PLAN_ARTIFACT','DRF_RESOLVED_ARTIFACT')),
                'draft cannot consume dry-run planning evidence')
        return None
    run = env['GITHUB_RUN_ID']
    match = re.fullmatch(r'drf-release-plan-'+run+r'-attempt-([1-9][0-9]*)', env.get('DRF_PLAN_ARTIFACT',''))
    require(match is not None and plan.hex_value(env.get('DRF_PLAN_DIGEST'),64), 'missing or foreign plan identity')
    attempt = int(match.group(1))
    require(1 <= attempt <= int(env['GITHUB_RUN_ATTEMPT']), 'invalid planning attempt')
    require(env.get('DRF_RESOLVED_ARTIFACT') == plan.artifact_names(channel,run,attempt)[1],
            'artifact identity mismatch')
    return attempt


def verify(channel, mode, event, receipt=None, resolved=None):
    require = plan.require
    attempt = request(channel, mode, event)
    if mode == 'draft':
        require(receipt is None or not receipt.exists(), 'unexpected draft receipt')
        return 'EXISTING_DRAFT_GATES_REQUIRED'
    require(receipt is not None and receipt.is_file() and not receipt.is_symlink(), 'missing plan receipt')
    raw = receipt.read_bytes()
    require(len(raw) <= 1024*1024, 'oversized plan receipt')
    actual = json.loads(raw)
    require(isinstance(actual, dict) and type(actual.get('run_attempt')) is int and actual['run_attempt'] == attempt,
            'invalid receipt attempt')
    require(actual.get('plan_digest') == os.environ['DRF_PLAN_DIGEST'], 'resolver plan digest mismatch')
    require(resolved is not None, 'missing resolved artifact')
    expected = plan.make_plan(channel, resolved, event, plan_attempt=attempt)
    # Rebuild exact canonical receipt from the original resolved artifact and
    # current checked-out recipe, never trust the caller-supplied target list.
    require(actual == expected, 'plan identity or target coverage mismatch')
    return 'SAME_RUN_PLAN_VERIFIED_NO_BUILD_AUTHORITY'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--channel', required=True, choices=plan.CALLERS)
    p.add_argument('--mode', required=True, choices=('dry-run','draft'))
    p.add_argument('--preflight', action='store_true')
    p.add_argument('--receipt', type=Path)
    p.add_argument('--resolved', type=Path)
    a = p.parse_args()
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    if a.preflight:
        request(a.channel,a.mode,event)
        print('DRF execution request verified (no build authority)')
    else:
        print(verify(a.channel,a.mode,event,a.receipt,a.resolved))


if __name__ == '__main__':
    main()
