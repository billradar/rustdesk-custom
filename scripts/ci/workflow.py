"""CIF workflow plan and fail-closed direct-job fan-in (CI only)."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from scripts.ci.planner import ROOT, digest, enabled_targets, plan
from scripts.validation.change_classification import changed_paths, rules

MATRIX = ROOT/'metadata/platform/matrix.json'
POLICY = ROOT/'metadata/ci/validation-policy.json'


def read(path):
    return json.loads(path.read_text())


def canonical_matrix():
    # Reuse the repository's support/runner/qualification checks.
    from scripts.release.qualification import plan as qualification_plan
    metadata=read(MATRIX)
    expected={r['id'] for r in qualification_plan('ci',experimental=True)['selected']}
    rows=enabled_targets(metadata)
    policy=read(POLICY)
    supplemental=[r for r in rows if r['platform']=='windows' and r['arch']=='aarch64']
    if (len(supplemental)!=policy['full_supplemental_targets']
        or len(rows)-len(supplemental)!=policy['full_required_targets']
        or {r['id'] for r in rows} != expected):
        raise ValueError('CIF enabled matrix differs from reviewed qualification matrix')
    return metadata


def workflow_plan(metadata, paths, *, event, custom_sha, run_id, attempt, head_ref='',
                  base_ref='', same_repo=False, automation_source='manual',
                  full_validation=True, upstream_ref='', force=False, stack=None, branch_ci=None):
    policy=read(POLICY)
    if branch_ci is not None:
        if stack is not None or type(branch_ci.get('inherit_full')) is not bool:
            raise ValueError('invalid branch scheduling context')
        force = force or branch_ci['inherit_full']
        if paths is not None:
            paths = sorted(set(paths) | set(branch_ci['pending_paths']))
    p=plan(metadata,paths,event=event,custom_sha=custom_sha,force=force or bool(stack))
    if branch_ci is not None:
        p['branch_ci']=branch_ci
    if type(run_id) is not int or run_id<1 or type(attempt) is not int or attempt<1:
        raise ValueError('invalid run identity')
    # Keep exact-main compatibility after a reviewed platform-local merge.
    # Shared, unknown, missing-history and weekly regressions stay full.
    if event=='push' and p['level']=='L2' and not force and not policy['post_merge_native']:
        p['level']='L1';p['targets']=[]
    if event=='workflow_dispatch':
        if automation_source=='upstream-stable-router' or (not full_validation and not force):
            p['level']='L1';p['targets']=[]
        elif upstream_ref:
            raise ValueError('full native validation uses the reviewed source; set full_validation=false for an exact-ref compatibility run')
    functional=p['level']!='L0'; full=p['level']=='L3'
    platforms={t['platform'] for t in p['targets']}
    historical=functional and (event=='pull_request' or full)
    stable_probe=event=='pull_request' and same_repo and base_ref=='main' and head_ref=='refactor/stable-1.5.5-unified-linux'
    nightly_probe=event=='pull_request' and same_repo and (head_ref=='development' or (base_ref=='main' and head_ref=='refactor/main-route-compatibility-handoff'))
    runtime_paths=any(x.startswith('.github/') or x in ('scripts/validation/action_runtime_contract.py','scripts/build/ensure_windows_unzip.sh','scripts/build/prepare_windows_arm64_flutter.ps1') for x in paths or [])
    p['jobs']={'classify':True,'fast':True,'docs-only-summary':not functional,
        'resolve':functional,'compatibility':functional,'qualification':functional,
        'stable-155-patch-probe':functional and stable_probe,
        'nightly-v4-candidate':functional and nightly_probe,
        'historical-patch-applicability':historical,'historical-hbb-compile':historical,
        'admitted-source-patch-probe':historical,'historical-linux-interface':historical and not stable_probe,
        'historical-platform-interface':historical,
        'action-runtime':full or 'windows' in platforms or (functional and runtime_paths),
        'api-failover':full,'diagnostic-logs':full,
        'macos-recipe':full or 'macos' in platforms,
        'nightly-audit':full or 'windows' in platforms or 'linux' in platforms or 'macos' in platforms,
        'release-audit':full,'native':bool(p['targets'])}
    if stack is not None:
        if event!='pull_request' or stack.get('role') not in ('tip','deferred'):
            raise ValueError('invalid stack plan')
        p['stack']=stack
        if stack['role']=='deferred':
            p['level']='DEFERRED';p['targets']=[]
            p['jobs']={k:k=='classify' for k in p['jobs']}
    p['validation_mode'] = validation_mode(p['level'])
    p['required']=[k for k,v in p['jobs'].items() if v]
    p.update(run_id=run_id,planning_attempt=attempt,policy_digest=digest(policy),impact_digest=digest(rules()),native_source=policy['native_source'])
    p.pop('plan_digest');p['plan_digest']=digest(p)
    return p


def validation_mode(level):
    """Exactly one execution mode per immutable validation plan."""
    if level == 'DEFERRED': return 'NONE'
    if level == 'L3': return 'FULL'
    if level in ('L0', 'L1', 'L2'): return 'NORMAL'
    raise ValueError('unknown CIF validation level')


def verify_identity(p, *, custom_sha, run_id, attempt):
    if (p.get('schema')!='cif-plan-v1' or p.get('release_eligible') is not False
        or p.get('validation_mode')!=validation_mode(p.get('level'))
        or p.get('custom_sha')!=custom_sha or p.get('run_id')!=run_id
        or type(p.get('planning_attempt')) is not int or not 1<=p['planning_attempt']<=attempt
        or p.get('plan_digest')!=digest({k:v for k,v in p.items() if k!='plan_digest'})
        or p.get('matrix_digest')!=digest(canonical_matrix()) or p.get('policy_digest')!=digest(read(POLICY))
        or p.get('impact_digest')!=digest(rules()) or p.get('native_source')!=read(POLICY)['native_source']):
        raise ValueError('CIF plan identity mismatch')


def require_results(expected, needs):
    if set(needs)!=set(expected):raise ValueError('CIF missing or unexpected job result')
    for job,required in expected.items():
        status=needs[job].get('result')
        if status!=('success' if required else 'skipped'):
            raise ValueError(f'CIF {job}: expected {"success" if required else "skipped"}, got {status}')


def compatibility_evidence(reports, sha, patchset):
    expected={(v,stage) for v in ('standard','sos') for stage in ('rust','flutter')}
    seen=set()
    for r in reports:
        if (r.get('upstream_sha')!=sha or r.get('patchset')!=patchset
            or r.get('Overall')!='PASS' or r.get('simulated') or len(r.get('variants',{}))!=1):
            return False
        v,checks=next(iter(r['variants'].items()))
        if checks.get('Patch Apply')!='PASS':return False
        stages=[stage for stage,ok in [('rust',checks.get('Rust real-config compile')=='PASS'),('flutter',checks.get('Flutter Analyze') in ('PASS','WARNING'))] if ok]
        if len(stages)!=1:return False
        key=(v,stages[0])
        if key in seen or key not in expected:return False
        seen.add(key)
    return seen==expected


def gate(p,needs,*,custom_sha,run_id,attempt,stack=None):
    verify_identity(p,custom_sha=custom_sha,run_id=run_id,attempt=attempt)
    if 'purpose' in p or 'entry_kind' in p:
        raise ValueError('CIF native-only plan cannot satisfy CIF Required Gate')
    if p.get('branch_ci',{}).get('inherit_full') and p['validation_mode']!='FULL':
        raise ValueError('CIF unfinished FULL cannot downgrade')
    if p['validation_mode']=='NONE':
        raise ValueError('CIF deferred plan has no validation authority')
    if p.get('stack') != stack:
        raise ValueError('CIF stack identity changed or missing')
    if stack is not None and (stack.get('role')!='tip' or p['level']!='L3' or p['targets']!=enabled_targets(canonical_matrix())):
        raise ValueError('CIF stack validation deferred; only full tip may pass')
    require_results(p['jobs'],needs)
    if p['jobs']['compatibility']:
        c=needs['compatibility']['outputs'];r=needs['resolve']['outputs']
        if c.get('validation_result')!='PASS' or c.get('validated_sha')!=r.get('upstream_sha'):
            raise ValueError('CIF compatibility evidence missing or mismatched')
    drf_digest=None
    if p['jobs']['native']:
        n=json.loads(needs['native']['outputs']['cif_receipt'])
        if (n.get('schema')!='cif-native-receipt-v1' or type(n.get('run_attempt')) is not int
            or not p['planning_attempt']<=n['run_attempt']<=attempt or n.get('plan_digest')!=p['plan_digest'] or n.get('custom_sha')!=custom_sha
            or n.get('run_id')!=run_id or n.get('release_eligible') is not False
            or n.get('upstream_sha')!=p['native_source']['sha'] or n.get('result')!='PASS'
            or n.get('target_ids')!=sorted(r['id'] for r in p['targets'])):
            raise ValueError('CIF native receipt missing or mismatched')
        from scripts.ci.dryrun_evidence import verify
        verify(p,n)
        drf_digest=n['drf_evidence_digest']
    return dict(schema='cif-gate-v1',result='PASS',custom_sha=custom_sha,run_id=run_id,
                run_attempt=attempt,level=p['level'],validation_mode=p['validation_mode'],plan_digest=p['plan_digest'],
                target_ids=sorted(r['id'] for r in p['targets']),release_eligible=False,
                **({'drf_evidence_digest':drf_digest} if drf_digest else {}),
                **({'stack':stack} if stack is not None else {}),
                **({'branch_ci':p['branch_ci']} if 'branch_ci' in p else {}))


def write_output(key,value):
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:
        f.write(key+'='+ (value if isinstance(value,str) else json.dumps(value,separators=(',',':')))+'\n')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=('plan','gate'))
    parser.add_argument('--output',type=Path);args=parser.parse_args()
    env=os.environ;identity=dict(custom_sha=env['GITHUB_SHA'],run_id=int(env['GITHUB_RUN_ID']),attempt=int(env['GITHUB_RUN_ATTEMPT']))
    if args.mode=='plan':
        event=env['GITHUB_EVENT_NAME'];base=env.get('GITHUB_BASE_SHA') if event=='pull_request' else env.get('GITHUB_EVENT_BEFORE')
        head=env.get('GITHUB_HEAD_SHA') if event=='pull_request' else env['GITHUB_SHA']
        from scripts.ci.stack_ci import live
        stack=live()
        if stack:
            base=stack['root_sha']
        from scripts.ci.branch_ci import live as branch_live, verify_current
        branch_ci=None if stack else branch_live()
        verify_current(branch_ci, stack=stack)
        from scripts.ci.stack_lifecycle import restored_root
        root_restore = not stack and restored_root(env, json.loads(Path(env['GITHUB_EVENT_PATH']).read_text()))
        p=workflow_plan(canonical_matrix(),changed_paths(base,head,event),event=event,**identity,stack=stack,branch_ci=branch_ci,
                        head_ref=env.get('GITHUB_HEAD_REF',''),base_ref=env.get('GITHUB_BASE_REF',''),
                        same_repo=env.get('CIF_SAME_REPO')=='true',automation_source=env.get('CIF_AUTOMATION_SOURCE','manual'),
                        full_validation=env.get('CIF_FULL_VALIDATION')=='true',upstream_ref=env.get('CIF_UPSTREAM_REF',''),force=env.get('FORCE_REBUILD')=='true' or root_restore)
        write_output('validation_mode',p['validation_mode']);write_output('plan',p);write_output('change_class','DEFERRED' if p['level']=='DEFERRED' else ('DOCS_ONLY' if p['level']=='L0' else 'FUNCTIONAL'));write_output('docs_only','true' if p['level']=='L0' else 'false')
    else:
        from scripts.ci.stack_ci import live
        from scripts.ci.branch_ci import verify_current
        plan_data=json.loads(env['CIF_PLAN'])
        stack=live()
        verify_current(plan_data.get('branch_ci'), stack=stack)
        p=gate(plan_data,json.loads(env['CIF_NEEDS']),**identity,stack=stack)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(p,indent=2,sort_keys=True)+'\n')
    print(json.dumps(p,indent=2,sort_keys=True))

if __name__=='__main__':main()
