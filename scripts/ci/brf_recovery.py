"""Bounded same-run DRF recovery; branch CI is advisory (latest-wins).

The trusted default-branch observer never checks out a triggering PR, executes
artifacts, changes a release workflow, or treats a retry as build evidence.
Only a current main, isolated manual DRF may receive one job-specific retry per
completion (at most two additional attempts). All original gates still run.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, urlencode
import zipfile

from scripts.ci import branch_ci, dryrun_entry, stack_ci
from scripts.ci.native_scope import verify_plan
from scripts.ci.planner import digest
from scripts.ci.workflow import canonical_matrix, verify_identity
from scripts.upstream.patchsets import patch_hash

REPO = stack_ci.REPO
CI = '.github/workflows/ci.yml'
DRF = '.github/workflows/dry-run-manual.yml'
MAX_ATTEMPTS = 3
LIMIT = 1024 * 1024
PREFIX = {CI: 'native / ', DRF: 'Full 15-target native Dry-run (CI only) / '}
PLANNER = {CI: 'Classify repository change', DRF: 'Validate explicit native-only plan'}
AGGREGATES = {'Verify planned same-run base package reports (no release authority)',
              'Verify planned supplemental Windows ARM64 reports (no release authority)', 'native-gate'}


class Refused(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise Refused(code)


def positive(n):
    return type(n) is int and n > 0


def get_path(run):
    return run.get('path', '').split('@')[0]


def gh(path, *, post=False):
    args = ['gh', 'api'] + (['--method', 'POST'] if post else [])
    return subprocess.check_output(args + ['repos/' + REPO + path], timeout=90, stderr=subprocess.DEVNULL)


def get(path):
    return json.loads(gh(path))


def inventory(path, key, api):
    rows = []
    for page in range(1, 11):
        data = api(path + ('&' if '?' in path else '?') + urlencode({'per_page':100, 'page':page}))
        batch = data[key] if key else data
        require(isinstance(batch, list) and len(batch) <= 100, 'INCOMPLETE_INVENTORY')
        rows.extend(batch)
        if len(batch) < 100:
            require(key is None or data.get('total_count') == len(rows), 'INCOMPLETE_INVENTORY')
            if key:
                require(all(positive(r.get('id')) for r in rows) and len({r['id'] for r in rows}) == len(rows), 'DUPLICATE_OR_INVALID_ID')
            return rows
    raise Refused('INCOMPLETE_INVENTORY')


def trusted_event(incoming, run, mode):
    path = get_path(run)
    require(path in PREFIX and positive(run.get('id')) and positive(run.get('run_attempt'))
            and all(run.get(k) == incoming.get(k) for k in ('id','head_sha','head_branch','run_attempt','event'))
            and get_path(incoming) == path and run.get('status') == 'completed'
            and run.get('conclusion') == 'failure' and incoming.get('conclusion') == 'failure', 'STALE_OR_NOT_FAILED')
    require(all((run.get(k) or {}).get('full_name') == REPO for k in ('repository','head_repository'))
            and stack_ci.oid(run.get('head_sha')), 'UNTRUSTED_SOURCE')
    if path == DRF:
        require(run.get('event') == 'workflow_dispatch' and run.get('head_branch') == 'main', 'UNTRUSTED_DRF_ENTRY')
    else:
        require(mode == 'advice' and run.get('event') in branch_ci.EVENTS
                and run.get('display_title') != branch_ci.EXACT_TITLE, 'CIF_ADVICE_ONLY')
    return path


def latest_jobs(rows, run):
    jobs = {}; seen = set()
    for j in rows:
        require(j.get('run_id') == run['id'] and j.get('head_sha') == run['head_sha']
                and positive(j.get('id')) and positive(j.get('run_attempt')) and j['run_attempt'] <= run['run_attempt']
                and j.get('status') == 'completed' and isinstance(j.get('name'), str), 'INVALID_JOB_IDENTITY')
        key = (j['name'], j['run_attempt'])
        require(key not in seen, 'AMBIGUOUS_LOGICAL_JOB'); seen.add(key)
        if j['name'] not in jobs or j['run_attempt'] > jobs[j['name']]['run_attempt']:
            jobs[j['name']] = j
    return jobs


def now_utc():
    return datetime.now(timezone.utc)


def retained(rows, name, run, now, *, allow_missing=False):
    found = [a for a in rows if a.get('name') == name]
    if not found and allow_missing:
        return None
    require(len(found) == 1, 'MISSING_OR_AMBIGUOUS_ARTIFACT')
    a = found[0]; origin = a.get('workflow_run') or {}
    expiry = datetime.fromisoformat(a['expires_at'].replace('Z','+00:00'))
    require(positive(a.get('id')) and positive(a.get('size_in_bytes')) and a.get('expired') is False
            and expiry > now and origin.get('id') == run['id'] and origin.get('head_sha') == run['head_sha']
            and origin.get('head_branch') == run['head_branch']
            and re.fullmatch(r'sha256:[0-9a-f]{64}', a.get('digest') or ''), 'EXPIRED_OR_WRONG_ARTIFACT')
    return a


def read_plan(path, run, jobs, artifacts, download, now):
    planner = jobs.get(PLANNER[path], {})
    require(planner.get('conclusion') == 'success', 'NO_SUCCESSFUL_PLAN_JOB')
    attempt = planner['run_attempt']
    stem = 'drf-entry-plan' if path == DRF else 'cif-plan'
    a = retained(artifacts, f"{stem}-{run['id']}-attempt-{attempt}", run, now)
    require(a['size_in_bytes'] <= LIMIT, 'PLAN_TOO_LARGE')
    blob = download(a['id'])
    require(len(blob) == a['size_in_bytes'] and hashlib.sha256(blob).hexdigest() == a['digest'][7:], 'PLAN_ARCHIVE_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        files = z.infolist()
        require(len(files) == 1 and files[0].filename == stem+'.json' and 0 < files[0].file_size <= LIMIT, 'PLAN_ARCHIVE_CONTENTS')
        p = json.loads(z.read(files[0]))
    require(isinstance(p, dict) and p.get('planning_attempt') == attempt and p.get('event') == run['event'], 'PLAN_ATTEMPT_MISMATCH')
    return p


def current_source(path, run, p, api, observer_sha):
    branch = run['head_branch']; sha = run['head_sha']
    require(isinstance(branch,str) and branch and len(branch) <= 1024, 'INVALID_BRANCH')
    ref = api('/git/ref/heads/'+quote(branch,safe='/'))
    require(ref.get('ref') == 'refs/heads/'+branch and ref.get('object',{}).get('sha') == sha, 'STALE_HEAD')
    custom = sha
    if path == DRF:
        # The default-branch observer and triggering source must be identical.
        # It is not sufficient for an old SHA merely to be in main history.
        require(sha == observer_sha, 'STALE_DRF_OR_OBSERVER')
        env = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=REPO,
                   GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_REF='refs/heads/main',
                   GITHUB_WORKFLOW_REF=f'{REPO}/{DRF}@refs/heads/main',GITHUB_SHA=sha,
                   GITHUB_RUN_ID=str(run['id']),GITHUB_RUN_ATTEMPT=str(run['run_attempt']))
        require(p == dryrun_entry.make_plan(env, {'inputs':{'source_sha':p['native_source']['sha']}},planning_attempt=p['planning_attempt']), 'DRF_PLAN_MISMATCH')
        # Independent manual runs don't cancel newer CIF jobs; nevertheless
        # avoid repeating an old manual DRF after a newer manual run exists.
    else:
        require('purpose' not in p and 'entry_kind' not in p and p.get('jobs',{}).get('native') is True, 'NOT_CIF_NATIVE_PLAN')
        if run['event'] == 'pull_request':
            links = run.get('pull_requests') or []
            require(len(links) == 1 and positive(links[0].get('number')), 'AMBIGUOUS_PR')
            link = links[0]; pr = api('/pulls/'+str(link['number']))
            require(stack_ci.same_repo(pr) and pr.get('state') == 'open' and pr.get('number') == link['number']
                    and all(pr[side].get(k) == link[side].get(k) for side in ('head','base') for k in ('sha','ref'))
                    and pr['head']['sha'] == sha and pr['head']['ref'] == branch
                    and stack_ci.oid(pr.get('merge_commit_sha')), 'STALE_PR')
            custom = pr['merge_commit_sha']
            # A different open child or retargeted ancestor makes the advice stale.
            rows = inventory('/pulls?state=open&sort=created&direction=asc',None,api)
            env = dict(GITHUB_EVENT_NAME='pull_request',GITHUB_REPOSITORY=REPO,GITHUB_REF=f"refs/pull/{pr['number']}/merge",GITHUB_HEAD_REF=branch,GITHUB_BASE_REF=pr['base']['ref'])
            def ancestor(base,head):
                return stack_ci.oid(base) and stack_ci.oid(head) and api('/compare/'+base+'...'+head).get('status') in ('ahead','identical')
            live = stack_ci.snapshot(rows,dict(number=pr['number'],pull_request=pr),env,ancestor)
            require(p.get('stack') == live and (live is None or live['role'] == 'tip'), 'STALE_OR_DEFERRED_STACK')
        if p.get('stack') is None:
            b = p.get('branch_ci',{})
            require(b.get('schema') == 'cif-branch-v1' and all(b.get(k)==v for k,v in dict(repository=REPO,branch=branch,head_sha=sha).items()), 'BRANCH_PLAN_MISMATCH')
    verify_identity(p,custom_sha=custom,run_id=run['id'],attempt=run['run_attempt'])
    verify_plan(p,canonical_matrix(),custom)
    # Restrict the inventory to this run's creation time and newer runs;
    # require a complete result instead of scanning arbitrary branch history.
    listing = api('/actions/workflows/'+path.split('/')[-1]+'/runs?'+urlencode({'branch':branch,'per_page':100,'created':'>='+run['created_at']}))
    rows = listing['workflow_runs']
    require(isinstance(rows,list) and len(rows)<100 and listing.get('total_count')==len(rows), 'INCOMPLETE_BRANCH_RUNS')
    matching = [r for r in rows if (branch_ci.matches(r,dict(repository=REPO,branch=branch)) if path==CI else get_path(r)==DRF and r.get('head_branch')==branch and all((r.get(k) or {}).get('full_name')==REPO for k in ('repository','head_repository')))]
    require(positive(run.get('run_number')) and all(positive(r.get('run_number')) for r in matching)
            and any(r['id']==run['id'] for r in matching)
            and not any(r['id']!=run['id'] and r['run_number']>=run['run_number'] for r in matching), 'SUPERSEDED_RUN')
    return custom


def worker_names(path, targets):
    """Exact reviewed leaf names + artifact names; paired cells are not retried."""
    prefix = PREFIX[path]; entries = {}; pairs = {}
    for t in targets:
        platform,arch,variant = t['platform'],t['arch'],t['variant']; tid=t['id']
        if platform=='linux':
            leaf=f'Reuse the same formal source pair for planned Linux targets / Real DEB/RPM Linux {arch} {variant} (no publication)'
            artifact=f'v4-linux-deb-rpm-{arch}-{variant}-smoke-report'
        elif platform=='windows' and arch=='aarch64':
            leaf=f'Supplemental Windows ARM64 {variant} (no publication)';artifact=f'supplemental-windows-arm64-{variant}-report'
        else:
            leaf=f'Fixture {platform} {arch} {variant} (no publication)';artifact=f'v4-fixture-{tid}-report'
        entries[prefix+leaf]=(tid,artifact)
        if platform in ('windows','macos'):
            pairs.setdefault(prefix+leaf.replace(' '+variant+' (no publication)',' Standard + SOS (no publication)'),[]).append(tid)
    return entries, {k:sorted(v) for k,v in pairs.items() if len(v)==2}


def reason(job, annotations, log):
    if job.get('conclusion') not in ('failure','cancelled'):
        return 'NOT_FAILED'
    msgs = '\n'.join(a.get('message','') for a in annotations if a.get('annotation_level') == 'failure')
    if not job.get('steps') and ('Due to capacity constraints' in msgs or 'The job was not acquired by Runner of type hosted' in msgs):
        return 'RUNNER_CAPACITY'
    if 'The hosted runner lost communication with the server' in msgs:
        return 'RUNNER_COMMUNICATION_LOSS'
    if job['conclusion']=='failure' and 'The runner has received a shutdown signal.' in log:
        return 'RUNNER_SHUTDOWN'
    if job['conclusion']=='failure' and any(s.get('name')=='Android official host dependencies' and s.get('conclusion')=='failure' for s in job.get('steps',[])) and 'INFRASTRUCTURE: SDK_INSTALL_RETRY_EXHAUSTED' in log:
        return 'SDK_DOWNLOAD'
    return 'BUILD_OR_UNKNOWN'


def inspect(incoming, mode, api, download, diagnostics, observer_sha, now):
    rid=incoming['id']; require(positive(rid),'INVALID_RUN_ID')
    run=api(f'/actions/runs/{rid}');path=trusted_event(incoming,run,mode)
    require(run['run_attempt']<MAX_ATTEMPTS,'RETRY_BUDGET_EXHAUSTED')
    jobs=latest_jobs(inventory(f'/actions/runs/{rid}/jobs?filter=all','jobs',api),run)
    artifacts=inventory(f'/actions/runs/{rid}/artifacts','artifacts',api)
    p=read_plan(path,run,jobs,artifacts,download,now)
    custom=current_source(path,run,p,api,observer_sha)
    entries,pairs=worker_names(path,p['targets']);prefix=PREFIX[path]
    covered=set(); successful=[]; failed=[]; blockers=[]
    for name,(tid,artifact) in entries.items():
        if name not in jobs:continue
        j=jobs[name];covered.add(tid)
        if j['conclusion']=='success':
            retained(artifacts,artifact,run,now)
            if tid.startswith('macos-aarch64-'):
                retained(artifacts,f"v4-formal-mac-arm64-{tid.rsplit('-',1)[1]}-receipt",run,now)
            successful.append(tid)
        elif j['conclusion'] in ('failure','cancelled'):
            # A retained worker report or non-overwritable Mac receipt may
            # collide on a retry. Never replace it or claim it is qualified.
            collides=any(a.get('name') in {artifact, f'v4-formal-mac-arm64-{tid.rsplit("-",1)[1]}-receipt'}
                         for a in artifacts) if tid.startswith('macos-aarch64-') else any(a.get('name')==artifact for a in artifacts)
            annotations,log=diagnostics(j)
            why=reason(j,annotations,log)
            eligible=why not in ('BUILD_OR_UNKNOWN','NOT_FAILED') and not collides
            failed.append(dict(job_id=j['id'],targets=[tid],reason=why,eligible=eligible,artifact_collision=collides))
            if not eligible:blockers.append('UNSAFE_OR_UNKNOWN_TARGET_FAILURE')
        else:blockers.append('UNEXPECTED_TARGET_STATUS')
    for name,tids in pairs.items():
        if name not in jobs:continue
        require(not covered.intersection(tids),'DUPLICATE_TARGET_COVERAGE');covered.update(tids)
        j=jobs[name]
        if j['conclusion']=='success':
            for tid in tids:
                artifact=next(a for t,a in entries.values() if t==tid);retained(artifacts,artifact,run,now)
                if tid.startswith('macos-aarch64-'):
                    retained(artifacts,f"v4-formal-mac-arm64-{tid.rsplit('-',1)[1]}-receipt",run,now)
                successful.append(tid)
        else:
            failed.append(dict(job_id=j['id'],targets=tids,reason='PAIRED_JOB_REVIEW',eligible=False,artifact_collision=True));blockers.append('PAIRED_JOB_REVIEW')
    require(covered=={t['id'] for t in p['targets']},'INCOMPLETE_TARGET_JOB_COVERAGE')
    # Only reviewed downstream aggregators may fail because of a failed leaf.
    for name,j in jobs.items():
        if j['conclusion'] not in ('success','skipped') and name not in entries and name not in pairs:
            if name not in {prefix+a for a in AGGREGATES} and not (path==CI and name=='CIF Required Gate'):
                blockers.append('NON_TARGET_FAILURE')
    source=p['native_source']['sha']; patchset=p['native_source']['patchset']
    for variant,kind in [('standard','common'),('sos','sos')]:
        retained(artifacts,f'prepared-{variant}-{source}-{patch_hash(kind,patchset)}',run,now)
    if any(t['arch']=='aarch64' and t['platform'] in ('macos','windows') for t in p['targets']):
        retained(artifacts,f'macos-arm64-formal-bridge-{rid}',run,now)
    candidates=sorted((j for j in failed if j['eligible']),key=lambda j:j['job_id'])
    return dict(schema='brf-ci-recovery-v1',run_id=rid,attempt=run['run_attempt'],custom_sha=custom,
                plan_digest=p['plan_digest'],workflow=path,successful_targets=sorted(successful),failed_targets=failed,
                artifact_inventory_digest=digest(sorted((a['id'],a['name'],a.get('digest'),a.get('expired'),a.get('expires_at')) for a in artifacts)),
                blockers=sorted(set(blockers)),candidate_job_id=candidates[0]['job_id'] if candidates and not blockers else None,
                result='REVIEW_ONLY',release_eligible=False,cross_run_reusable=False,build_skip_authorized=False)


def diagnostics(job):
    check=re.fullmatch(r'https://api.github.com/repos/'+re.escape(REPO)+r'/check-runs/([1-9][0-9]*)',job.get('check_run_url',''))
    annotations=inventory('/check-runs/'+check.group(1)+'/annotations',None,get) if check else []
    try:
        raw=gh(f"/actions/jobs/{job['id']}/logs") if job.get('steps') else b''
        log=raw.decode('utf-8',errors='replace') if len(raw)<=32*1024*1024 else ''
    except subprocess.SubprocessError:
        log=''
    return annotations,log


def process(incoming, mode, output, *, api=get, download=None, observe=diagnostics, post=None,
            observer_sha=None, enabled=True, now=None, replay_guard=None):
    download=download or (lambda aid:gh(f'/actions/artifacts/{aid}/zip'))
    post=post or (lambda jid:gh(f'/actions/jobs/{jid}/rerun',post=True))
    now=now or now_utc()
    report=dict(schema='brf-ci-recovery-v1',run_id=incoming.get('id'),attempt=incoming.get('run_attempt'),
                result='NOT_ADMITTED',release_eligible=False,cross_run_reusable=False,build_skip_authorized=False)
    output.parent.mkdir(parents=True,exist_ok=True)
    def write():output.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    try:
        report=inspect(incoming,mode,api,download,observe,observer_sha,now)
        if mode=='auto' and enabled and report['workflow']==DRF and report['candidate_job_id'] is not None:
            # Fresh complete admission immediately before one mutation. A stale
            # completion, missing artifact or changed candidate never replays.
            require(inspect(incoming,mode,api,download,observe,observer_sha,now)==report,'RECOVERY_STATE_CHANGED')
            if replay_guard is not None:
                replay_guard(api('/actions/runs/'+str(incoming['id'])))
            report['result']='REQUESTING';write()
            try:
                post(report['candidate_job_id'])
            except (OSError,subprocess.SubprocessError):
                # A timeout may have been accepted. No second POST in this job.
                report['result']='REQUEST_UNCONFIRMED';raise
            report['result']='REQUEST_ACCEPTED'
        elif report['candidate_job_id'] is not None:
            report['result']='ELIGIBLE_ADVICE_ONLY' if mode=='advice' else 'DISABLED'
    except Refused as exc:
        report.update(result='NOT_ADMITTED',reason=str(exc))
    except (ValueError,KeyError,TypeError,AttributeError,OSError,subprocess.SubprocessError,zipfile.BadZipFile):
        if report['result']!='REQUEST_UNCONFIRMED':report.update(result='NOT_ADMITTED',reason='INCOMPLETE_OR_INVALID_EVIDENCE')
    finally:write()
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=('auto','advice'));parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    require(os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_EVENT_NAME')=='workflow_run','TRUSTED_OBSERVER_REQUIRED')
    incoming=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['workflow_run']
    observer_sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    require(observer_sha==os.environ.get('GITHUB_SHA'),'OBSERVER_CHECKOUT_MISMATCH')
    from scripts.ci.global_scheduler import require_queued_revision
    report=process(incoming,args.mode,args.output,observer_sha=observer_sha,enabled=os.environ.get('CIF_BRF_DRF_AUTO_RETRY','true')=='true',
                   replay_guard=lambda run: require_queued_revision(run,get))
    print('BRF CI recovery: '+report['result'])

if __name__=='__main__':main()
