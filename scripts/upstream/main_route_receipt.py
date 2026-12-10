"""Main Route decision and immutable dry-run plan; no dispatch or release grant."""
import hashlib
import json
import os
from pathlib import Path
import re

from scripts.upstream import patchsets


def require(ok, message):
    if not ok:
        raise ValueError('MAIN_ROUTE_RECEIPT: ' + message)


def route_context(env):
    require(env.get('GITHUB_REPOSITORY') == 'billradar/rustdesk-custom',
            'unexpected custom repository')
    ref = env.get('GITHUB_REF', '')
    require(ref.startswith('refs/heads/') and
            env.get('GITHUB_WORKFLOW_REF') ==
            'billradar/rustdesk-custom/.github/workflows/upstream-main-compatibility.yml@' + ref,
            'unexpected workflow identity')
    require(env.get('GITHUB_EVENT_NAME') in ('schedule', 'workflow_dispatch'),
            'unexpected workflow event')
    sha = env.get('UPSTREAM_SHA', '')
    custom_sha = env.get('GITHUB_SHA', '')
    require(all(re.fullmatch(r'[0-9a-f]{40}', s) for s in (sha, custom_sha)),
            'invalid immutable source identity')
    branch = env.get('UPSTREAM_BRANCH', '')
    require(branch and not any(c.isspace() for c in branch),
            'missing or invalid upstream branch')
    run, attempt = (env.get(k, '') for k in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT'))
    require(all(re.fullmatch(r'[1-9][0-9]*', s) for s in (run, attempt)),
            'invalid workflow run or attempt')
    return {
        'upstream_repository': 'rustdesk/rustdesk',
        'upstream_branch': branch,
        'upstream_sha': sha,
        'custom_repository_sha': custom_sha,
        'custom_ref': ref,
        'workflow_run_id': run,
        'workflow_run_attempt': attempt,
    }


def receipt(env):
    context = route_context(env)
    require(env.get('COMPATIBILITY_RESULT') == 'success',
            'compatibility did not succeed')
    sha = context['upstream_sha']
    signature = env.get('BUILD_SIGNATURE', '')
    require(re.fullmatch(r'[0-9a-f]{64}', signature), 'invalid build signature')
    version = env.get('UPSTREAM_VERSION', '')
    selected = env.get('SELECTED_PATCHSET', '')
    profile = patchsets.require_selection(version, selected, channel='ci', source_sha=sha)
    meta = patchsets.verify(selected)
    return {
        'schema': 'main-route-compatibility-v1',
        **context,
        'upstream_version': version,
        'patchset': selected,
        'patch_revision': meta['revision'],
        'patch_hashes': meta['hashes'],
        'patch_profile': profile,
        'build_signature': signature,
        'compatibility_result': 'PASS',
        'nightly_build_admitted': False,
        'release_eligible': False,
    }


def plan_digest(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def build_plan(env):
    """Decide in Main Route, before any build is dispatched.

    A ready plan is dry-run-only. Until the worker migration is complete it
    deliberately has no execution, signing or release authority.
    """
    context = route_context(env)
    data = dict(schema='main-route-compatibility-v1', **context,
                compatibility_result=env.get('COMPATIBILITY_RESULT', ''),
                interface_review_result=env.get('INTERFACE_REVIEW_RESULT', ''),
                decision='BLOCKED', nightly_build_admitted=False,
                release_eligible=False, dispatch_enabled=False)
    if env.get('COMPATIBILITY_RESULT') != 'success':
        return dict(data, reason='COMPATIBILITY_NOT_PASSED')
    data.update(receipt(env))
    if env.get('INTERFACE_REVIEW_RESULT') != 'success':
        return dict(data, reason='INTERFACE_REVIEW_NOT_PASSED')
    if env.get('REVIEW_NEEDED') != 'false':
        return dict(data, reason='INTERFACE_REVIEW_REQUIRED')
    # A plan is bound to protected main; other branches retain diagnostic
    # receipts only. No user-supplied upstream ref is accepted.
    if context['custom_ref'] != 'refs/heads/main':
        return dict(data, reason='NON_MAIN_DIAGNOSTIC_ONLY')

    from scripts.release import nightly, qualification
    try:
        generation = nightly.require_reviewed_wayland_generation(context['upstream_sha'])
        separate = generation == 'LEGACY'
        targets = qualification.plan('nightly')['selected']
        matrix = sorted(({
            'id': t['id'], 'runner': t['runner'], 'required': t['required']
        } for t in targets), key=lambda t: t['id'])
        require(matrix, 'empty build matrix')
        payload = {
            'schema': 'main-route-build-plan-v1',
            'upstream_repository': context['upstream_repository'],
            'upstream_branch': context['upstream_branch'],
            'upstream_sha': context['upstream_sha'],
            'upstream_version': data['upstream_version'],
            'custom_repository_sha': context['custom_repository_sha'],
            'patchset': data['patchset'],
            'patch_revision': data['patch_revision'],
            'patch_hashes': data['patch_hashes'],
            'build_signature': data['build_signature'],
            'wayland_generation': generation,
            'separate_wayland': separate,
            'wayland_policy_sha256': nightly.wayland_policy_hash(separate),
            'targets': matrix,
            'release_mode': 'dry-run',
        }
    except ValueError as exc:
        return dict(data, reason='BUILD_POLICY_REVIEW_REQUIRED', detail=str(exc))
    plan_id = plan_digest(payload)
    return dict(data, decision='DRY_RUN_PLAN_READY', reason='COMPATIBILITY_AND_POLICY_PASS',
                plan_id=plan_id, build_plan=payload)


def main():
    data = build_plan(os.environ)
    path = Path('.work/main-route-compatibility.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
