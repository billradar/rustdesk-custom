import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml
from scripts.ci import bfp_linux as bfp, native_scope, native_completion as nc
from scripts.ci.planner import ROOT, digest
from test_native_completion import fixture

SOURCE='c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
REF='refs/heads/stack/cif-bfp-linux'
BASE_ID='sha256:'+'a'*64
IMAGE_ID='sha256:'+'f'*64


def context(arch='x86_64',mode='paired'):
    e=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=bfp.REPO,GITHUB_EVENT_NAME='workflow_dispatch',
           GITHUB_REF=REF,GITHUB_WORKFLOW_REF=f'{bfp.REPO}/.github/workflows/{bfp.WORKFLOW}@{REF}',
           GITHUB_SHA='a'*40,GITHUB_RUN_ID='42',GITHUB_RUN_ATTEMPT='2',BUILD_CHANNEL='ci',
           BUILD_CONFIGURATION='TEST ONLY',PATCHSET='v4',UPSTREAM_EXPECTED_SHA=SOURCE)
    return e,dict(inputs=dict(source_sha=SOURCE,arch=arch,mode=mode))


class BFPTests(unittest.TestCase):
    def test_explicit_manual_pair_and_full_matrix_unchanged(self):
        for a in bfp.BASE:
            e,event=context(a);p=bfp.plan(e,event)
            self.assertEqual(p['targets'],[f'linux-{a}-sos',f'linux-{a}-standard'])
            self.assertTrue(native_scope.cif_context(e,event))
            self.assertFalse(p['release_eligible']);self.assertFalse(p['cross_run_reusable'])
            from scripts.ci.dryrun_entry import make_plan
            with self.assertRaises(ValueError):make_plan(e,event)
        from scripts.ci.workflow import canonical_matrix
        from scripts.ci.planner import enabled_targets
        self.assertEqual(len(enabled_targets(canonical_matrix())),15)

    def test_wrong_context(self):
        e,event=context()
        for change in ({'GITHUB_EVENT_NAME':'pull_request'},{'GITHUB_REPOSITORY':'fork/repo'}, {'GITHUB_WORKFLOW_REF':'other'}, {'GITHUB_REF':'refs/heads/development'},{'GITHUB_RUN_ATTEMPT':'0'}):
            self.assertFalse(bfp.context(dict(e,**change),event))
        for changes in ({'source_sha':'b'*40},{'mode':'production'},{'arch':'armv7'},{'extra':'true'}):
            self.assertFalse(bfp.context(e,dict(inputs=dict(event['inputs'],**changes))))
        self.assertFalse(native_scope.cif_context(dict(e,BUILD_CONFIGURATION='PRODUCTION'),event))

    def test_worker_rejects_other_attempt_and_production(self):
        e,event=context();p=bfp.plan(e,event)
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'event.json';f.write_text(json.dumps(event))
            env=dict(e,GITHUB_EVENT_PATH=str(f),BFP_PLAN=json.dumps(p),BUILD_CONFIGURATION='CI_PACKAGE_TEST',FORMAL_VALIDATION='true',PLATFORM='linux',PLATFORM_ARCH='x86_64',RUNNER_OS='Linux',RUNNER_ARCH='X64',RUNNER_ENVIRONMENT='github-hosted',BFP_LINUX_PILOT='true')
            with patch.dict(os.environ,env,clear=True):self.assertEqual(bfp.worker_plan(),p)
            for change in ({'GITHUB_RUN_ATTEMPT':'3'},{'BUILD_CONFIGURATION':'PRODUCTION'},{'RUNNER_ENVIRONMENT':'self-hosted'},{'RUNNER_ARCH':'ARM64'},{'GITHUB_TOKEN':'secret'},{'CLIENT_RELEASE_IDENTITY':'true'}):
                with patch.dict(os.environ,dict(env,**change),clear=True),self.assertRaises(ValueError):bfp.worker_plan()

    def test_image_identity_is_exact_and_local(self):
        e,event=context();p=bfp.plan(e,event)
        with tempfile.TemporaryDirectory() as td:
            r=Path(td);(r/'install.sh').write_text('set -eu\n');(r/'Dockerfile').write_text('FROM image\n')
            key=bfp.image_identity(p,r,'amd64/ubuntu@sha256:'+'b'*64,BASE_ID)
            pool=dict(schema='bfp-linux-local-image-v1',producer='standard',key=key,key_digest=digest(key),image_id=IMAGE_ID)
            self.assertEqual(bfp.select(pool,key,'paired','sos'),IMAGE_ID)
            self.assertIsNone(bfp.select(pool,key,'fresh','sos'));self.assertIsNone(bfp.select(pool,key,'paired','standard'))
            for change in ({'run_id':43},{'run_attempt':3},{'custom_sha':'c'*40},{'arch':'aarch64'},{'base_id':'sha256:'+'c'*64},{'install_sha256':'0'*64}):
                with self.assertRaises(ValueError):bfp.select(pool,dict(key,**change),'paired','sos')
            (r/'install.sh').write_text('changed\n')
            with self.assertRaises(ValueError):bfp.select(pool,bfp.image_identity(p,r,key['base_ref'],BASE_ID),'paired','sos')
            with self.assertRaises(ValueError):bfp.image_identity(p,r,'ubuntu:latest',BASE_ID)
            with self.assertRaises(ValueError):bfp.select(dict(pool,key_digest='0'*64),key,'paired','sos')
            with self.assertRaises(ValueError):bfp.check_image(dict(Id=IMAGE_ID,Os='linux',Architecture='arm64'),'x86_64',IMAGE_ID)

    def populate(self,d,p):
        key={k:p[k] for k in ('custom_sha','upstream_sha','run_id','run_attempt','arch')}
        key.update(schema='bfp-linux-image-key-v1',base_ref='amd64/ubuntu@sha256:'+'b'*64,base_id=BASE_ID,install_sha256='c'*64,dockerfile_template_sha256='d'*64)
        for n,v in enumerate(('standard','sos')):
            r,e,t,m,f=fixture('linux',p['arch'],v,p['run_attempt']);m['upstream_sha']=r['upstream_sha']=e['UPSTREAM_EXPECTED_SHA']=p['upstream_sha']
            f['source_manifest_sha256']=str(n+1)*64;r['result']='PASS'
            m['workflow_run']=e['GITHUB_RUN_ID']=str(p['run_id']);t['cmake']='3.28.3'
            r['native_completion']=nc.completion(r,'linux',p['arch'],v,e,t)
            i=dict(schema='bfp-linux-image-observation-v1',key=key,key_digest=digest(key),variant=v,image_id=IMAGE_ID,reused=(n==1 and p['mode']=='paired'),seconds=2.0,dependency_inventory_sha256='1'*64,build_recipe_sha256='2'*64,release_eligible=False)
            (d/(v+'-report.json')).write_text(json.dumps(r));(d/(v+'-image.json')).write_text(json.dumps(i));(d/(v+'-timing.json')).write_text('60\n')

    def test_both_reports_required_and_no_build_skips(self):
        for mode in bfp.MODES:
            e,event=context(mode=mode);p=bfp.plan(e,event)
            with tempfile.TemporaryDirectory() as td:
                d=Path(td);self.populate(d,p);r=bfp.summarize(p,d)
                self.assertEqual(r['image_builds'],1 if mode=='paired' else 2)
                self.assertFalse(r['build_skip_authorized']);self.assertFalse(r['release_eligible'])
                f=d/'sos-report.json';original=f.read_text();f.unlink()
                with self.assertRaises(FileNotFoundError):bfp.summarize(p,d)
                f.write_text(original);x=json.loads(original);x['native_completion']['run_attempt']=1;f.write_text(json.dumps(x))
                with self.assertRaises(ValueError):bfp.summarize(p,d)
                f.write_text(original);i=d/'sos-image.json';x=json.loads(i.read_text());x['image_id']='sha256:'+'0'*64;i.write_text(json.dumps(x))
                with self.assertRaises(ValueError):bfp.summarize(p,d)

    def test_fresh_control_also_requires_same_dependency_recipe(self):
        e,event=context(mode='fresh');p=bfp.plan(e,event)
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);self.populate(d,p)
            path=d/'sos-image.json';x=json.loads(path.read_text())
            x['key']['install_sha256']='0'*64;x['key_digest']=digest(x['key'])
            path.write_text(json.dumps(x))
            with self.assertRaisesRegex(ValueError,'dependency recipe or base drift'):
                bfp.summarize(p,d)

    def test_workflow_is_manual_only_and_metadata_only(self):
        w=yaml.safe_load((ROOT/'.github/workflows'/bfp.WORKFLOW).read_text())
        self.assertEqual(set(w['on']),{'workflow_dispatch'})
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertTrue(w['jobs']['prepare']['with']['formal_validation'])
        self.assertNotIn('secrets',str(w))
        steps=w['jobs']['paired']['steps'];upload=steps[-1]['with']['path'].splitlines()
        self.assertTrue(all(p.endswith('.json') for p in upload));self.assertIn('if-no-files-found',steps[-1]['with'])
        shell=(ROOT/'scripts/build/linux.sh').read_text();self.assertIn('build_image=$(python3 -m scripts.ci.bfp_linux image)',shell);self.assertIn('"$build_image" bash /recipe/build.sh',shell)
        pair=(ROOT/'scripts/build/bfp_linux_pair.sh').read_text();self.assertIn('git clone --no-hardlinks',pair);self.assertIn('VCPKG_BINARY_SOURCES=clear',pair)
        self.assertIn('sudo rm -rf -- .work/native',pair)

if __name__=='__main__':unittest.main()
