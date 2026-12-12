"""CGS v1: GitHub owns the lease; this trusted controller only coalesces stale CI.

No locks are acquired on a runner, no PR code is checked out by the observer,
no CD or exact-ref runs are cancelled, and no evidence is reused.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

REPO = 'billradar/rustdesk-custom'
GROUP = 'rustdesk-custom-global-v1'
CONTROL_GROUP = 'cgs-controller-v1'
ACTIVE = ('requested', 'queued', 'pending', 'waiting', 'in_progress')
CI_PATH = '.github/workflows/ci.yml'
MAIN_PATH = '.github/workflows/upstream-main-compatibility.yml'
LATEST_PATHS = (CI_PATH, MAIN_PATH)
EVENTS = frozenset(('pull_request', 'push', 'schedule', 'workflow_dispatch'))
LOCK_BLOCK = f'concurrency:\n  group: {GROUP}\n  queue: max\n  cancel-in-progress: false\n'
RECOVERY_PATHS = frozenset((CI_PATH, '.github/workflows/tag.yml', '.github/workflows/nightly.yml', '.github/workflows/dry-run-manual.yml'))

class Refused(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refused('CGS: ' + reason)


def positive(value):
    return type(value) is int and value > 0


def sha(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{40}', value)) and value != '0'*40


def repo_name(row, key):
    data = row.get(key)
    return data.get('full_name') if isinstance(data, dict) else None


def workflow_path(row):
    value = row.get('path')
    return value.split('@', 1)[0] if isinstance(value, str) else None


def scope(row):
    """Exact API identities; do not interpret dispatch text as an instruction."""
    if not isinstance(row, dict) or repo_name(row, 'repository') != REPO:
        return None
    path = workflow_path(row)
    if path not in LATEST_PATHS or row.get('event') not in EVENTS:
        return None
    if not all(positive(row.get(k)) for k in ('id', 'workflow_id', 'run_number', 'run_attempt')) or not sha(row.get('head_sha')):
        return None
    head, branch = repo_name(row, 'head_repository'), row.get('head_branch')
    if not isinstance(head, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', head):
        return None
    if not isinstance(branch, str) or not branch or len(branch) > 1024 or any(ord(c) < 32 for c in branch):
        return None
    if row['event'] != 'pull_request' and head != REPO:
        return None
    if path == CI_PATH:
        # Existing run-name is exactly this for branch CI. Exact-ref and router
        # runs have a different title and must never be superseded here.
        if row.get('display_title') != 'CIF branch ' + branch:
            return None
    else:
        # Only main route requests on the trusted branch are replaceable. A
        # manually dispatched different branch remains queued, not cancelled.
        if head != REPO or branch != 'main' or row['event'] not in ('schedule', 'workflow_dispatch'):
            return None
    return (path, row['workflow_id'], head, branch)


def identity(row):
    return (scope(row), row.get('id'), row.get('run_number'), row.get('run_attempt'), row.get('head_sha'))


def candidates(rows):
    """One latest active request per scope; older replay cannot supersede it."""
    by_id = {}
    for row in rows:
        if scope(row) is None or row.get('status') not in ACTIVE:
            continue
        rid = row['id']
        if rid in by_id:
            require(identity(row) == identity(by_id[rid]), 'run inventory changed during pagination')
        by_id[rid] = row
    groups = {}
    for row in by_id.values():
        groups.setdefault(scope(row), []).append(row)
    result = []
    for key, group in sorted(groups.items()):
        require(len({r['run_number'] for r in group}) == len(group), 'ambiguous run ordering')
        group.sort(key=lambda r: r['run_number'], reverse=True)
        result.extend((old, group[0]) for old in group[1:])
    return result


def still_superseded(old, newest, before_old, before_new):
    return (scope(old) is not None and scope(old) == scope(newest)
            and identity(old) == identity(before_old) and identity(newest) == identity(before_new)
            and old.get('status') in ACTIVE and newest.get('status') in ACTIVE
            and old['id'] != newest['id'] and old['run_number'] < newest['run_number'])


def active_rows(get, path):
    """Read complete bounded inventories before any cancellation is attempted."""
    require(path in LATEST_PATHS, 'unknown latest-wins workflow')
    file = path.rsplit('/', 1)[1]
    definition = get('/actions/workflows/' + file)
    require(definition.get('path') == path and positive(definition.get('id')), 'workflow identity drift')
    result = []
    for status in ACTIVE:
        collected = []
        expected = None
        for page in range(1, 11):
            reply = get('/actions/workflows/' + file + '/runs?' + urlencode(dict(status=status, per_page=100, page=page)))
            batch = reply.get('workflow_runs')
            total = reply.get('total_count')
            require(isinstance(batch, list) and type(total) is int and 0 <= total <= 1000 and len(batch) <= 100,
                    'incomplete active run inventory')
            if expected is None:
                expected = total
            require(total == expected, 'run inventory changed during pagination')
            for row in batch:
                require(isinstance(row, dict) and positive(row.get('id')) and row.get('workflow_id') == definition['id']
                        and workflow_path(row) == path and repo_name(row, 'repository') == REPO,
                        'foreign workflow run inventory')
            collected.extend(batch)
            if len(collected) >= total or len(batch) < 100:
                break
        require(len(collected) == expected and len({r['id'] for r in collected}) == expected,
                'incomplete or duplicate active run page')
        result.extend(collected)
    return result


def reconcile(get, cancel):
    rows = [r for path in LATEST_PATHS for r in active_rows(get, path)]
    pairs = candidates(rows)
    report = dict(schema='cgs-reconciliation-v1', accepted=[], skipped=[], result='PASS')
    for old, newest in pairs:
        old_id, new_id = old['id'], newest['id']
        # All reads are from GitHub; no artifact or branch script is executed.
        fresh_new = get(f'/actions/runs/{new_id}')
        fresh_old = get(f'/actions/runs/{old_id}')
        if not still_superseded(fresh_old, fresh_new, old, newest):
            report['skipped'].append(old_id)
            continue
        try:
            cancel(old_id)
        except HTTPError as exc:
            if exc.code == 409 and get(f'/actions/runs/{old_id}').get('status') == 'completed':
                report['skipped'].append(old_id)
                continue
            # No retry on an ambiguous or rejected mutation response.
            raise
        report['accepted'].append(dict(run_id=old_id, superseded_by=new_id, attempt=old['run_attempt']))
    return report


def require_queued_revision(run, get):
    """For trusted recovery only: refuse replay of pre-CGS workflow revisions.

    For a PR this is intentionally conservative: the head itself must contain
    the lease, even if a synthetic merge might contain it from main.
    """
    path = workflow_path(run)
    require(path in RECOVERY_PATHS and repo_name(run, 'repository') == REPO
            and repo_name(run, 'head_repository') == REPO and sha(run.get('head_sha')),
            'untrusted recovery revision')
    row = get('/contents/' + quote(path, safe='/') + '?' + urlencode({'ref': run['head_sha']}))
    require(row.get('type') == 'file' and row.get('path') == path and row.get('encoding') == 'base64'
            and sha(row.get('sha')) and isinstance(row.get('content'), str) and len(row['content']) <= 1024*1024,
            'missing exact queued workflow definition')
    try:
        raw = base64.b64decode(''.join(row['content'].split()), validate=True)
        text = raw.decode('utf-8').replace('\r\n', '\n')
    except (ValueError, UnicodeError) as exc:
        raise Refused('CGS: invalid workflow contents') from exc
    actual = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
    require(actual == row['sha'], 'workflow blob digest mismatch')
    require(text.count('\n' + LOCK_BLOCK) == 1 and len(re.findall(r'^concurrency:', text, re.M)) == 1,
            'legacy workflow lacks global queue; request a fresh current revision')
    return True


def api(path, method='GET'):
    require(path.startswith('/') and not path.startswith('//'), 'invalid API path')
    token = os.environ.get('CGS_TOKEN')
    require(bool(token), 'missing trusted controller token')
    req = Request('https://api.github.com/repos/' + REPO + path, method=method,
                  headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                           'User-Agent': 'rustdesk-custom-cgs', 'X-GitHub-Api-Version': '2022-11-28'})
    with urlopen(req, timeout=45) as response:
        if method == 'POST':
            require(response.status == 202, 'cancel request not accepted')
            return None
        raw = response.read(8*1024*1024 + 1)
        require(len(raw) <= 8*1024*1024, 'oversized API response')
        return json.loads(raw)


def context(env):
    require(env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_REPOSITORY') == REPO
            and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_WORKFLOW_REF') == REPO+'/.github/workflows/cgs-control.yml@refs/heads/main'
            and env.get('GITHUB_EVENT_NAME') in ('workflow_run', 'schedule', 'workflow_dispatch')
            and sha(env.get('GITHUB_SHA')), 'trusted default-branch control context required')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    context(os.environ)
    import subprocess
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == os.environ['GITHUB_SHA'], 'controller checkout drift')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = reconcile(api, lambda rid: api(f'/actions/runs/{rid}/cancel', 'POST'))
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
