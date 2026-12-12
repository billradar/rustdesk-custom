"""Restore a surviving draft tip after an unmerged child is closed.

Only exact, current PR events may be replayed. No source mutation, production
workflow, obsolete run, or child's acceptance evidence is used.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.error import HTTPError
from scripts.ci import stack_ci as s


def entry(pr):
    return dict(number=pr['number'], head_ref=pr['head']['ref'], head_sha=pr['head']['sha'],
                base_ref=pr['base']['ref'], base_sha=pr['base']['sha'])


def closed_leaf(event, env, rows, get, ancestor):
    """Return exact closed-child and surviving-parent identities or no action."""
    if (event.get('action') != 'closed' or not s.draft_event(env, event)
            or event['pull_request'].get('merged') is not False):
        return None
    original = event['pull_request']
    n = event.get('number')
    s.require(type(n) is int and n > 0 and original.get('number') == n, 'invalid closed PR number')
    child = get('/pulls/'+str(n))
    # A delayed close event must not affect a reopened or subsequently changed PR.
    if (not s.same_repo(child) or child.get('state') != 'closed' or child.get('merged') is not False
            or child.get('draft') is not True or entry(child) != entry(original)
            or not child.get('closed_at') or child['closed_at'] != original.get('closed_at')):
        return None
    local = [r for r in rows if s.same_repo(r) and r.get('state') == 'open']
    if any(r['base']['ref'] == child['head']['ref'] for r in local):
        return None  # Closing an interior edge is not a safe promotion.
    parents = [r for r in local if r['head']['ref'] == child['base']['ref']]
    s.require(len(parents) <= 1, 'ambiguous surviving parent')
    if not parents:
        return None
    parent = parents[0]
    if parent.get('draft') is not True or parent['head']['sha'] != child['base']['sha']:
        return None  # Changed parent requires a fresh event, never replay old identity.
    if any(r['base']['ref'] == parent['head']['ref'] for r in local):
        return None  # Another open child still owns validation (or graph is ambiguous).
    for r in (child, parent):
        s.require(s.oid(r['head']['sha']) and s.oid(r['base']['sha']), 'invalid lifecycle object identity')
        s.require(ancestor(r['base']['sha'], r['head']['sha']), 'lifecycle ancestry mismatch')
    # Reconstruct the remaining component using the parent's own PR identity.
    pe = dict(number=parent['number'], pull_request=parent)
    penv = dict(GITHUB_EVENT_NAME='pull_request', GITHUB_REPOSITORY=s.REPO,
                GITHUB_REF=f"refs/pull/{parent['number']}/merge", GITHUB_HEAD_REF=parent['head']['ref'],
                GITHUB_BASE_REF=parent['base']['ref'])
    snap = s.snapshot(rows, pe, penv, ancestor)
    if snap is None:
        s.require(parent['base']['ref'] == 'main', 'surviving parent is not rooted at main')
    else:
        s.require(snap['role'] == 'tip', 'surviving parent is not current tip')
    return dict(child=entry(child), parent=entry(parent), closed_at=child['closed_at'], stack=snap)


def exact_run(run, target):
    # Reuse the same tight identity check, independent of lifecycle status.
    return s.cancellable(dict(run, status='queued'), target)


def runs(branch, get):
    response = get('/actions/workflows/ci.yml/runs?'+urlencode({'branch':branch,'per_page':100}))
    rows = response['workflow_runs']
    s.require(isinstance(rows,list) and len(rows)<100 and response.get('total_count',len(rows))==len(rows),
              'incomplete lifecycle run inventory')
    return rows


def latest_parent(state, get):
    from scripts.ci.branch_ci import matches
    parent = state['parent']
    identity = dict(repository=s.REPO, branch=parent['head_ref'], head_sha=parent['head_sha'])
    rows = [r for r in runs(parent['head_ref'],get) if matches(r,identity)]
    s.require(rows and all(type(r.get('run_number')) is int for r in rows), 'no current parent CI; request fresh PR validation')
    latest = max(rows,key=lambda r:r['run_number'])
    s.require(exact_run(latest,parent), 'latest parent CI is not exact PR snapshot; request fresh PR validation')
    return latest


def restore(state, refresh, get=s.api, sleep=time.sleep, *, replay_guard=None):
    """Cancel only the closed leaf and replay the latest exact parent PR event.

    Refresh before each mutation. A duplicate close event does not replay a run
    that already started after closure. Active older parent runs are cancelled
    only after verifying they are the latest exact snapshot.
    """
    if state is None:
        return {'result':'NO_ELIGIBLE_PARENT'}
    def current():
        s.require(refresh()==state, 'stack changed during restoration')
        return latest_parent(state,get)
    parent = current()
    rid = parent['id']
    # Keep any exact parent run created/started since the close; it can already
    # evaluate the current graph. An old in-flight run might have deferred.
    def after_close(run):
        return any(isinstance(run.get(k),str) and run[k]>state['closed_at']
                   for k in ('created_at','run_started_at'))
    if not after_close(parent):
        if replay_guard is not None:
            replay_guard(parent)
        if parent['status'] in s.ACTIVE:
            fresh = current()
            s.require(fresh['id']==rid and fresh['run_attempt']==parent['run_attempt'], 'parent run changed')
            if not after_close(fresh) and fresh['status'] in s.ACTIVE:
                try:
                    get(f'/actions/runs/{rid}/cancel','POST')
                except HTTPError as exc:
                    if exc.code!=409:raise
                for _ in range(12):
                    sleep(5)
                    fresh=current()
                    s.require(fresh['id']==rid and fresh['run_attempt']==parent['run_attempt'], 'parent run changed')
                    if fresh['status']=='completed':break
                else:
                    raise ValueError('STACK_CI: parent cancellation not complete; request fresh validation')
            parent=fresh
        fresh=current()
        s.require(fresh['id']==rid and fresh['run_attempt']==parent['run_attempt'], 'parent run changed')
        if not after_close(fresh):
            s.require(fresh['status']=='completed', 'parent run not terminal')
            # Re-run ALL jobs so classify is evaluated against the new graph.
            if replay_guard is not None:
                replay_guard(fresh)
            get(f'/actions/runs/{rid}/rerun','POST')
            result='PARENT_RERUN_ACCEPTED'
        else:
            result='PARENT_ALREADY_REVALIDATING'
    else:
        result='PARENT_ALREADY_REVALIDATING'
    # Only the exact closed child's PR CI is obsolete. Do not touch arbitrary
    # branches or workflows. Cancel after parent validation is scheduled.
    cancelled=[]
    for run in runs(state['child']['head_ref'],get):
        if not s.cancellable(run,state['child']):continue
        fresh=get('/actions/runs/'+str(run['id']))
        if not s.cancellable(fresh,state['child']):continue
        s.require(fresh['id']==run['id'] and refresh()==state,'closed leaf changed')
        try:
            get('/actions/runs/'+str(run['id'])+'/cancel','POST')
            cancelled.append(run['id'])
        except HTTPError as exc:
            if exc.code!=409:raise
            s.require(get('/actions/runs/'+str(run['id'])).get('status')=='completed','closed leaf cancel conflict')
    return dict(result=result,parent_run=rid,closed_child_cancel_requests=cancelled)


def restored_root(env, event, get=s.api, ancestor=s.ancestor):
    """A formerly deferred singleton root at the exact same head must execute FULL.

    An exact closed child is enough to force more validation, never to skip it.
    A missing/ambiguous history is conservatively FULL.
    """
    if not s.draft_event(env,event) or event['pull_request']['base']['ref']!='main':
        return False
    pr=event['pull_request']
    try:
        rows=get('/pulls?'+urlencode({'state':'closed','base':pr['head']['ref'],'per_page':100}))
        s.require(isinstance(rows,list) and len(rows)<100,'closed child inventory incomplete')
        return any(s.same_repo(r) and r.get('state')=='closed' and r.get('draft') is True
                   and r.get('merged_at') is None and r['base']['sha']==pr['head']['sha']
                   and s.oid(r['head']['sha']) and ancestor(r['base']['sha'],r['head']['sha']) for r in rows)
    except (OSError, ValueError, KeyError, TypeError):
        return True


def main():
    env=os.environ
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    def refresh():
        return closed_leaf(event,env,s.fetch_rows(),s.api,s.ancestor)
    from scripts.ci.global_scheduler import require_queued_revision
    print(json.dumps(restore(refresh(),refresh,replay_guard=lambda run: require_queued_revision(run,s.api)),sort_keys=True))


if __name__=='__main__':main()
