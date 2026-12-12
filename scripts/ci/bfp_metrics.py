"""Compare two completed CI-only Linux pilots, without reusing any output.

Read exact GitHub run/attempt artifacts, verify archive digests and reconstruct
both pilot reports from their independent target receipts. Runner occupancy is
observed job duration, NOT billed minutes or a controlled CPU benchmark.
"""
from __future__ import annotations
import argparse
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from scripts.ci import bfp_linux as pilot
from scripts.ci.planner import digest

LIMIT = 8 * 1024 * 1024
FILES = {'pilot-result.json', *{f'{v}-{k}.json' for v in ('standard','sos') for k in ('report','image','timing')}}


def require(ok, msg):
    if not ok:
        raise ValueError('BFP_METRICS: '+msg)


def gh(path):
    # Only fixed repository API GETs. No credentials or response data logged.
    return subprocess.check_output(['gh','api','repos/'+pilot.REPO+path],timeout=60)


def get(path):
    return json.loads(gh(path))


def timestamp(value):
    require(isinstance(value,str) and value.endswith('Z'),'invalid job timestamp')
    return datetime.fromisoformat(value.replace('Z','+00:00'))


def job_metrics(jobs):
    require(isinstance(jobs,list) and jobs and len(jobs)<100,'incomplete job inventory')
    require(len({j['id'] for j in jobs})==len(jobs),'duplicate job ID')
    require(all(j['status']=='completed' and j['conclusion'] in ('success','skipped') for j in jobs),'unfinished or failed job')
    executed=[j for j in jobs if j['conclusion']=='success']
    pair=[j for j in executed if j['name']=='paired']
    require(len(pair)==1,'missing unique pilot worker')
    def duration(j):
        n=(timestamp(j['completed_at'])-timestamp(j['started_at'])).total_seconds()
        require(n>=0,'negative job duration');return n
    return dict(paired_job_seconds=duration(pair[0]), all_job_seconds=sum(map(duration,executed)),
        execution_span_seconds=(max(timestamp(j['completed_at']) for j in executed)-min(timestamp(j['started_at']) for j in executed)).total_seconds())


def validate_run(run, rid):
    require(run.get('id')==rid and run.get('event')=='workflow_dispatch' and run.get('path','').split('@')[0]=='.github/workflows/'+pilot.WORKFLOW
        and (run.get('repository') or {}).get('full_name')==pilot.REPO
        and (run.get('head_repository') or {}).get('full_name')==pilot.REPO
        and run.get('status')=='completed' and run.get('conclusion')=='success'
        and type(run.get('run_attempt')) is int and run['run_attempt']>0,'not a successful exact pilot run')


def load(rid, directory, *, api=get, download=gh):
    require(type(rid) is int and rid>0,'invalid run ID')
    run=api(f'/actions/runs/{rid}');validate_run(run,rid);attempt=run['run_attempt']
    name=f'bfp-linux-pilot-{rid}-attempt-{attempt}'
    listing=api(f'/actions/runs/{rid}/artifacts?per_page=100&name={name}')
    rows=listing['artifacts']; require(len(rows)==listing['total_count']==1,'missing or ambiguous artifact')
    a=rows[0]; origin=a.get('workflow_run') or {}
    require(a.get('name')==name and a.get('expired') is False and type(a.get('id')) is int and a['id']>0
        and origin.get('id')==rid and origin.get('head_sha')==run['head_sha']
        and type(a.get('size_in_bytes')) is int and 0<a['size_in_bytes']<=LIMIT,'artifact identity mismatch')
    blob=download(f"/actions/artifacts/{a['id']}/zip")
    require(len(blob)==a['size_in_bytes'] and a.get('digest')=='sha256:'+hashlib.sha256(blob).hexdigest(),'artifact digest mismatch')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        entries=z.infolist()
        require(len(entries)==len(FILES) and {f.filename for f in entries}==FILES and sum(f.file_size for f in entries)<=LIMIT,'unexpected artifact files')
        for f in entries:
            (directory/f.filename).write_bytes(z.read(f))
    receipt=json.loads((directory/'pilot-result.json').read_text()); p=receipt['plan']
    require(p.get('schema')=='bfp-linux-pilot-plan-v1' and p.get('run_id')==rid and p.get('run_attempt')==attempt
        and p.get('custom_sha')==run['head_sha'] and p.get('release_eligible') is False and p.get('cross_run_reusable') is False
        and p.get('arch') in pilot.BASE and p.get('mode') in pilot.MODES,'plan/run mismatch')
    require(receipt==pilot.summarize(p,directory),'receipt does not match target observations')
    j=api(f'/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100')
    require(j['total_count']==len(j['jobs']),'incomplete jobs response')
    metrics=job_metrics(j['jobs'])
    require(api(f'/actions/runs/{rid}')==run,'run changed during measurement')
    return receipt,metrics,a['digest']


def identity(r):
    p=r['plan']; images=r['images']; envs=r['environments']
    require(r.get('schema')=='bfp-linux-pilot-result-v2' and r.get('result')=='PASS'
        and all(r.get(k) is False for k in ('release_eligible','cross_run_reusable','build_skip_authorized')),'ineligible pilot receipt')
    require(len(images)==len(envs)==2 and [x['variant'] for x in images]==[x['variant'] for x in envs]==['standard','sos'],'invalid measurement coverage')
    # Exact reviewed inputs and target architecture remain mandatory. Runtime
    # versions are observations, not a second maintained approval database.
    recipes=[{k:i[k] for k in ('variant','build_recipe_sha256')} | {k:i['key'][k] for k in ('install_sha256','dockerfile_template_sha256')} for i in images]
    return {k:p[k] for k in ('custom_sha','upstream_sha','arch','runner','targets')} | dict(recipes=recipes)


def observations(r):
    return dict(host=r['environments'], base=[{k:i['key'][k] for k in ('base_ref','base_id')} for i in r['images']],
                legacy_dependency_inventory=[i.get('dependency_inventory_sha256') for i in r['images']])


def comparison_notes(f, p):
    a,b=observations(f),observations(p)
    drift=[k for k in ('host','base','legacy_dependency_inventory') if a[k]!=b[k]]
    missing=any(not e.get('image_os') or not e.get('image_version') or any(v is None for v in e['tools'].values())
                for r in (f,p) for e in r['environments'])
    return dict(fresh=a,paired=b,observed_drift=drift,host_observation_incomplete=missing,
                dependency_inventory_required=False, interpretation='DESCRIPTIVE_ONLY')


def compare(fresh,paired):
    f,fj,fd=fresh; p,pj,pd=paired
    require(f['plan']['mode']=='fresh' and p['plan']['mode']=='paired' and f['plan']['run_id']!=p['plan']['run_id'],'distinct fresh and paired runs required')
    common=identity(f);require(common==identity(p),'source, target, runner label or reviewed recipe drift; trials not comparable')
    require(f['image_builds']==2 and p['image_builds']==1,'unexpected image reuse')
    def values(r,j):
        return dict(image_prepare_seconds=sum(i['seconds'] for i in r['images']),
            inclusive_variant_build_seconds=sum(i['build_seconds'] for i in r['targets'].values()), **j)
    fv,pv=values(f,fj),values(p,pj)
    rows={k:dict(fresh_seconds=v,paired_seconds=pv[k],saved_seconds=round(v-pv[k],3),
        saved_percent=round(100*(v-pv[k])/v,2) if v else None) for k,v in fv.items()}
    return dict(schema='bfp-linux-comparison-v2',result='OBSERVED',identity_digest=digest(common),identity=common,
        environment_observations=comparison_notes(f,p),
        fresh=dict(run_id=f['plan']['run_id'],attempt=f['plan']['run_attempt'],archive_digest=fd),
        paired=dict(run_id=p['plan']['run_id'],attempt=p['plan']['run_attempt'],archive_digest=pd),metrics=rows,
        samples_per_mode=1,billed_minutes=None,release_eligible=False,cross_run_reusable=False,build_skip_authorized=False,
        rollout_authorized=False,limitations=['one observation per mode; no variance or causal claim','image preparation is included in variant build time','paired trials may also reuse ABI-compatible third-party vcpkg archives; total savings cannot be attributed to the image alone','job duration is not actual billed minutes','host observations are optional diagnostics, not toolchain attestations','dependency versions are not pinned or fingerprinted by this comparison; environment drift may confound measured differences'])


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('fresh',type=int);parser.add_argument('paired',type=int);parser.add_argument('--output',type=Path,required=True);a=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        dirs=[Path(tmp)/x for x in ('fresh','paired')]
        for d in dirs:d.mkdir()
        result=compare(load(a.fresh,dirs[0]),load(a.paired,dirs[1]))
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result['metrics'],indent=2))
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
            out.write('## BFP Linux pilot comparison (seconds)\n\n| Metric | Fresh | Paired | Saved |\n|---|---:|---:|---:|\n')
            for k,v in result['metrics'].items():out.write(f"| {k} | {v['fresh_seconds']:.2f} | {v['paired_seconds']:.2f} | {v['saved_seconds']:.2f} |\n")
            notes=result['environment_observations']
            out.write('\nObserved environment drift: '+(', '.join(notes['observed_drift']) or 'none in available observations')+'.\n')
            if notes['host_observation_incomplete']:out.write('Some host observations are unavailable.\n')
            out.write('\nDescriptive measurements only; environment updates may confound differences. Not billed time, rollout, release or reuse authority.\n')

if __name__=='__main__':main()
