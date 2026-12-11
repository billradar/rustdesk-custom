import copy
import json
import unittest
from pathlib import Path
from scripts.ci.planner import plan,digest
from scripts.ci.native_scope import partition,verify_plan,cif_context
from test_planner import SHA

MATRIX=json.loads((Path(__file__).resolve().parents[3]/'metadata/platform/matrix.json').read_text())
class NativeScopeTests(unittest.TestCase):
    def p(self, paths):return plan(MATRIX,paths,event='pull_request',custom_sha=SHA)
    def test_full_actual_projection(self):
        g=verify_plan(self.p(['unknown']),MATRIX,SHA)
        self.assertEqual([len(g[k]) for k in ('package','linux','windows_arm64')],[9,4,2]);self.assertTrue(g['need_bridge'])
    def test_windows(self):
        g=verify_plan(self.p(['scripts/build/windows.sh']),MATRIX,SHA)
        self.assertEqual([len(g[k]) for k in ('package','linux','windows_arm64')],[2,0,2]);self.assertTrue(g['need_bridge'])
    def test_linux(self):
        g=verify_plan(self.p(['scripts/build/linux.sh']),MATRIX,SHA)
        self.assertEqual([len(g[k]) for k in ('package','linux','windows_arm64')],[0,4,0]);self.assertFalse(g['need_bridge'])
        self.assertEqual({r['target'] for r in g['linux']},{'x86_64-unknown-linux-gnu','aarch64-unknown-linux-gnu'})
    def test_android(self):
        g=verify_plan(self.p(['scripts/build/android.sh']),MATRIX,SHA)
        self.assertEqual([len(g[k]) for k in ('package','linux','windows_arm64')],[3,0,0]);self.assertFalse(g['need_bridge'])
    def test_sos(self):
        g=verify_plan(self.p(['patchsets/v4/sos/test.patch']),MATRIX,SHA)
        self.assertEqual([len(g[k]) for k in ('package','linux','windows_arm64')],[3,2,1]);self.assertTrue(g['need_bridge'])
    def test_unknown_disabled(self):
        for ids in ([],['ios-aarch64-standard'],['bad'],['linux-x86_64-standard']*2):
            with self.assertRaises(ValueError):partition(MATRIX,ids)
    def test_partial_full_denied(self):
        p=self.p(['unknown']);p['targets'].pop();p['plan_digest']=digest({k:v for k,v in p.items() if k!='plan_digest'})
        with self.assertRaises(ValueError):verify_plan(p,MATRIX,SHA)
    def test_matrix_or_sha_drift(self):
        p=self.p(['unknown']);m=copy.deepcopy(MATRIX);m['entries'][0]['runner']='bad'
        for a,b in ((m,SHA),(MATRIX,'2'*40)):
            with self.assertRaises(ValueError):verify_plan(p,a,b)
    def test_docs_no_native(self):
        with self.assertRaises(ValueError):verify_plan(self.p(['README.md']),MATRIX,SHA)
    def test_context(self):
        repo='billradar/rustdesk-custom';ref='refs/pull/7/merge'
        env={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':repo,'GITHUB_REF':ref,'GITHUB_WORKFLOW_REF':f'{repo}/.github/workflows/ci.yml@{ref}','BUILD_CHANNEL':'ci','BUILD_CONFIGURATION':'TEST ONLY','PATCHSET':'v4','GITHUB_EVENT_NAME':'pull_request','GITHUB_HEAD_REF':'refactor/cif-core'}
        event={'number':7,'pull_request':{'head':{'repo':{'full_name':repo},'ref':'refactor/cif-core'},'base':{'ref':'main'}}}
        self.assertTrue(cif_context(env,event))
        for k,v in [('BUILD_CHANNEL','stable'),('BUILD_CONFIGURATION','PRODUCTION'),('GITHUB_WORKFLOW_REF',f'{repo}/.github/workflows/tag.yml@{ref}'),('CLIENT_RELEASE_IDENTITY','true'),('CLIENT_PATCH_REVISION','1'),('BUILD_FLAVOR','unattended-wayland')]:
            self.assertFalse(cif_context({**env,k:v},event),k)
        foreign=copy.deepcopy(event);foreign['pull_request']['head']['repo']['full_name']='fork/repo'
        self.assertFalse(cif_context(env,foreign))
        for name, ref, expected in [('schedule','refs/heads/main',True),('schedule','refs/heads/dev',False),('workflow_dispatch','refs/heads/dev',True),('push','refs/heads/main',True)]:
            e={**env,'GITHUB_EVENT_NAME':name,'GITHUB_REF':ref,'GITHUB_WORKFLOW_REF':f'{repo}/.github/workflows/ci.yml@{ref}'}
            self.assertEqual(cif_context(e,{}),expected)
            if name=='workflow_dispatch':self.assertFalse(cif_context(e,{'inputs':{'automation_source':'upstream-stable-router'}}))
    def test_missing_plan_rejected_before_native_work(self):
        import os
        from unittest.mock import patch
        from scripts.ci.native_scope import native_inputs
        for value in ('','  '):
            with patch.dict(os.environ,{'CIF_PLAN':value,'LEGACY_INCLUDE_LINUX':'true'},clear=True):
                with self.assertRaisesRegex(ValueError,'explicit CIF/DRF plan required'):
                    native_inputs()

    def test_explicit_same_repo_stack_only(self):
        from scripts.ci.native_scope import STACK_EDGES
        repo='billradar/rustdesk-custom';ref='refs/pull/8/merge'
        for head,base in STACK_EDGES:
            env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=repo,GITHUB_REF=ref,GITHUB_WORKFLOW_REF=f'{repo}/.github/workflows/ci.yml@{ref}',BUILD_CHANNEL='ci',BUILD_CONFIGURATION='TEST ONLY',PATCHSET='v4',GITHUB_EVENT_NAME='pull_request',GITHUB_HEAD_REF=head,GITHUB_BASE_REF=base)
            event={'number':8,'pull_request':{'head':{'repo':{'full_name':repo},'ref':head},'base':{'repo':{'full_name':repo},'ref':base}}}
            self.assertTrue(cif_context(env,event))
            for change in ({'GITHUB_BASE_REF':'other'},{'BUILD_CHANNEL':'stable'},{'BUILD_CONFIGURATION':'PRODUCTION'},{'GITHUB_HEAD_REF':'random'}):
                self.assertFalse(cif_context(dict(env,**change),event))
            foreign=copy.deepcopy(event);foreign['pull_request']['base']['repo']['full_name']='fork/repo'
            self.assertFalse(cif_context(env,foreign))
            foreign=copy.deepcopy(event);foreign['pull_request']['base']['ref']='unreviewed'
            self.assertFalse(cif_context(dict(env,GITHUB_BASE_REF='unreviewed'),foreign))
if __name__=='__main__':unittest.main()
