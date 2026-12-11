"""Guard the optional same-Runner Standard/SOS desktop trial.

Shared: installed host tools, verified SDK distribution, reviewed helper and
ABI-compatible dependency archives. Source, SDK extraction, installed vcpkg
libraries and client outputs are separate for each variant. No package reuse.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from scripts.ci import bfp_pool
from scripts.ci.native_scope import active_context, verify_plan
from scripts.ci.planner import ROOT, digest
from scripts.ci.workflow import canonical_matrix, verify_identity


def require(ok,message):
    if not ok:
        raise ValueError('BFP_DESKTOP: '+message)


def verify_context(env):
    require(active_context() and env.get('BFP_DESKTOP_PAIR')=='true'
            and env.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and env.get('PLATFORM') in ('windows','macos')
            and env.get('VARIANT') in ('standard','sos')
            and not any(env.get(k) for k in ('GH_TOKEN','GITHUB_TOKEN','RELEASE_APP_PRIVATE_KEY','CARGO_TARGET_DIR')),
            'isolated desktop pair required')
    p=json.loads(env['CIF_PLAN'])
    verify_identity(p,custom_sha=env['GITHUB_SHA'],run_id=int(env['GITHUB_RUN_ID']),attempt=int(env['GITHUB_RUN_ATTEMPT']))
    g=verify_plan(p,canonical_matrix(),env['GITHUB_SHA'])
    selected=[r for k in ('package','windows_arm64') for r in g[k]
              if r['platform']==env['PLATFORM'] and r['arch']==env['PLATFORM_ARCH']]
    require(len(selected)==2 and {r['variant'] for r in selected}=={'standard','sos'}
            and all(r['runner']==env['EXPECTED_RUNNER'] for r in selected), 'both exact targets must be planned')
    require(bfp_pool.HOSTS[env['PLATFORM'],env['PLATFORM_ARCH']]==(env['RUNNER_OS'],env['RUNNER_ARCH']), 'host architecture mismatch')


def profile_identity(tree, env):
    from scripts.build.formal_validation import worker_identity
    worker_identity(tree)
    if (env['PLATFORM'],env['PLATFORM_ARCH'])==('windows','aarch64'):
        from scripts.build.windows_arm64_fixture import profile
        p=profile(tree)
    else:
        from scripts.platform.platform_adapter import check
        p,_=check(tree,env['PLATFORM'],env['PLATFORM_ARCH'],channel='ci')
    # SDK patches are common inputs, not a registry of current tool versions.
    # Both variants must independently satisfy the existing reviewed recipe.
    sdk_patch=bfp_pool.hash_inputs(tree,['.github/patches/flutter_3.24.4_dropdown_menu_enableFilter.diff'])
    return dict(profile_digest=digest(p), sdk_patch=sdk_patch,
                manifest=bfp_pool.hash_inputs(tree,['vcpkg.json','vcpkg-configuration.json']),
                vcpkg=p['vcpkg'])


def remove_native_dependencies(directory, expected, revision):
    require(directory.resolve()==expected.resolve() and directory.is_dir() and not directory.is_symlink(), 'unexpected vcpkg root')
    require(subprocess.check_output(['git','-C',str(directory),'rev-parse','HEAD'],text=True).strip()==revision, 'vcpkg checkout drift')
    require(not subprocess.check_output(['git','-C',str(directory),'status','--porcelain','--untracked-files=no'],text=True).strip(), 'modified vcpkg checkout')
    for name in ('installed','buildtrees','packages'):
        path=directory/name
        require(not path.is_symlink() and path.resolve()==directory.resolve()/name,'unsafe mutable dependency tree')
        if path.exists():shutil.rmtree(path)


def write_env(env, key, value):
    require('\n' not in str(value) and '\r' not in str(value),'invalid environment value')
    with open(env['GITHUB_ENV'],'a',encoding='utf-8') as out:out.write(f'{key}={value}\n')


def same_recipe(a,b):
    return all(a[k]==b[k] for k in ('profile_digest','sdk_patch','vcpkg'))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=('first','second'));a=parser.parse_args()
    env=os.environ;verify_context(env)
    tree=ROOT/'.work/native/source';work=ROOT/'.work/bfp-desktop'
    require(work.resolve()==work.absolute() and not work.is_symlink(),'unsafe pair directory')
    current=profile_identity(tree,env)
    record=work/'standard-profile.json'
    if a.mode=='first':
        require(env['VARIANT']=='standard','Standard must prepare first')
        work.mkdir(parents=True,exist_ok=False)
        record.write_text(json.dumps(current,sort_keys=True))
    else:
        require(env['VARIANT']=='sos' and record.is_file() and not record.is_symlink(),'missing Standard preparation')
        before=json.loads(record.read_text())
        require(same_recipe(before,current),'variant recipe drift; use independent workers')
        root=Path(env['VCPKG_ROOT'])
        expected=Path('C:/vcpkg') if env['PLATFORM']=='windows' else ROOT/'.work/vcpkg'
        remove_native_dependencies(root,expected,current['vcpkg'])
        # The native ABI cache is only shared when manifests match. Otherwise
        # isolate the new dependency build, without contaminating the first key.
        if before['manifest']!=current['manifest']:
            write_env(env,'VCPKG_BINARY_SOURCES','clear')
    pub=work/(env['VARIANT']+'-pub')
    pub.mkdir(exist_ok=False)
    write_env(env,'PUB_CACHE',pub)
    print('BFP paired '+env['VARIANT']+' recipe verified; private dependency workspace')


if __name__=='__main__':main()
