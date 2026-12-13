"""CIF-only same-run fan-in of the existing validated fixture reports."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from scripts.ci.native_scope import verify_plan
from scripts.ci.workflow import canonical_matrix, require_results, verify_identity, write_output


def summary(path, kind):
    raw=path.read_bytes();r=json.loads(raw)
    schema={'base':'cif-native-base-v1','arm':'cif-native-windows-arm64-v1'}[kind]
    if r.get('schema')!=schema or r.get('result')!='PASS' or r.get('release_eligible') is not False:
        raise ValueError('not a verified CIF scoped report')
    targets=r['targets']
    if r['target_count']!=len(targets) or not targets:raise ValueError('invalid report target count')
    if kind=='base':
        marker=r['formal_validation'];variants=r['variant_manifest_sha256'];ids=sorted(targets)
    else:
        markers=[x['source_evidence']['formal_validation'] for x in targets.values()]
        marker=markers[0]
        if any(x!=marker for x in markers):raise ValueError('supplemental source mismatch')
        variants={v:r['source_evidence']['source_manifest_sha256'] for v,r in targets.items()}
        ids=sorted('windows-aarch64-'+v for v in targets)
    from scripts.ci.native_completion import verify
    completions={}
    for key,t in targets.items():
        target=key if kind=='base' else 'windows-aarch64-'+key
        manifest=t['source_manifest_sha256'] if kind=='base' else t['source_evidence']['source_manifest_sha256']
        observation=t.get('native_completion',{})
        completions[target]=dict(sha256=verify(observation,target,marker,manifest,t['packages'],max_attempt=int(os.environ['GITHUB_RUN_ATTEMPT'])),run_attempt=observation['run_attempt'])
    return dict(target_ids=ids,formal_validation=marker,variants=variants,report_sha256=hashlib.sha256(raw).hexdigest(),completions=completions)


def gate(p,needs,*,custom_sha,run_id,attempt):
    verify_identity(p,custom_sha=custom_sha,run_id=run_id,attempt=attempt)
    g=verify_plan(p,canonical_matrix(),custom_sha)
    base=bool(g['package'] or g['linux']);arm=bool(g['windows_arm64'])
    expected={'matrix-plan':True,'compatibility':True,'formal-prepare':True,
              'macos-arm64-bridge':g['need_bridge'],'package':bool(g['package']),
              'linux':bool(g['linux']),'formal-summary':base,
              'windows-arm64-fixture':arm,'windows-arm64-summary':arm}
    require_results(expected,needs)
    c=needs['compatibility']['outputs']
    if c.get('validation_result')!='PASS' or c.get('validated_sha')!=p['native_source']['sha']:
        raise ValueError('native compatibility identity mismatch')
    variants={};found=[];reports={};marker=None;completions={}
    for key,required in [('formal-summary',base),('windows-arm64-summary',arm)]:
        if not required:continue
        r=json.loads(needs[key]['outputs']['cif_evidence']);m=r['formal_validation']
        lane = g['windows_arm64'] if key == 'windows-arm64-summary' else g['package'] + g['linux']
        if sorted(r['target_ids']) != sorted(row['id'] for row in lane):
            raise ValueError('native target assigned to wrong report lane')
        if (m.get('release_eligible') is not False or m.get('upstream_sha')!=p['native_source']['sha']
            or m.get('custom_repository_sha')!=custom_sha or m.get('workflow_run')!=str(run_id)
            or (marker is not None and marker!=m)):
            raise ValueError('native source/run identity mismatch')
        marker=m
        if set(r['variants'])!={i.rsplit('-',1)[-1] for i in r['target_ids']}:
            raise ValueError('report variant scope mismatch')
        if not re.fullmatch(r'[0-9a-f]{64}',r['report_sha256']):raise ValueError('invalid report digest')
        for v,h in r['variants'].items():
            if not re.fullmatch(r'[0-9a-f]{64}',h):raise ValueError('invalid source digest')
            if variants.setdefault(v,h)!=h:raise ValueError('cross-lane prepared source mismatch')
        observed=r.get('completions',{})
        if set(observed)!=set(r['target_ids']) or set(observed)&set(completions):
            raise ValueError('native completion coverage mismatch')
        completions.update(observed)
        found+=r['target_ids'];reports[key]=r['report_sha256']
    targets=sorted(r['id'] for r in p['targets'])
    if sorted(found)!=targets or len(set(variants.values()))!=len(variants):
        raise ValueError('native target or variant coverage mismatch')
    result=dict(schema='cif-native-receipt-v1',result='PASS',release_eligible=False,
                custom_sha=custom_sha,run_id=run_id,run_attempt=attempt,
                upstream_sha=p['native_source']['sha'],plan_digest=p['plan_digest'],target_ids=targets,
                variant_manifest_sha256=variants,reports=reports,completions=completions)
    from scripts.ci.dryrun_evidence import receipt
    from scripts.ci.planner import digest
    result['drf_evidence']=receipt(p,result)
    result['drf_evidence_digest']=digest(result['drf_evidence'])
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=('summary','gate'))
    parser.add_argument('--kind',choices=('base','arm'));parser.add_argument('--report',type=Path)
    parser.add_argument('--output',type=Path)
    a=parser.parse_args()
    if a.mode=='summary':write_output('evidence',summary(a.report,a.kind))
    else:
        r=gate(json.loads(os.environ['CIF_PLAN']),json.loads(os.environ['CIF_NEEDS']),custom_sha=os.environ['GITHUB_SHA'],run_id=int(os.environ['GITHUB_RUN_ID']),attempt=int(os.environ['GITHUB_RUN_ATTEMPT']))
        if json.loads(os.environ['CIF_PLAN']).get('validation_mode') == 'FULL':
            from scripts.ci.matrix_acceptance import record
            record(r['drf_evidence'], os.environ)
        write_output('receipt',r);print(json.dumps(r,indent=2,sort_keys=True))
        if a.output:
            a.output.parent.mkdir(parents=True,exist_ok=True)
            a.output.write_text(json.dumps(r['drf_evidence'],indent=2,sort_keys=True)+'\n')

if __name__=='__main__':main()
