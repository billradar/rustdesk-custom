"""Branch-local latest-wins CI scheduling; unfinished FULL debt never downgrades.

CGS reconciles superseded requests independently of the global queue. Read
same-workflow plan artifacts (including cancelled runs), not just active status.
Unknown history is FULL, not permission to skip checks. This is scheduling
metadata, not evidence of successful builds or release qualification.
"""
from __future__ import annotations
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlencode, quote
import zipfile

from scripts.ci.planner import digest
from scripts.ci.stack_ci import REPO, oid

LIMIT = 1024 * 1024
EVENTS = {'pull_request', 'push', 'schedule', 'workflow_dispatch'}
WORKFLOW = '.github/workflows/ci.yml'
EXACT_TITLE = 'CIF exact-upstream compatibility'


class StaleRun(ValueError):
    """An older workflow run must not validate in place of its successor."""


def require(ok, message):
    if not ok:
        raise ValueError('BRANCH_CI: ' + message)


def scope(env, event):
    kind = env.get('GITHUB_EVENT_NAME')
    if kind not in EVENTS:
        return None
    inputs = event.get('inputs') or {}
    # Exact-upstream compatibility is a different source identity, not a
    # NORMAL/FULL request for the reviewed branch source.
    if kind == 'workflow_dispatch' and (inputs.get('upstream_ref') or
            inputs.get('automation_source') == 'upstream-stable-router'):
        return None
    if kind == 'pull_request':
        h = event['pull_request']['head']
        return {'repository': h['repo']['full_name'], 'branch': h['ref'], 'head_sha': h['sha']}
    ref = env['GITHUB_REF']
    require(ref.startswith('refs/heads/'), 'branch ref required')
    return {'repository': env['GITHUB_REPOSITORY'], 'branch': ref.removeprefix('refs/heads/'),
            'head_sha': env['GITHUB_SHA']}


def matches(run, identity):
    return (run.get('path', '').split('@')[0] == WORKFLOW
            and (run.get('repository') or {}).get('full_name') == REPO
            and (run.get('head_repository') or {}).get('full_name') == identity['repository']
            and run.get('head_branch') == identity['branch']
            and run.get('event') in EVENTS
            and not (run.get('event') == 'workflow_dispatch' and run.get('display_title') == EXACT_TITLE))


def read_receipt(run, kind, get, download):
    """Bounded exact-attempt artifact read, no extraction or execution."""
    rid, attempt = run['id'], run['run_attempt']
    require(type(rid) is int and rid > 0 and type(attempt) is int and attempt > 0, 'invalid prior run identity')
    name = f'cif-{kind}-{rid}-attempt-{attempt}'
    result = get(f'/actions/runs/{rid}/artifacts?per_page=100&'+urlencode({'name':name}))
    rows = result['artifacts']
    require(isinstance(rows,list) and len(rows)<100 and result.get('total_count')==len(rows), 'incomplete artifact inventory')
    found = [r for r in rows if r.get('name') == name]
    require(len(found)==1, 'missing or ambiguous prior receipt')
    a = found[0]; origin = a.get('workflow_run') or {}
    require(a.get('expired') is False and type(a.get('id')) is int and a['id']>0
            and origin.get('id')==rid and origin.get('head_sha')==run['head_sha']
            and origin.get('head_branch')==run['head_branch']
            and type(a.get('size_in_bytes')) is int and 0<a['size_in_bytes']<=LIMIT,
            'prior artifact identity mismatch')
    blob=download(a['id'])
    require(len(blob)==a['size_in_bytes'] and a.get('digest')=='sha256:'+hashlib.sha256(blob).hexdigest(), 'prior archive digest mismatch')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        files=z.infolist()
        require(len(files)==1 and files[0].filename==f'cif-{kind}.json' and 0<files[0].file_size<=LIMIT, 'unexpected receipt contents')
        value=json.loads(z.read(files[0]))
    require(isinstance(value,dict) and value.get('run_id')==rid and value.get('release_eligible') is False, 'prior receipt identity mismatch')
    return value


def prior_plan(run, get, download):
    p=read_receipt(run,'plan',get,download)
    modes={'L0':'NORMAL','L1':'NORMAL','L2':'NORMAL','L3':'FULL','DEFERRED':'NONE'}
    require(p.get('schema')=='cif-plan-v1' and modes.get(p.get('level'))==p.get('validation_mode')
            and p.get('event')==run['event'] and oid(p.get('custom_sha'))
            and p.get('planning_attempt')==run['run_attempt']
            and p.get('plan_digest')==digest({k:v for k,v in p.items() if k!='plan_digest'}), 'prior plan mismatch')
    if run['event']!='pull_request':
        require(p['custom_sha']==run['head_sha'], 'prior branch checkout mismatch')
    return p


def completed_before(run, p, current, get, download):
    if (run.get('status')!='completed' or run.get('conclusion')!='success'
            or not isinstance(run.get('updated_at'),str) or run['updated_at']>=current['created_at']):
        return False
    # A prior green workflow (e.g. deferred or exact-ref) is not a clearing
    # boundary. Require a verified branch-local gate for this scheduling policy.
    b=p.get('branch_ci') or {}
    if (b.get('schema')!='cif-branch-v1' or b.get('repository')!=(run.get('head_repository') or {}).get('full_name')
            or b.get('branch')!=run['head_branch'] or b.get('head_sha')!=run['head_sha']
            or p.get('validation_mode') not in ('NORMAL','FULL')):
        return False
    g=read_receipt(run,'gate',get,download)
    return (g.get('schema')=='cif-gate-v1' and g.get('result')=='PASS'
            and g.get('run_attempt')==run['run_attempt'] and g.get('custom_sha')==p['custom_sha']
            and g.get('plan_digest')==p['plan_digest'] and g.get('validation_mode')==p['validation_mode']
            and g.get('branch_ci')==b)


def history(identity, current, rows, get, download):
    """Return FULL debt or the union of outstanding NORMAL paths.

    A cancelled attempt with no readable plan may have been FULL. Older
    unfinished requests cannot disappear merely because a newer request queued.
    """
    out=dict(schema='cif-branch-v1',**identity,inherit_full=False,pending_paths=[],predecessors=[],reason='NO_UNFINISHED_FULL')
    paths=set()
    try:
        require(matches(current,identity) and current.get('head_sha')==identity['head_sha']
                and type(current.get('run_number')) is int and isinstance(current.get('created_at'),str), 'current run mismatch')
        require(isinstance(rows,list), 'missing run history')
        previous=sorted((r for r in rows if matches(r,identity) and r.get('id')!=current['id']),
                        key=lambda r:r['run_number'],reverse=True)
        for r in previous:
            # Rerunning an old workflow is not a new branch change. Do not
            # manufacture a green stale receipt when a newer run exists.
            require(type(r['run_number']) is int, 'invalid prior run number')
            if r['run_number'] >= current['run_number']:
                raise StaleRun('BRANCH_CI: newer branch CI exists')
            p=prior_plan(r,get,download)
            if completed_before(r,p,current,get,download):
                break
            if p['validation_mode']=='NONE':
                continue
            out['predecessors'].append({'run_id':r['id'],'attempt':r['run_attempt'],'mode':p['validation_mode']})
            if p['validation_mode']=='FULL':
                out.update(inherit_full=True,reason='UNFINISHED_FULL');return out
            require(isinstance(p.get('paths'),list) and all(isinstance(x,str) for x in p['paths']), 'unknown pending changes')
            paths.update(p['paths'])
        else:
            require(len(rows)<100, 'bounded history incomplete')
        out['pending_paths']=sorted(paths)
        return out
    except StaleRun:
        raise
    except (KeyError,TypeError,ValueError,AttributeError,OSError,subprocess.SubprocessError,zipfile.BadZipFile):
        out.update(inherit_full=True,reason='UNKNOWN_HISTORY',pending_paths=[])
        return out


def gh(*args):
    # Use the read-only job token; no credential is written into artifacts.
    env=dict(os.environ,GH_TOKEN=os.environ['CIF_STACK_TOKEN'])
    return subprocess.check_output(['gh','api',*args],env=env,timeout=60,stderr=subprocess.DEVNULL)


def get(path):
    return json.loads(gh('repos/'+REPO+path))


def live(env=os.environ):
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    identity=scope(env,event)
    if identity is None:return None
    require(env['GITHUB_REPOSITORY']==REPO and oid(identity['head_sha']), 'invalid current branch identity')
    try:
        current=get('/actions/runs/'+env['GITHUB_RUN_ID'])
        rows=get('/actions/workflows/ci.yml/runs?'+urlencode({'branch':identity['branch'],'per_page':100}))['workflow_runs']
        return history(identity,current,rows,get,lambda aid:gh(f'repos/{REPO}/actions/artifacts/{aid}/zip'))
    except StaleRun:
        raise
    except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError):
        return dict(schema='cif-branch-v1',**identity,inherit_full=True,pending_paths=[],predecessors=[],reason='UNKNOWN_HISTORY')


def verify_current(b, env=os.environ, *, stack=None):
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    identity=scope(env,event)
    if stack is not None or identity is None:
        require(b is None, 'unexpected branch scheduling identity')
        return
    require(isinstance(b,dict) and b.get('schema')=='cif-branch-v1' and all(b.get(k)==v for k,v in identity.items()), 'branch plan identity changed')
    # PR gate validates the exact merge source, never a newer head/base.
    if env['GITHUB_EVENT_NAME']=='pull_request':
        pr=get('/pulls/'+str(event['number']))
        require(pr['state']=='open' and pr['head']['sha']==identity['head_sha']
                and pr['head']['ref']==identity['branch'] and pr['head']['repo']['full_name']==identity['repository']
                and pr['base']['sha']==event['pull_request']['base']['sha'], 'stale PR snapshot')
    else:
        ref=get('/git/ref/heads/'+quote(identity['branch'],safe='/'))
        require(ref['object']['sha']==identity['head_sha'], 'stale branch snapshot')

    current=get('/actions/runs/'+env['GITHUB_RUN_ID'])
    require(matches(current,identity) and current.get('head_sha')==identity['head_sha']
            and type(current.get('run_number')) is int, 'current run mismatch')
    rows=get('/actions/workflows/ci.yml/runs?'+urlencode({'branch':identity['branch'],'per_page':100}))['workflow_runs']
    require(isinstance(rows,list), 'missing run history')
    if any(matches(r,identity) and r.get('id')!=current['id'] and r['run_number']>=current['run_number'] for r in rows):
        raise StaleRun('BRANCH_CI: newer branch CI exists')
