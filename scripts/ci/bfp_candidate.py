"""Inspect the exact current compiler-pilot candidate without executing candidate code.

Run from a reviewed controller checkout. Git objects and Actions receipts are
data only. This command never dispatches, creates an execution plan, or grants
release/measurement authority.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
import re
import subprocess
from urllib.parse import urlencode
import zipfile

from scripts.ci import branch_ci, stack_ci
from scripts.ci.dryrun_evidence import sha256
from scripts.ci.planner import digest, enabled_targets

REPO = stack_ci.REPO
REPO_ID = 1399548376
CIF = '.github/workflows/ci.yml'
LIMIT = branch_ci.LIMIT
MAX_GATE_AGE = timedelta(days=7)
REQUEST_KEYS = {'pr', 'cif_run', 'head', 'base', 'merge', 'source', 'recipe_digest'}


def require(condition, message):
    if not condition:
        raise ValueError('BFP_CANDIDATE: ' + message)


def repo_identity(value):
    return ((value or {}).get('full_name'), (value or {}).get('id')) == (REPO, REPO_ID)


def git(*args):
    return subprocess.check_output(
        ['git', '--no-replace-objects', *args], timeout=25, stderr=subprocess.DEVNULL)


def git_file(commit, path):
    """Read one bounded regular blob from the pinned Git object, not the checkout."""
    require(stack_ci.oid(commit) and isinstance(path, str)
            and re.fullmatch(r'[a-zA-Z0-9._/-]+', path)
            and str(PurePosixPath(path)) == path and not path.startswith('/')
            and '..' not in PurePosixPath(path).parts, 'unsafe candidate object path')
    entry = git('ls-tree', '-z', commit, '--', path)
    match = re.fullmatch(rb'100(?:644|755) blob ([0-9a-f]{40})\t' + re.escape(path.encode()) + rb'\x00', entry)
    require(match, 'missing or unsafe candidate blob')
    oid = match[1].decode()
    require(0 < int(git('cat-file', '-s', oid)) <= LIMIT, 'candidate blob exceeds bound')
    return git('cat-file', 'blob', oid)


def related(left, right):
    p = subprocess.run(['git', '--no-replace-objects', 'merge-base', '--is-ancestor', left, right],
                       timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(p.returncode in (0, 1), 'candidate ancestry not available')
    return p.returncode == 0


def parents(commit):
    return git('show', '-s', '--format=%P', commit).decode().split()


def request_fields(request):
    require(set(request) == REQUEST_KEYS and type(request.get('pr')) is int and request['pr'] >= 0
            and type(request.get('cif_run')) is int and request['cif_run'] > 0
            and all(stack_ci.oid(request.get(k)) for k in ('head', 'base', 'merge', 'source'))
            and sha256(request.get('recipe_digest')), 'explicit exact source/recipe/PR/run identity required')


def topology(request, get, inventory, ancestor, read_parents):
    main = get('/branches/main')
    root = main.get('commit', {}).get('sha')
    require(main.get('name') == 'main' and main.get('protected') is True
            and stack_ci.oid(root), 'current protected main required')
    n = request['pr']
    if n == 0:
        require(request['head'] == request['base'] == request['merge'] == root,
                'trusted main moved or candidate is not main')
        return root, 'main', None

    pr = get(f'/pulls/{n}')
    require(pr.get('number') == n and pr.get('state') == 'open' and pr.get('draft') is True
            and pr.get('mergeable') is True
            and all(repo_identity(pr[side]['repo']) for side in ('head', 'base'))
            and pr['head']['sha'] == request['head'] and pr['base']['sha'] == request['base']
            and pr.get('merge_commit_sha') == request['merge'], 'PR moved, forked or is not a mergeable same-repository draft')
    env = dict(GITHUB_EVENT_NAME='pull_request', GITHUB_REPOSITORY=REPO,
               GITHUB_HEAD_REF=pr['head']['ref'], GITHUB_BASE_REF=pr['base']['ref'],
               GITHUB_REF=f'refs/pull/{n}/merge')
    stack = stack_ci.snapshot(inventory(), {'number': n, 'pull_request': pr}, env, ancestor)
    require(stack and stack['role'] == 'tip' and stack['current'] == stack['tip']
            and stack['root_sha'] == root and read_parents(request['merge']) == [request['base'], request['head']],
            'not the exact last edge of a current linear draft stack')
    return root, pr['head']['ref'], stack


def latest_run(request, branch, stack, get, now):
    workflow = get('/actions/workflows/ci.yml')
    wid = workflow.get('id')
    require(type(wid) is int and wid > 0 and workflow.get('path') == CIF
            and workflow.get('state') == 'active', 'canonical CIF workflow unavailable')
    listing = get(f'/actions/workflows/{wid}/runs?' + urlencode({'branch': branch, 'per_page': 100}))
    rows = listing.get('workflow_runs', [])
    require(isinstance(rows, list) and 0 < len(rows) <= 100
            and all(type(r.get('run_number')) is int for r in rows)
            and len({r['run_number'] for r in rows}) == len(rows), 'ambiguous CIF branch inventory')
    latest = max(rows, key=lambda r: r['run_number'])
    rid = request['cif_run']
    run = get(f'/actions/runs/{rid}')
    require(run.get('id') == latest.get('id') == rid and run.get('run_number') == latest['run_number']
            and run.get('head_sha') == latest.get('head_sha') == request['head']
            and run.get('run_attempt') == latest.get('run_attempt') == 1
            and all(repo_identity(run.get(k)) for k in ('repository', 'head_repository'))
            and run.get('status') == 'completed' and run.get('conclusion') == 'success'
            and run.get('head_branch') == branch and run.get('workflow_id') == wid
            and run.get('path', '').split('@')[0] == CIF, 'expected newest exact successful first-attempt CIF run')
    updated = datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00'))
    require(timedelta(0) <= now - updated <= MAX_GATE_AGE, 'CIF gate older than seven days or clock mismatch')
    if stack:
        pr = stack['tip']
        links = run.get('pull_requests')
        require(run.get('event') == 'pull_request' and isinstance(links, list) and len(links) == 1
                and links[0].get('number') == pr['number']
                and all((links[0][k].get('repo') or {}).get('id') == REPO_ID
                        and links[0][k].get('ref') == pr[k + '_ref']
                        and links[0][k].get('sha') == pr[k + '_sha'] for k in ('head','base')),
                'CIF is not linked to the exact current PR edge')
    else:
        require(run.get('event') in ('push', 'workflow_dispatch', 'schedule'),
                'expected a current main CIF run')
    return run


def drf_receipt(run, get, download):
    rid = run['id']
    name = f'drf-ci-evidence-{rid}-attempt-1'
    p = get(f'/actions/runs/{rid}/artifacts?' + urlencode({'per_page': 100, 'name': name}))
    rows = p.get('artifacts')
    require(isinstance(rows, list) and p.get('total_count') == len(rows) == 1,
            'DRF receipt missing or ambiguous')
    a = rows[0]
    origin = a.get('workflow_run') or {}
    require(a.get('name') == name and a.get('expired') is False
            and type(a.get('id')) is int and a['id'] > 0
            and type(a.get('size_in_bytes')) is int and 0 < a['size_in_bytes'] <= LIMIT
            and origin.get('id') == rid and origin.get('head_sha') == run['head_sha']
            and origin.get('head_branch') == run['head_branch']
            and origin.get('repository_id') == origin.get('head_repository_id') == REPO_ID,
            'DRF receipt origin mismatch')
    blob = download(a['id'])
    require(len(blob) == a['size_in_bytes'] and a.get('digest') == 'sha256:' + hashlib.sha256(blob).hexdigest(),
            'DRF archive digest mismatch')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        files = z.infolist()
        require(len(files) == 1 and files[0].filename == 'drf-ci-evidence.json'
                and 0 < files[0].file_size <= LIMIT, 'unexpected DRF receipt archive')
        return json.loads(z.read(files[0]))


def check_evidence(request, run, stack, get, download, read_file):
    def scoped_get(path):
        result = get(path)
        for item in result.get('artifacts', []):
            origin = item.get('workflow_run') or {}
            require(origin.get('repository_id') == origin.get('head_repository_id') == REPO_ID,
                    'CIF artifact repository identity mismatch')
        return result

    plan = branch_ci.prior_plan(run, scoped_get, download)
    gate = branch_ci.read_receipt(run, 'gate', scoped_get, download)
    proof = drf_receipt(run, get, download)
    commit, rid = request['merge'], run['id']
    validation = json.loads(read_file(commit, 'metadata/ci/validation-policy.json'))
    policy = json.loads(read_file(commit, 'metadata/ci/dryrun-policy.json'))
    require(policy.get('schema') == 'drf-policy-v1' and policy.get('reuse_scope') == 'same-run-only'
            and all(policy.get(k) is False for k in ('cross_run_reuse', 'release_reuse', 'release_eligible')),
            'invalid CI-only recipe policy')
    matrix = json.loads(read_file(commit, 'metadata/platform/matrix.json'))
    rows = enabled_targets(matrix)
    ids = sorted(row['id'] for row in rows)
    require(len(ids) == 15 and validation['full_required_targets'] == 13
            and validation['full_supplemental_targets'] == 2, 'noncanonical target set')
    source = validation['native_source']
    require(plan.get('level') == 'L3' and plan.get('validation_mode') == 'FULL'
            and plan.get('custom_sha') == commit and plan.get('stack') == stack
            and plan.get('targets') == rows and plan.get('matrix_digest') == digest(matrix)
            and plan.get('policy_digest') == digest(validation)
            and plan.get('native_source') == source and source.get('sha') == request['source']
            and not any(k in plan for k in ('purpose', 'entry_kind', 'bfp_trial')),
            'not the exact L3 CIF plan')
    require(gate.get('schema') == 'cif-gate-v1' and gate.get('result') == 'PASS'
            and gate.get('run_attempt') == 1 and gate.get('level') == 'L3'
            and gate.get('validation_mode') == 'FULL' and gate.get('custom_sha') == commit
            and gate.get('stack') == stack and gate.get('plan_digest') == plan['plan_digest']
            and gate.get('target_ids') == ids and gate.get('branch_ci') == plan.get('branch_ci')
            and digest(proof) == gate.get('drf_evidence_digest'), 'not the exact successful L3 CIF gate')
    identity = proof['identity']
    require(proof.get('schema') == 'drf-ci-evidence-v1' and proof.get('run_id') == rid
            and proof.get('run_attempt') == 1 and proof.get('result') == 'PASS'
            and proof.get('target_ids') == ids and set(proof.get('completions', {})) == set(ids)
            and all(sha256(c.get('sha256')) and c.get('run_attempt') == 1 for c in proof['completions'].values())
            and all(proof.get(k) is False for k in ('release_eligible', 'cross_run_reusable', 'production_reusable'))
            and proof.get('identity_digest') == digest(identity), 'invalid native evidence')
    require(identity.get('schema') == 'drf-configured-identity-v1' and identity.get('mode') == 'full'
            and identity.get('entry_kind') == 'cif' and identity.get('release_eligible') is False
            and identity.get('upstream_repository') == 'rustdesk/rustdesk'
            and identity.get('custom_sha') == commit and identity.get('upstream_sha') == request['source']
            and identity.get('upstream_version') == source['version']
            and identity.get('patchset') == source['patchset'] == 'v4'
            and identity.get('cif_plan_digest') == plan['plan_digest']
            and identity.get('policy_digest') == digest(policy)
            and set(identity['targets']) == set(ids)
            and all(all(identity['targets'][row['id']].get(k) == row[k] for k in ('platform','arch','variant','runner'))
                    for row in rows), 'native/configured identity mismatch')
    paths = policy['recipe_files']
    require(isinstance(paths, list) and 0 < len(paths) <= 100
            and len(set(paths)) == len(paths), 'invalid bounded recipe inventory')
    recipe = digest({path: hashlib.sha256(read_file(commit, path).replace(b'\r\n', b'\n')).hexdigest()
                     for path in paths})
    require(request['recipe_digest'] == identity.get('recipe_digest') == recipe, 'recipe digest mismatch')
    j = get(f'/actions/runs/{rid}/attempts/1/jobs?per_page=100')
    jobs = j.get('jobs', [])
    gates = [q for q in jobs if q.get('name') == 'CIF Required Gate']
    require(j.get('total_count') == len(jobs) and len(gates) == 1
            and gates[0].get('run_id') == rid and gates[0].get('run_attempt') == 1
            and gates[0].get('status') == 'completed' and gates[0].get('conclusion') == 'success',
            'CIF Required Gate did not pass')
    return dict(plan_digest=plan['plan_digest'], configured_identity_digest=proof['identity_digest'],
                drf_evidence_digest=gate['drf_evidence_digest'])


def resolve(request, get, inventory, download, *, ancestor=related, read_parents=parents, read_file=git_file,
            clock=lambda: datetime.now(timezone.utc)):
    request_fields(request)
    live = lambda: topology(request, get, inventory, ancestor, read_parents)
    root, branch, stack = live()
    run = latest_run(request, branch, stack, get, clock())
    evidence = check_evidence(request, run, stack, get, download, read_file)
    require(live() == (root, branch, stack)
            and latest_run(request, branch, stack, get, clock()) == run, 'candidate changed during resolution')
    return dict(schema='bfp-pilot-candidate-v1', repository=REPO, root_sha=root, branch=branch, stack=stack,
                **request, **evidence, cif_attempt=1, execution_authorized=False,
                release_eligible=False, cross_run_reusable=False, production_reusable=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pr', type=int, required=True, help='PR number, or 0 for protected main')
    p.add_argument('--cif-run', type=int, required=True)
    for flag in ('head', 'base', 'merge', 'source', 'recipe-digest'):
        p.add_argument('--' + flag, required=True)
    request = vars(p.parse_args())
    result = resolve(request, branch_ci.get, stack_ci.fetch_rows,
                     lambda aid: branch_ci.gh(f'repos/{REPO}/actions/artifacts/{aid}/zip'))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
