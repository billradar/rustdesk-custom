"""Resolve verified upstream compatibility by immutable run selector."""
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




def recorded_proof(record):
    """Read the canonical field or the immutable legacy lock/manifest field."""
    token = record.get('compatibility_proof', '')
    legacy = record.get('nightly_proof', '')
    if token and legacy and token != legacy:
        raise ValueError('Conflicting compatibility proof fields')
    return token or legacy


def dispatch_proof(sha=None):
    """Read the immutable selector checked in tag.yml resolve before any worker.
    No worker can choose a different ref or inherit this from a PR or dry-run.
    """
    e = os.environ
    if (e.get('GITHUB_WORKFLOW_REF') != f'{REPO}/.github/workflows/tag.yml@refs/heads/main'
            or e.get('GITHUB_REF') != 'refs/heads/main' or e.get('GITHUB_REPOSITORY') != REPO
            or e.get('GITHUB_EVENT_NAME') != 'workflow_dispatch' or not e.get('GITHUB_EVENT_PATH')):
        return ''
    inputs = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text(encoding='utf-8-sig'))['inputs']
    token = recorded_proof(inputs)
    if not token:
        return ''
    if (not re.fullmatch('[1-9][0-9]*:[1-9][0-9]*:[a-f0-9]{40}',token)
            or inputs.get('release_mode') != 'draft' or inputs.get('formal_source_sha')
            or not re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+',inputs.get('upstream_ref',''))):
        raise ValueError('Invalid Stable compatibility selector')
    return token if sha is None or token.endswith(':'+str(sha)) else ''


def verify_dispatch(data):
    token = dispatch_proof()
    if not token:
        raise ValueError('Missing trusted Stable proof selector')
    run_id, attempt, sha = token.split(':')
    revision = os.environ['GITHUB_SHA']
    from scripts.release.stable_tag import commit_of
    if commit_of('rustdesk/rustdesk',api('repos/rustdesk/rustdesk/git/ref/tags/'+data['upstream_tag'])) != sha:
        raise ValueError('Stable proof must match the official tag')
    verify_record(token,data['upstream_sha'],data['version'],revision)
    return token


def verify_record(token,sha,version,revision):
    if not re.fullmatch(r'[1-9][0-9]*:[1-9][0-9]*:[a-f0-9]{40}',str(token)):
        raise ValueError('Invalid proof token')
    run_id, attempt, source = token.split(':')
    run = api(f'repos/{REPO}/actions/runs/{run_id}')
    if sha != source or run.get('id') != int(run_id) or run.get('run_attempt') != int(attempt):
        raise ValueError('Stable compatibility proof mismatch')
    # Proof kind is determined by the trusted Actions path and mode, not the field name.
    from scripts.release import stable_dryrun_proof as stable
    if run.get('path') in (stable.PATH, stable.MANUAL) or (
            run.get('path') == PATH and stable.is_eligible(run)):
        try:
            stable.verify(run, sha, version, revision)
            return
        except stable.UNAVAILABLE:
            if run.get('path') != PATH:
                raise
            # Preserve the existing independently verified Nightly job proof.
    if not proven(run, revision, identity(sha,version,revision)):
        raise ValueError('Stable compatibility proof mismatch')


def find_or_probe(data, *, candidate=None):
    from scripts.release.router_retry_policy import decide
    import subprocess
    sha, revision = data['upstream_sha'], os.environ['GITHUB_SHA']
    digest = identity(sha, data['version'], revision)
    label = 'Stable probe ' + sha + (' candidate '+candidate if candidate else '')
    probes = []
    for run in history(revision):
        if proven(run, revision, digest):
            return f"{run['id']}:{run['run_attempt']}:{sha}"
        if run.get('display_title','').startswith('Nightly '+label+' / dry-run / '):
            probes.append(run)
        if run.get('status') != 'completed' and ('upstream='+sha[:8]+' / ' in run.get('display_title','')
                or run.get('display_title','').startswith('Nightly latest / ')):
            print('Waiting for an in-flight Nightly build')
            return None
    if not probes and sha == os.environ.get('COORDINATED_HEAD'):
        # Parallel routers may observe the same commit before the other dispatch
        # becomes visible. Give Nightly one poll before scheduling a second build.
        rid = int(os.environ['GITHUB_RUN_ID'])
        rows = api(f'repos/{REPO}/actions/workflows/upstream-main-compatibility.yml/runs?branch=main&head_sha={revision}&per_page=10')['workflow_runs']
        older = next((r for r in rows if r['id'] < rid and r.get('status') == 'completed'),None)
        if not older:
            print('Waiting for the first coordinated Nightly run')
            return None
        previous = api(f"repos/{REPO}/actions/runs/{older['id']}/artifacts?per_page=100")['artifacts']
        snapshots = [a['name'] for a in previous if a['name'].startswith('upstream-history-')]
        if snapshots and not any(name.endswith('-'+sha) for name in snapshots):
            print('New upstream HEAD, waiting for the coordinated Nightly run')
            return None
    state = decide(probes)
    if state == 'RETRY':
        subprocess.run(['gh','workflow','run','nightly.yml','--repo',REPO,'--ref','main',
                        '-f','release_mode=dry-run','-f','stable_probe='+data['upstream_tag'],
                        '-f','expected_sha='+sha, *(['-f','candidate_pin='+candidate] if candidate else [])],check=True)
    print('Stable compatibility probe:',state,sha)
    return None


if __name__ == '__main__':
    emit()
