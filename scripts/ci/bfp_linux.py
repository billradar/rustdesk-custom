"""Opt-in same-job Linux dependency-image pilot. Never cache native outputs.

A pilot runs two independent CI-only package builds. Only the immutable Docker
install image may be shared; mutable source, vcpkg and compiler workspaces are
separate. This is a measurement pilot, not release or cross-run admission.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from scripts.ci.planner import ROOT, digest
from scripts.ci.workflow import POLICY, canonical_matrix, read, write_output

REPO = 'billradar/rustdesk-custom'
WORKFLOW = 'bfp-linux-pilot.yml'
BASE = {'x86_64': 'amd64/ubuntu:18.04', 'aarch64': 'arm64v8/ubuntu:18.04'}
ARCH = {'x86_64': 'amd64', 'aarch64': 'arm64'}
MODES = {'paired', 'fresh'}
HEX = re.compile(r'[0-9a-f]{64}')
IMAGE = re.compile(r'sha256:[0-9a-f]{64}')


def require(ok, message):
    if not ok:
        raise ValueError('BFP_LINUX: ' + message)


def context(env, event):
    ref = env.get('GITHUB_REF', '')
    inputs = event.get('inputs') if isinstance(event, dict) else None
    return (env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_REPOSITORY') == REPO
            and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and ref in ('refs/heads/main', 'refs/heads/stack/cif-bfp-linux', 'refs/heads/stack/cif-bfp-metrics')
            and env.get('GITHUB_WORKFLOW_REF') == f'{REPO}/.github/workflows/{WORKFLOW}@{ref}'
            and isinstance(inputs, dict) and set(inputs) == {'source_sha','arch','mode'}
            and inputs.get('source_sha') == read(POLICY)['native_source']['sha']
            and inputs.get('arch') in BASE and inputs.get('mode') in MODES
            and re.fullmatch(r'[0-9a-f]{40}',env.get('GITHUB_SHA','')) is not None
            and all(re.fullmatch(r'[1-9][0-9]*',env.get(k,'')) for k in ('GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT')))


def plan(env, event):
    require(context(env,event), 'explicit reviewed manual pilot only')
    i=event['inputs']; arch=i['arch']
    from scripts.ci.planner import enabled_targets
    rows=[r for r in enabled_targets(canonical_matrix()) if r['platform']=='linux' and r['arch']==arch]
    require(len(rows)==2 and {r['variant'] for r in rows}=={'standard','sos'} and len({r['runner'] for r in rows})==1, 'reviewed pair missing')
    return dict(schema='bfp-linux-pilot-plan-v1', custom_sha=env['GITHUB_SHA'], upstream_sha=i['source_sha'],
                run_id=int(env['GITHUB_RUN_ID']), run_attempt=int(env['GITHUB_RUN_ATTEMPT']),
                arch=arch, mode=i['mode'], runner=rows[0]['runner'], targets=sorted(r['id'] for r in rows),
                release_eligible=False, cross_run_reusable=False)


def worker_plan():
    env=os.environ
    p=plan(env,json.loads(Path(env['GITHUB_EVENT_PATH']).read_text()))
    require(env.get('BUILD_CHANNEL')=='ci' and env.get('BUILD_CONFIGURATION')=='CI_PACKAGE_TEST'
            and env.get('FORMAL_VALIDATION')=='true' and env.get('PLATFORM')=='linux'
            and env.get('PATCHSET')=='v4' and env.get('BFP_LINUX_PILOT')=='true'
            and env.get('UPSTREAM_EXPECTED_SHA')==p['upstream_sha'] and env.get('PLATFORM_ARCH')==p['arch']
            and env.get('RUNNER_OS')=='Linux' and env.get('RUNNER_ARCH')==('ARM64' if p['arch']=='aarch64' else 'X64')
            and env.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and not any(env.get(k) for k in ('CLIENT_PATCH_REVISION','BUILD_FLAVOR','RELEASE_APP_PRIVATE_KEY','GH_TOKEN','GITHUB_TOKEN'))
            and env.get('CLIENT_RELEASE_IDENTITY','false')=='false', 'isolated CI pilot worker required')
    require(json.loads(env['BFP_PLAN'])==p, 'plan drift or different attempt; rerun the entire pilot')
    return p


def sha(path):
    require(path.is_file() and not path.is_symlink(), 'missing recipe input')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def image_identity(p, recipe, base_ref, base_id):
    require(IMAGE.fullmatch(base_id) and re.fullmatch(re.escape(BASE[p['arch']].split(':')[0])+r'@sha256:[0-9a-f]{64}',base_ref), 'invalid pinned base')
    return dict(schema='bfp-linux-image-key-v1', custom_sha=p['custom_sha'], upstream_sha=p['upstream_sha'],
                run_id=p['run_id'],run_attempt=p['run_attempt'], arch=p['arch'], base_ref=base_ref,base_id=base_id,
                install_sha256=sha(recipe/'install.sh'), dockerfile_template_sha256=sha(recipe/'Dockerfile'))


def inspect(ref):
    raw=subprocess.check_output(['docker','image','inspect',ref],text=True)
    result=json.loads(raw)
    require(isinstance(result,list) and len(result)==1 and IMAGE.fullmatch(result[0]['Id']), 'image inspect failed')
    return result[0]


def check_image(image, arch, expected_id):
    require(image.get('Id')==expected_id and image.get('Os')=='linux' and image.get('Architecture')==ARCH[arch], 'image ID or architecture mismatch')


def select(pool, key, mode, variant):
    """Pure admission: only a first Standard image from this exact job attempt."""
    require(mode in MODES and variant in ('standard','sos'), 'invalid pool consumer')
    if mode=='fresh' or variant=='standard' or pool is None:
        return None
    require(variant=='sos' and mode=='paired', 'invalid pool consumer')
    require(pool.get('schema')=='bfp-linux-local-image-v1' and pool.get('producer')=='standard'
            and pool.get('key')==key and pool.get('key_digest')==digest(key)
            and isinstance(pool.get('image_id'),str) and IMAGE.fullmatch(pool['image_id']), 'pool identity mismatch')
    return pool['image_id']


def package_inventory(image_id):
    """Fingerprint installed Debian package versions, not mutable image tags."""
    require(IMAGE.fullmatch(image_id), 'invalid image identity')
    raw=subprocess.check_output(['docker','run','--rm','--network','none','--entrypoint','dpkg-query',
        image_id,'-W','-f=${binary:Package}\t${Version}\n'], timeout=60)
    require(0<len(raw)<=4*1024*1024, 'invalid dependency inventory size')
    rows=raw.decode('utf-8').splitlines()
    require(all(re.fullmatch(r'[^\s]+\t[^\s]+',r) for r in rows) and len(rows)==len(set(rows)), 'invalid package inventory')
    return digest(sorted(rows))


def prepare_image(recipe):
    p=worker_plan(); variant=os.environ['VARIANT']; require(variant in ('standard','sos'),'bad variant')
    require(recipe.resolve()==(ROOT/'.work/linux-recipe').resolve(), 'unexpected recipe path')
    work=ROOT/'.work/bfp'; work.mkdir(parents=True,exist_ok=True)
    require(not work.is_symlink() and work.resolve().is_relative_to(ROOT.resolve()), 'unsafe pilot workspace')
    pool_path=work/'image-pool.json'; base_path=work/'base.json'; report_path=work/(variant+'-image.json')
    require(not report_path.exists() and not report_path.is_symlink(), 'duplicate variant')
    started=time.monotonic()
    if variant=='standard':
        require(not base_path.exists() and not pool_path.exists(), 'stale local pool')
        subprocess.run(['docker','pull',BASE[p['arch']]],check=True,stdout=sys.stderr)
        base=inspect(BASE[p['arch']]); check_image(base,p['arch'],base['Id'])
        refs=[r for r in base.get('RepoDigests',[]) if r.startswith(BASE[p['arch']].split(':')[0]+'@')]
        require(len(refs)==1,'missing unique registry base digest')
        base_record={'base_ref':refs[0], 'base_id':base['Id']}
        base_path.write_text(json.dumps(base_record)+'\n')
    else:
        require(base_path.is_file() and not base_path.is_symlink(), 'standard base missing')
        base_record=json.loads(base_path.read_text())
    key=image_identity(p,recipe,**base_record)
    check_image(inspect(key['base_ref']),p['arch'],key['base_id'])
    pool=json.loads(pool_path.read_text()) if pool_path.is_file() and not pool_path.is_symlink() else None
    image_id=select(pool,key,p['mode'],variant)
    reused=image_id is not None
    if reused:
        check_image(inspect(image_id),p['arch'],image_id)
    else:
        # Exactly two reviewed inputs; no source, credential, compiler cache or
        # mutable dependency directory enters the image build context.
        with tempfile.TemporaryDirectory(prefix='bfp-image-') as tmp:
            d=Path(tmp); shutil.copyfile(recipe/'install.sh',d/'install.sh')
            template=recipe/'Dockerfile'
            require(template.read_text()==f"FROM {BASE[p['arch']]}\nCOPY install.sh /install.sh\nRUN bash /install.sh\n", 'unexpected Dockerfile template')
            (d/'Dockerfile').write_text(f"FROM {key['base_ref']}\nCOPY install.sh /install.sh\nRUN bash /install.sh\n")
            subprocess.run(['docker','build','--pull=false','--no-cache','--iidfile',str(d/'iid'),str(d)],check=True,stdout=sys.stderr)
            image_id=(d/'iid').read_text().strip(); require(IMAGE.fullmatch(image_id), 'invalid image build ID')
        check_image(inspect(image_id),p['arch'],image_id)
        if variant=='standard':
            pool_path.write_text(json.dumps(dict(schema='bfp-linux-local-image-v1',producer='standard',key=key,key_digest=digest(key),image_id=image_id))+'\n')
    inventory=package_inventory(image_id)
    tag=f"rustdesk-build-{p['arch']}-{variant}-{p['run_id']}"
    subprocess.run(['docker','tag',image_id,tag],check=True)
    check_image(inspect(tag),p['arch'],image_id)
    report_path.write_text(json.dumps(dict(schema='bfp-linux-image-observation-v1', key=key,key_digest=digest(key),
        variant=variant,image_id=image_id,reused=reused,seconds=round(time.monotonic()-started,3),
        dependency_inventory_sha256=inventory,build_recipe_sha256=sha(recipe/'build.sh'),release_eligible=False),indent=2)+'\n')
    print(image_id)


def summarize(p, directory):
    from scripts.ci.native_completion import verify
    images=[]; targets={}; manifests=set(); environments=[]
    for variant in ('standard','sos'):
        r=json.loads((directory/(variant+'-report.json')).read_text()); c=r['native_completion']; f=r['formal_source_evidence']; target=f"linux-{p['arch']}-{variant}"
        require(r.get('result')=='PASS' and r.get('release_eligible') is False and r.get('variant')==variant
                and c.get('run_attempt')==p['run_attempt'] and c.get('run_id')==p['run_id']
                and c.get('custom_sha')==p['custom_sha'] and c.get('upstream_sha')==p['upstream_sha'], 'missing independent target result')
        verify(c,target,f['formal_validation'],f['source_manifest_sha256'],r['packages'],max_attempt=p['run_attempt'])
        require(f['source_manifest_sha256'] not in manifests,'shared variant source manifest'); manifests.add(f['source_manifest_sha256'])
        image=json.loads((directory/(variant+'-image.json')).read_text()); k=image['key']
        require(image['schema']=='bfp-linux-image-observation-v1' and image['variant']==variant and image['release_eligible'] is False
                and image['key_digest']==digest(k) and all(k[x]==p[x] for x in ('custom_sha','upstream_sha','run_id','run_attempt','arch'))
                and isinstance(image['image_id'],str) and IMAGE.fullmatch(image['image_id'])
                and image['image_id']==c['tools']['docker_image'] and type(image['reused']) is bool
                and type(image['seconds']) in (int,float) and math.isfinite(image['seconds']) and image['seconds']>=0
                and all(isinstance(image.get(x),str) and HEX.fullmatch(image[x]) for x in ('dependency_inventory_sha256','build_recipe_sha256')), 'invalid image measurement')
        elapsed=json.loads((directory/(variant+'-timing.json')).read_text())
        require(type(elapsed) is int and elapsed>=0, 'invalid build duration')
        require(image['seconds']<=elapsed+1, 'image measurement exceeds inclusive build duration')
        targets[target]=dict(completion_sha256=digest(c), report_sha256=sha(directory/(variant+'-report.json')),build_seconds=elapsed)
        environments.append(dict(variant=variant, **{x:c[x] for x in ('runner_os','runner_arch','image_os','image_version')},
            tools={k:v for k,v in c['tools'].items() if k!='docker_image'}))
        images.append(image)
    require(set(targets)==set(p['targets']) and not images[0]['reused'] and images[1]['reused']==(p['mode']=='paired'), 'pilot coverage or reuse mismatch')
    require(images[0]['key']==images[1]['key'], 'dependency recipe or base drift between variants')
    if p['mode']=='paired':
        require(images[0]['image_id']==images[1]['image_id'],'paired image differs')
    return dict(schema='bfp-linux-pilot-result-v2',plan=p,result='PASS',targets=targets,images=images,environments=environments,
                image_builds=sum(not i['reused'] for i in images),release_eligible=False,cross_run_reusable=False,build_skip_authorized=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=('plan','image','verify-worker','summary'));a=parser.parse_args()
    if a.command=='plan':
        p=plan(os.environ,json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()));write_output('plan',p);write_output('runner',p['runner']);write_output('source_sha',p['upstream_sha']);return
    if a.command=='image':prepare_image(ROOT/'.work/linux-recipe');return
    p=worker_plan()
    if a.command=='summary':
        directory=ROOT/'.work/bfp'; (directory/'pilot-result.json').write_text(json.dumps(summarize(p,directory),indent=2)+'\n')

if __name__=='__main__':main()
