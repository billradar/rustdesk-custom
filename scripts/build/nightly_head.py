"""Use the live recipe for Nightly and proof-verified Stable builds only."""
import json
import os
from pathlib import Path
import re


def active(sha=None, *, env=None):
    e = os.environ if env is None else env
    if env is None and e.get('BUILD_CHANNEL') == 'stable' and e.get('FORMAL_VALIDATION') != 'true':
        from scripts.release.compat_proof import dispatch_proof
        expected = e.get('UPSTREAM_EXPECTED_SHA','')
        return bool(expected and sha in (None,expected) and dispatch_proof(expected))
    ref = e.get('GITHUB_REF')
    repo = e.get('GITHUB_REPOSITORY')
    if (e.get('BUILD_CHANNEL') != 'nightly' or e.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or ref not in ('refs/heads/main', 'refs/heads/development')
            or not repo or e.get('GITHUB_WORKFLOW_REF') != f'{repo}/.github/workflows/nightly.yml@{ref}'
            or e.get('FORMAL_VALIDATION') == 'true'):
        return False
    expected = e.get('UPSTREAM_EXPECTED_SHA', '')
    if not re.fullmatch('[0-9a-f]{40}', expected) or (sha is not None and sha != expected):
        return False
    event = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text(encoding='utf-8-sig'))
    inputs = event['inputs']
    return (inputs.get('release_mode') in ('draft', 'dry-run')
            and (ref == 'refs/heads/main' or inputs['release_mode'] == 'dry-run')
            and not any(inputs.get(k) for k in ('formal_source_sha','main_route_plan','official_run_id'))
            and inputs.get('expected_sha') in (None,'',expected))


def unified(sha):
    return active(sha) and (os.environ.get('BUILD_CHANNEL') == 'stable' or os.environ.get('NIGHTLY_UNIFIED') == 'true' or os.environ.get('INCLUDE_WAYLAND') == 'false')


def validate_tools(profile):
    # Values cross GITHUB_OUTPUT and downstream shell boundaries.
    for key in ('rust', 'flutter', 'bridge_rust', 'bridge_flutter', 'llvm', 'frb', 'cargo_expand'):
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}(?:-[A-Za-z0-9.]+)?', profile[key]):
            raise ValueError('Invalid upstream tool version: ' + key)
    for key in ('helper_commit', 'vcpkg'):
        if not re.fullmatch('[0-9a-f]{40}', profile[key]):
            raise ValueError('Invalid upstream tool commit: ' + key)
