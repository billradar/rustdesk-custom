import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from scripts.ci import native_completion as nc
from scripts.ci.native_gate import summary
from scripts.ci.planner import ROOT


def fixture(platform='linux', arch='aarch64', variant='standard', attempt=2):
    marker={'custom_repository_sha':'a'*40,'upstream_sha':'b'*40,'workflow_run':'42','release_eligible':False}
    evidence={'formal_validation':marker,'source_manifest_sha256':'c'*64,'release_eligible':False,'variant':variant}
    report={'platform':platform,'architecture':arch,'variant':variant,'upstream_sha':'b'*40,
            'release_eligible':False,'formal_source_evidence':evidence,
            'packages':[{'name':'fixture.deb','bytes':123,'sha256':'d'*64}]}
    env={'BUILD_CHANNEL':'ci','FORMAL_VALIDATION':'true','GITHUB_SHA':'a'*40,'UPSTREAM_EXPECTED_SHA':'b'*40,
         'GITHUB_RUN_ID':'42','GITHUB_RUN_ATTEMPT':str(attempt),'RUNNER_OS':nc.OS[platform],
         'RUNNER_ARCH':'X64' if platform=='android' else nc.ARCH[arch],
         'ImageOS':'ubuntu22','ImageVersion':'20261210.1'}
    tools=dict.fromkeys(nc.tools_for(platform));tools.update(rustc='1.75.0',cargo='1.75.0',vcpkg_commit='e'*40)
    if platform=='linux':tools['docker_image']='sha256:'+'f'*64
    return report,env,tools,marker,evidence


class NativeCompletionTests(unittest.TestCase):
    def test_supported_worker_identities(self):
        for platform,arch in [('linux','aarch64'),('linux','x86_64'),('android','aarch64'),('android','armv7'),('android','x86_64'),('macos','aarch64'),('macos','x86_64'),('windows','aarch64'),('windows','x86_64')]:
            with self.subTest(platform=platform,arch=arch):
                r,e,t,m,s=fixture(platform,arch)
                c=nc.completion(r,platform,arch,'standard',e,t)
                self.assertEqual(len(nc.verify(c,c['target_id'],m,s['source_manifest_sha256'],r['packages'],max_attempt=3)),64)
                self.assertFalse(c['cross_run_reusable'])
                self.assertNotIn('GITHUB_SHA',c)

    def test_scope_and_attempt_rejections(self):
        r,e,t,m,s=fixture();c=nc.completion(r,'linux','aarch64','standard',e,t)
        for k,v in [('run_id',43),('run_attempt',4),('run_attempt',True),('target_id','linux-aarch64-sos'),('custom_sha','0'*40),('upstream_sha','0'*40),('runner_arch','X64'),('runner_os','Windows'),('source_manifest_sha256','0'*64),('package_inventory_sha256','0'*64),('release_eligible',True),('cross_run_reusable',True),('observation_scope','ATTESTED')]:
            with self.subTest(field=k),self.assertRaises(ValueError):nc.verify(dict(c,**{k:v}),c['target_id'],m,s['source_manifest_sha256'],r['packages'],max_attempt=3)
        bad=copy.deepcopy(r['packages']);bad[0]['sha256']='0'*64
        with self.assertRaises(ValueError):nc.verify(c,c['target_id'],m,s['source_manifest_sha256'],bad,max_attempt=3)

    def test_production_or_wrong_source_rejected(self):
        r,e,t,m,s=fixture()
        for change in ({'BUILD_CHANNEL':'stable'},{'FORMAL_VALIDATION':'false'},{'GITHUB_SHA':'9'*40},{'GITHUB_RUN_ID':'43'}):
            with self.assertRaises(ValueError):nc.completion(r,'linux','aarch64','standard',dict(e,**change),t)

    def test_missing_image_and_unsafe_metadata_rejected(self):
        r,e,t,m,s=fixture()
        for change in ({'docker_image':None},{'rustc':'arbitrary output with secrets'},{'vcpkg_commit':'not-a-commit'},{'extra':'value'}):
            with self.assertRaises(ValueError):nc.completion(r,'linux','aarch64','standard',e,dict(t,**change))

    def test_partial_probe_results_explicit(self):
        r,e,t,m,s=fixture('macos','x86_64')
        c=nc.completion(r,'macos','x86_64','standard',e,dict.fromkeys(t))
        self.assertTrue(all(x is None for x in c['tools'].values()))
        self.assertFalse(c['release_eligible']);self.assertFalse(c['cross_run_reusable'])
        with patch('subprocess.run',side_effect=FileNotFoundError):self.assertIsNone(nc.probe(['missing'],r'^(.*)$'))

    def test_base_summary_requires_completion_and_package_binding(self):
        r,e,t,m,s=fixture();target='linux-aarch64-standard'
        item=nc.completion(r,'linux','aarch64','standard',e,t)
        value=dict(schema='cif-native-base-v1',result='PASS',release_eligible=False,target_count=1,
                   formal_validation=m,variant_manifest_sha256={'standard':'c'*64},
                   targets={target:dict(source_manifest_sha256='c'*64,packages=r['packages'],native_completion=item)})
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,GITHUB_RUN_ATTEMPT='3'):
            p=Path(td)/'aggregate.json';p.write_text(json.dumps(value));self.assertEqual(summary(p,'base')['completions'][target]['run_attempt'],2)
            del value['targets'][target]['native_completion'];p.write_text(json.dumps(value))
            with self.assertRaises(ValueError):summary(p,'base')

    def test_workflow_collects_before_deletion(self):
        for file,job in [('dry-run.yml','package'),('dry-run.yml','windows-arm64-fixture'),('build-validation-linux.yml','native')]:
            steps=yaml.safe_load((ROOT/'.github/workflows'/file).read_text())['jobs'][job]['steps']
            obs=[i for i,s in enumerate(steps) if 'scripts.ci.native_completion' in s.get('run','')]
            self.assertEqual(len(obs),2 if file=='dry-run.yml' else 1)
            self.assertNotEqual(steps[obs[0]].get('if'),'always()')
            cleanup=next(i for i,s in enumerate(steps) if s.get('name','').startswith(('Remove installable','Delete fictional')))
            self.assertLess(obs[0],cleanup)
            if file=='dry-run.yml':
                self.assertEqual(steps[obs[1]]['id'],'pair-completion')
                self.assertIn("steps.pair-build.outcome == 'success'",steps[obs[1]]['if'])
                upload=next(i for i,s in enumerate(steps) if s.get('id')=='pair-report')
                second_cleanup=next(i for i,s in enumerate(steps) if s.get('name','').startswith('Remove paired source'))
                self.assertLess(cleanup,obs[1]);self.assertLess(obs[1],upload);self.assertLess(upload,second_cleanup)

if __name__=='__main__':unittest.main()
