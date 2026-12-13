"""Use GitHub's successful, same-revision Nightly job as the proof index."""
import hashlib
import json
import os
from pathlib import Path
import re

from scripts.upstream.patchsets import patchset_for_version, verify
from scripts.upstream.resolve import api

REPO = 'billradar/rustdesk-custom'
PATH = '.github/workflows/nightly.yml'


def identity(sha, version, revision):
    from scripts.release.qualification import plan
    if not all(re.fullmatch('[0-9a-f]{40}', v) for v in (sha, revision)):
        raise ValueError('Invalid proof revision')
    patch = patchset_for_version(version, 'nightly', source_sha=sha)
    targets = plan('nightly')['selected']
    if targets != plan('stable')['selected']:
        raise ValueError('Nightly and Stable target matrices differ')
    # The exact coordinator commit also pins worker scripts and toolchain config.
    body = dict(schema=1, upstream_sha=sha, version=version, revision=revision,
                patchset=patch, hashes=verify(patch)['hashes'], targets=targets)
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def trusted(run, revision):
    return (run.get('path') == PATH and run.get('event') == 'workflow_dispatch'
            and run.get('head_branch') == 'main' and run.get('head_sha') == revision
            and all((run.get(k) or {}).get('full_name') == REPO for k in ('repository','head_repository'))
            and type(run.get('id')) is int and run['id'] > 0
            and type(run.get('run_attempt')) is int and run['run_attempt'] > 0)


def proven(run, revision, digest):
    if not trusted(run, revision) or run.get('status') != 'completed' or run.get('conclusion') != 'success':
        return False
    prefix = f"repos/{REPO}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs"
    for page in range(1, 11):
        rows = api(f'{prefix}?per_page=100&page={page}')['jobs']
        if any(j.get('run_id') == run['id'] and j.get('head_sha') == revision
               and j.get('run_attempt') == run['run_attempt'] and j.get('status') == 'completed'
               and j.get('conclusion') == 'success' and j.get('name') == 'Compatibility ' + digest
               for j in rows):
            return True
        if len(rows) < 100:
            return False
    raise ValueError('Nightly proof job index truncated')


def history(revision):
    for page in range(1, 11):
        rows = api(f'repos/{REPO}/actions/workflows/nightly.yml/runs?branch=main&event=workflow_dispatch'
                   f'&head_sha={revision}&per_page=100&page={page}')['workflow_runs']
        yield from (r for r in rows if trusted(r, revision))
        if len(rows) < 100:
            return
    raise ValueError('Nightly proof history truncated')


def emit():
    data = json.loads(Path('.work/nightly-discovery.json').read_text())
    if data.get('source_kind') not in ('upstream-head','stable-probe') or data.get('dedup_state'):
        return
    key = identity(data['upstream_sha'], data['upstream_version'], os.environ['GITHUB_SHA'])
    with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
        print('digest=' + key, file=out)


if __name__ == '__main__':
    emit()
