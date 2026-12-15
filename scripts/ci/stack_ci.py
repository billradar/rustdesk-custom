"""Discover linear same-repository draft stacks from live PR dependencies.

No persistent registry or selector is needed. Ambiguity or stale ancestry
never grants deferral, cancellation or release authority.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import subprocess
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from pathlib import Path

REPO = 'billradar/rustdesk-custom'
ACTIVE = {'queued', 'in_progress', 'pending', 'waiting', 'requested'}
SHA = re.compile(r'[0-9a-f]{40}')


def require(ok, message):
    if not ok:
        raise ValueError('STACK_CI: ' + message)


def oid(s):
    return isinstance(s, str) and SHA.fullmatch(s) and s != '0'*40


def api(path, method='GET'):
    # Fixed API origin; do not log credentials or raw response bodies.
    token = os.environ['CIF_STACK_TOKEN']
    require(bool(token), 'missing API token')
    req = Request('https://api.github.com/repos/'+REPO+path, method=method,
                  headers={'Authorization':'Bearer '+token, 'Accept':'application/vnd.github+json',
                           'X-GitHub-Api-Version':'2022-11-28'})
    with urlopen(req, timeout=25) as response:
        if method == 'POST':
            require(response.status == (201 if path.endswith('/rerun') else 202), 'Actions request not accepted')
            return None
        return json.load(response)


def same_repo(pr):
    return all((pr.get(side, {}).get('repo') or {}).get('full_name') == REPO
               for side in ('head', 'base'))


def draft_event(env, event):
    pr = event.get('pull_request', {})
    return (env.get('GITHUB_EVENT_NAME') == 'pull_request'
            and env.get('GITHUB_REPOSITORY') == REPO
            and same_repo(pr) and pr.get('draft') is True)


def snapshot(rows, event, env, ancestor):
    """Derive the connected linear component, never join unrelated main PRs."""
    if not draft_event(env, event):
        return None
    pr = event['pull_request']; head = pr['head']; base = pr['base']
    n = event.get('number')
    require(type(n) is int and n > 0, 'invalid PR number')
    require(env.get('GITHUB_REF') == f'refs/pull/{n}/merge' and
            env.get('GITHUB_HEAD_REF') == head.get('ref') and env.get('GITHUB_BASE_REF') == base.get('ref'),
            'event ref mismatch')
    require(isinstance(rows, list), 'invalid PR response')
    local = [r for r in rows if same_repo(r)]
    current = [r for r in local if r.get('number') == n]
    require(len(current) == 1, 'missing or ambiguous current PR')
    current = current[0]
    require(current.get('state') == 'open' and current.get('draft') is True and
            all(current[side].get(k) == pr[side].get(k) for side in ('head','base') for k in ('ref','sha')),
            'stale event')
    # Walk up to the root through explicit open PR base/head relationships.
    # A draft targeting another long-lived branch without a parent PR is not a stack.
    def parents(row):
        return [r for r in local if r['head']['ref'] == row['base']['ref']]
    def children(row):
        return [r for r in local if r['base']['ref'] == row['head']['ref']]
    root = current; seen = set()
    while root['base']['ref'] != 'main':
        require(root['number'] not in seen, 'cyclic stack')
        seen.add(root['number'])
        candidates = parents(root)
        require(len(candidates) <= 1, 'ambiguous parent PR')
        if not candidates:
            require(root is current and not children(current), 'stack root missing; retarget/reconcile')
            return None
        root = candidates[0]
    if root is current and not children(root):
        return None
    # Traverse only this component. Sibling stacks rooted at main are independent.
    chain = []; seen = set(); row = root
    while True:
        h = row['head']; b = row['base']; number = row.get('number')
        require(row.get('state') == 'open' and row.get('draft') is True and
                type(number) is int and number > 0 and number not in seen and
                isinstance(h.get('ref'), str) and h['ref'] not in ('', 'main') and
                oid(h.get('sha')) and oid(b.get('sha')), 'invalid or non-draft stack edge')
        require(sum(r['head']['ref'] == h['ref'] for r in local) == 1, 'ambiguous head PR')
        if chain:
            require(b['ref'] == chain[-1]['head_ref'] and b['sha'] == chain[-1]['head_sha'], 'parent moved')
        require(ancestor(b['sha'], h['sha']), 'stack branch does not include parent')
        seen.add(number)
        chain.append(dict(number=number, head_ref=h['ref'], head_sha=h['sha'], base_ref=b['ref'], base_sha=b['sha']))
        kids = children(row)
        require(len(kids) <= 1, 'branching stack; independent validation required')
        if not kids:
            break
        row = kids[0]
    entry = next((r for r in chain if r['number'] == n), None)
    require(entry is not None and len(chain) > 1, 'current PR not in stack')
    return dict(schema='cif-stack-v1', repository=REPO, role='tip' if entry == chain[-1] else 'deferred',
                root_sha=chain[0]['base_sha'], current=entry, tip=chain[-1], chain=chain)


def fetch_rows(get=None):
    get = api if get is None else get
    rows = []
    for page in range(1, 11):
        result = get('/pulls?'+urlencode({'state':'open','per_page':100,'page':page,'sort':'created','direction':'asc'}))
        require(isinstance(result,list) and len(result)<=100, 'invalid pull request inventory')
        rows.extend(result)
        if len(result)<100:
            require(len({r.get('number') for r in rows}) == len(rows), 'unstable pull request inventory')
            return rows
    raise ValueError('STACK_CI: bounded PR inventory incomplete')


def ancestor(base, head):
    # Only validated immutable SHA values from the relevant component are fetched.
    # Public repository; no token is passed to git, and no remote content is executed.
    for sha in (base, head):
        require(oid(sha), 'invalid object identity')
        if subprocess.run(['git','cat-file','-e',sha+'^{commit}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
            subprocess.run(['git','fetch','--no-tags','https://github.com/'+REPO+'.git',sha],check=True,stdout=subprocess.DEVNULL)
    return subprocess.run(['git','merge-base','--is-ancestor',base,head],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def live(env=os.environ):
    if env.get('GITHUB_EVENT_NAME') != 'pull_request':
        return None
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    if not draft_event(env, event):
        return None
    result = snapshot(fetch_rows(), event, env, ancestor)
    if result:
        parents = subprocess.check_output(['git','show','-s','--format=%P',env['GITHUB_SHA']],text=True).split()
        require(parents == [result['current']['base_sha'],result['current']['head_sha']], 'checkout is not exact PR merge')
    return result


def require_native_stack(plan, env, event):
    """Native entry only: validate the classifier's exact cumulative snapshot.

    Individual workers use the isolated caller context; the native DAG cannot
    start on an arbitrary non-main draft without a verified stack plan.
    The final CIF gate separately reconstructs live topology.
    """
    if env.get('GITHUB_EVENT_NAME') != 'pull_request':
        require('stack' not in plan, 'unexpected native stack plan')
        return
    pr=event['pull_request']; stack=plan.get('stack')
    if stack is None:
        require(pr['base']['ref']=='main', 'non-main native entry requires stack tip plan')
        return
    require(draft_event(env,event) and stack.get('schema')=='cif-stack-v1'
            and stack.get('repository')==REPO and stack.get('role')=='tip'
            and plan.get('validation_mode')=='FULL' and plan.get('level')=='L3', 'invalid native stack mode')
    chain=stack.get('chain')
    require(isinstance(chain,list) and len(chain)>1 and stack.get('tip')==stack.get('current')==chain[-1], 'invalid native chain')
    entry=chain[-1]
    require(entry==dict(number=event['number'],head_ref=pr['head']['ref'],head_sha=pr['head']['sha'],
                        base_ref=pr['base']['ref'],base_sha=pr['base']['sha'])
            and chain[0]['base_ref']=='main' and stack.get('root_sha')==chain[0]['base_sha'], 'native stack event mismatch')
    seen=set()
    for i,r in enumerate(chain):
        require(type(r['number']) is int and r['number']>0 and r['number'] not in seen
                and oid(r['base_sha']) and oid(r['head_sha']), 'invalid native chain identity')
        seen.add(r['number'])
        if i:
            require(r['base_ref']==chain[i-1]['head_ref'] and r['base_sha']==chain[i-1]['head_sha'], 'invalid native chain edge')


def verify_native_checkout(stack, custom_sha):
    require(oid(custom_sha), 'invalid native merge SHA')
    for r in stack['chain']:
        require(ancestor(r['base_sha'],r['head_sha']), 'native stack ancestry mismatch')
    parents=subprocess.check_output(['git','show','-s','--format=%P',custom_sha],text=True).split()
    require(parents==[stack['current']['base_sha'],stack['current']['head_sha']], 'native checkout is not exact tip merge')


def cancellable(run, entry):
    """Only exact ancestor PR CI, never main/push/CD/manual/another SHA."""
    links = run.get('pull_requests') or []
    exact = [p for p in links if p.get('number')==entry['number']
             and p.get('head', {}).get('sha')==entry['head_sha']
             and p.get('head', {}).get('ref')==entry['head_ref']
             and p.get('base', {}).get('sha')==entry['base_sha']
             and p.get('base', {}).get('ref')==entry['base_ref']]
    return (len(exact)==1 and type(run.get('id')) is int and run['id']>0
            and run.get('event')=='pull_request' and run.get('path','').split('@')[0]=='.github/workflows/ci.yml'
            and (run.get('repository') or {}).get('full_name')==REPO
            and (run.get('head_repository') or {}).get('full_name')==REPO
            and run.get('head_branch')==entry['head_ref'] and run.get('head_sha')==entry['head_sha']
            and run.get('status') in ACTIVE)


def cancel_ancestors(s, get=api, refresh=None):
    require(s is not None and s['role']=='tip', 'only the current stack tip may cancel ancestors')
    accepted=[]
    for entry in s['chain'][:-1]:
        rows=get('/actions/workflows/ci.yml/runs?'+urlencode({'branch':entry['head_ref'],'event':'pull_request','per_page':100}))
        require(isinstance(rows.get('workflow_runs'),list) and len(rows['workflow_runs'])<100, 'incomplete run inventory')
        for candidate in rows['workflow_runs']:
            if not cancellable(candidate,entry):continue
            rid=candidate['id']
            # Re-read the run immediately before the cancellation request.
            fresh=get('/actions/runs/'+str(rid))
            if not cancellable(fresh,entry):continue
            require(fresh['id']==rid, 'run ID changed')
            if refresh is not None:
                require(refresh()==s, 'stack changed before cancellation')
            try:
                get('/actions/runs/'+str(rid)+'/cancel','POST')
                accepted.append(rid)
            except HTTPError as exc:
                if exc.code!=409:raise
                # 409 may be a completion race; do not count a cancellation.
                require(get('/actions/runs/'+str(rid)).get('status')=='completed', 'cancel conflict')
    return accepted


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=['cancel']);a=parser.parse_args()
    s=live()
    if not s or s['role']!='tip':
        print('No current stack tip; no ancestor cancellation.');return
    # Never cancel predecessors unless the tip has its own active exact PR CI.
    import time
    for _ in range(6):
        runs=api('/actions/workflows/ci.yml/runs?'+urlencode({'branch':s['tip']['head_ref'],'event':'pull_request','per_page':100}))
        if any(cancellable(r,s['tip']) for r in runs['workflow_runs']): break
        time.sleep(5)
    else:
        raise ValueError('STACK_CI: no active exact tip CI')
    # Revalidate chain before issuing cancellation requests.
    require(live()==s, 'stack changed before cancellation')
    print(json.dumps({'stack_tip':s['tip'],'cancel_requests_accepted':cancel_ancestors(s,refresh=live)},sort_keys=True))

if __name__=='__main__':main()
