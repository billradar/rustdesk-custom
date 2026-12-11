"""Explicit, same-repository Stack CI routing; no release or per-parent approval.

Only the registered linear stack is eligible. API ambiguity, stale events and
missing ancestry are errors, never evidence for skipping validation.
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
BRANCHES = (
    'refactor/cif-unified-dryrun',
    'stack/cif-release-completion',
    'stack/cif-evidence-admission',
    'stack/cif-retire-validation',
    'stack/cif-bfp-linux',
    'stack/cif-tip-ci',
    'stack/cif-branch-ci',
)
EDGES = set(zip(BRANCHES, ('main', *BRANCHES[:-1])))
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
            require(response.status == 202, 'cancellation not accepted')
            return None
        return json.load(response)


def snapshot(rows, event, env, ancestor):
    """Return a canonical current chain only for an explicitly registered PR."""
    if env.get('GITHUB_EVENT_NAME') != 'pull_request' or env.get('GITHUB_HEAD_REF') not in BRANCHES:
        return None
    pr = event.get('pull_request', {})
    head = pr.get('head', {}); base = pr.get('base', {})
    # Forks are never eligible for deferral or cancellation.
    if head.get('repo', {}).get('full_name') != REPO:
        return None
    require(env.get('GITHUB_REPOSITORY') == REPO and base.get('repo', {}).get('full_name') == REPO,
            'foreign repository')
    n = event.get('number'); require(type(n) is int and n > 0, 'invalid PR number')
    require(env.get('GITHUB_REF') == f'refs/pull/{n}/merge' and
            env.get('GITHUB_HEAD_REF') == head.get('ref') and env.get('GITHUB_BASE_REF') == base.get('ref'),
            'event ref mismatch')
    require((head.get('ref'), base.get('ref')) in EDGES, 'unregistered edge')
    require(isinstance(rows, list), 'invalid PR response')
    chain = []
    seen = set()
    for i, branch in enumerate(BRANCHES):
        found = [r for r in rows if r.get('head', {}).get('ref') == branch
                 and (r.get('head', {}).get('repo') or {}).get('full_name') == REPO]
        require(len(found) <= 1, 'ambiguous open PR')
        if not found:
            # No later registered branch may remain open across a gap.
            require(not any((r.get('head', {}).get('repo') or {}).get('full_name') == REPO and
                            r.get('head', {}).get('ref') in BRANCHES[i+1:] for r in rows), 'broken stack')
            break
        r = found[0]; h = r['head']; b = r['base']; number = r.get('number')
        expected = 'main' if i == 0 else BRANCHES[i-1]
        require(r.get('state') == 'open' and type(number) is int and number > 0 and number not in seen
                and b.get('repo', {}).get('full_name') == REPO and b.get('ref') == expected
                and oid(h.get('sha')) and oid(b.get('sha')),
                'invalid open stack edge')
        if chain:
            require(b['sha'] == chain[-1]['head_sha'], 'parent moved')
        # The caller checks *all* actual Git ancestry (not just base.ref names).
        require(ancestor(b['sha'], h['sha']), 'stack branch does not include parent')
        seen.add(number)
        chain.append(dict(number=number, head_ref=branch, head_sha=h['sha'], base_ref=expected, base_sha=b['sha']))
    current = next((r for r in chain if r['number'] == n), None)
    require(current is not None and current['head_sha'] == head.get('sha') and current['base_sha'] == base.get('sha'),
            'stale event or missing current PR')
    require(current['head_ref'] == head['ref'] and current['base_ref'] == base['ref'], 'event edge mismatch')
    # Refuse cancellation/deferral for ready PRs: this mode is a draft integration stack.
    require(all(r.get('draft') is True for r in rows if r.get('number') in seen), 'stack must remain draft')
    role = 'tip' if current == chain[-1] else 'deferred'
    return dict(schema='cif-stack-v1', repository=REPO, role=role,
                root_sha=chain[0]['base_sha'], current=current, tip=chain[-1], chain=chain)


def fetch_rows():
    rows=[]
    for branch in BRANCHES:
        result=api('/pulls?'+urlencode({'state':'open','head':'billradar:'+branch,'per_page':100}))
        require(isinstance(result,list) and len(result)<100, 'incomplete pull request inventory')
        rows.extend(result)
    return rows


def ancestor(base, head):
    return subprocess.run(['git','merge-base','--is-ancestor',base,head],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def live(env=os.environ):
    if env.get('GITHUB_EVENT_NAME')!='pull_request' or env.get('GITHUB_HEAD_REF') not in BRANCHES:
        return None
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    if (event.get('pull_request',{}).get('head',{}).get('repo') or {}).get('full_name')!=REPO:
        return None
    rows=fetch_rows()
    # Checkout fetch-depth:0 does not necessarily fetch future child objects on
    # a deferred PR. Fetch only the reviewed, literal refs without credentials.
    # Public repository; do not evaluate remote-supplied commands.
    for r in rows:
        h=r.get('head',{}); b=r.get('base',{})
        if h.get('ref') in BRANCHES and (h.get('repo') or {}).get('full_name')==REPO:
            require(oid(h.get('sha')) and oid(b.get('sha')), 'invalid object identity')
            for sha in (h['sha'],b['sha']):
                if subprocess.run(['git','cat-file','-e',sha+'^{commit}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
                    subprocess.run(['git','fetch','--no-tags','https://github.com/'+REPO+'.git',sha],check=True,stdout=subprocess.DEVNULL)
    result=snapshot(rows,event,env,ancestor)
    if result:
        parents=subprocess.check_output(['git','show','-s','--format=%P',env['GITHUB_SHA']],text=True).split()
        require(parents==[result['current']['base_sha'],result['current']['head_sha']], 'checkout is not exact PR merge')
    return result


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
