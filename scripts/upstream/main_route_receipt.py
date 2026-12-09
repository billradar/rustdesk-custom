"""Diagnostic Main Route handoff. A receipt is not a build or release grant."""
import json
import os
from pathlib import Path
import re

from scripts.upstream import patchsets


def require(ok, message):
    if not ok:
        raise ValueError('MAIN_ROUTE_RECEIPT: ' + message)


def receipt(env):
    require(env.get('GITHUB_REPOSITORY') == 'billradar/rustdesk-custom',
            'unexpected custom repository')
    ref = env.get('GITHUB_REF', '')
    require(ref.startswith('refs/heads/') and
            env.get('GITHUB_WORKFLOW_REF') ==
            'billradar/rustdesk-custom/.github/workflows/upstream-main-compatibility.yml@' + ref,
            'unexpected workflow identity')
    require(env.get('GITHUB_EVENT_NAME') in ('schedule', 'workflow_dispatch'),
            'unexpected workflow event')
    require(env.get('COMPATIBILITY_RESULT') == 'success',
            'compatibility did not succeed')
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
    signature = env.get('BUILD_SIGNATURE', '')
    require(re.fullmatch(r'[0-9a-f]{64}', signature), 'invalid build signature')
    version = env.get('UPSTREAM_VERSION', '')
    selected = env.get('SELECTED_PATCHSET', '')
    profile = patchsets.require_selection(version, selected, channel='ci', source_sha=sha)
    meta = patchsets.verify(selected)
    return {
        'schema': 'main-route-compatibility-v1',
        'upstream_repository': 'rustdesk/rustdesk',
        'upstream_branch': branch,
        'upstream_sha': sha,
        'upstream_version': version,
        'custom_repository_sha': custom_sha,
        'custom_ref': ref,
        'workflow_run_id': run,
        'workflow_run_attempt': attempt,
        'patchset': selected,
        'patch_revision': meta['revision'],
        'patch_hashes': meta['hashes'],
        'patch_profile': profile,
        'build_signature': signature,
        'compatibility_result': 'PASS',
        'nightly_build_admitted': False,
        'release_eligible': False,
    }


def main():
    data = receipt(os.environ)
    path = Path('.work/main-route-compatibility.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
