"""Same-run pre-execution evidence, explicitly not build authorization."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import yaml

from scripts.ci import release_execution as execution, release_dryrun as drf
from scripts.ci.planner import digest, ROOT
from scripts.ci.contracts import test_release_dryrun as fixtures


class ReleaseExecutionTests(unittest.TestCase):
    # Reuse fixture helpers without inheriting duplicate test cases.
    setUp = fixtures.ReleasePlanTests.setUp
    caller = fixtures.ReleasePlanTests.caller
    stable = fixtures.ReleasePlanTests.stable
    nightly = fixtures.ReleasePlanTests.nightly

    def receipt(self, channel):
        value=drf.make_plan(channel,self.path,self.event)
        p=self.path.parent/'receipt.json'
        p.write_text(json.dumps(value))
        names=drf.artifact_names(channel,value['run_id'],value['run_attempt'])
        os.environ.update(DRF_PLAN_ARTIFACT=names[0],DRF_RESOLVED_ARTIFACT=names[1],DRF_PLAN_DIGEST=value['plan_digest'])
        return p,value

    def check(self,channel,p):
        self.assertEqual(execution.verify(channel,'dry-run',self.event,p,self.path),'SAME_RUN_PLAN_VERIFIED_NO_BUILD_AUTHORITY')

    def test_exact_stable_and_nightly_plans(self):
        self.stable(); p,_=self.receipt('stable');self.check('stable',p)
        for separate in (False,True):
            self.nightly(separate=separate);p,_=self.receipt('nightly');self.check('nightly',p)

    def test_pinned_same_run_retry(self):
        self.stable();p,_=self.receipt('stable')
        os.environ['GITHUB_RUN_ATTEMPT']='3';self.check('stable',p)
        for k,v in [('GITHUB_RUN_ID','43'),('GITHUB_SHA','d'*40),('GITHUB_RUN_ATTEMPT','0'),('DRF_PLAN_ARTIFACT','drf-release-plan-42-attempt-4')]:
            with self.subTest(key=k),patch.dict(os.environ,{k:v}),self.assertRaises(ValueError):
                execution.verify('stable','dry-run',self.event,p,self.path)

    def test_missing_foreign_selectors_rejected_before_download(self):
        self.nightly();p,_=self.receipt('nightly')
        for k,v in [('DRF_PLAN_ARTIFACT',''),('DRF_PLAN_ARTIFACT','drf-release-plan-43-attempt-1'),('DRF_PLAN_DIGEST',''),('DRF_RESOLVED_ARTIFACT','nightly-discovery-42-attempt-2'),('DRF_RESOLVED_ARTIFACT','*'),('DRF_EXPECTED_UPSTREAM_SHA','')]:
            with self.subTest(key=k,value=v),patch.dict(os.environ,{k:v}),self.assertRaises(ValueError):
                execution.request('nightly','dry-run',self.event)
        self.assertEqual(execution.request('nightly','dry-run',self.event),1)
        p.unlink()
        with self.assertRaisesRegex(ValueError,'missing plan receipt'):
            execution.verify('nightly','dry-run',self.event,p,self.path)

    def test_recomputed_digest_cannot_shrink_or_promote_plan(self):
        self.nightly(separate=True);p,value=self.receipt('nightly')
        for change in ({'targets':value['targets'][:-1]}, {'release_eligible':True}, {'cross_run_reusable':True}, {'native_build':'PASS'}, {'recipe_digest':'d'*64}, {'run_id':43}, {'upstream_sha':'b'*40}):
            altered=dict(value,**change)
            altered['plan_digest']=digest({k:v for k,v in altered.items() if k!='plan_digest'})
            p.write_text(json.dumps(altered))
            with self.subTest(change=change),patch.dict(os.environ,DRF_PLAN_DIGEST=altered['plan_digest']),self.assertRaisesRegex(ValueError,'identity or target coverage'):
                execution.verify('nightly','dry-run',self.event,p,self.path)
        p.write_text(json.dumps(value));self.check('nightly',p)
        self.path.write_text(self.path.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'identity or target coverage'):
            execution.verify('nightly','dry-run',self.event,p,self.path)

    def test_draft_has_no_dryrun_authority(self):
        self.stable();self.event['inputs']['release_mode']='draft'
        self.assertEqual(execution.verify('stable','draft',self.event),'EXISTING_DRAFT_GATES_REQUIRED')
        for k,v in [('DRF_PLAN_DIGEST','b'*64),('DRF_PLAN_ARTIFACT','plan'),('RUSTDESK_PASSWORD','fixture')]:
            with self.subTest(key=k),patch.dict(os.environ,{k:v}),self.assertRaises(ValueError):
                execution.verify('stable','draft',self.event)
        with patch.dict(os.environ,GITHUB_REF='refs/heads/development',GITHUB_WORKFLOW_REF=fixtures.REPO+'/.github/workflows/tag.yml@refs/heads/development'),self.assertRaisesRegex(ValueError,'requires main'):
            execution.verify('stable','draft',self.event)
        self.event['inputs']['main_route_plan']='not-a-draft'
        with self.assertRaisesRegex(ValueError,'no Main Route'):
            execution.verify('stable','draft',self.event)

    def test_cli_emits_exact_attempt_selectors(self):
        self.stable();event=self.path.parent/'event.json';event.write_text(json.dumps(self.event));out=self.path.parent/'output';receipt=self.path.parent/'receipt.json'
        env=dict(os.environ,GITHUB_EVENT_PATH=str(event),GITHUB_OUTPUT=str(out))
        r=subprocess.run([sys.executable,'-m','scripts.ci.release_dryrun','--channel','stable','--resolved',str(self.path),'--output',str(receipt)],cwd=ROOT,env=env,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        plan=json.loads(receipt.read_text());self.assertEqual(dict(x.split('=',1) for x in out.read_text().splitlines()),{'digest':plan['plan_digest'],'artifact':'drf-release-plan-42-attempt-1','resolved_artifact':'stable-build-lock-42-1'})

    def test_both_channels_require_gate_before_workers_and_preserve_permissions(self):
        workflow=yaml.safe_load((ROOT/'.github/workflows/release-execution.yml').read_text())
        self.assertEqual(workflow['permissions'],{'contents':'read','actions':'read'})
        self.assertNotIn('secrets',workflow['on']['workflow_call'])
        self.assertNotIn('secrets.',json.dumps(workflow));self.assertNotIn('environment',workflow['jobs']['verify'])
        steps=workflow['jobs']['verify']['steps'];pre=next(i for i,s in enumerate(steps) if '--preflight' in s.get('run',''))
        downloads=[(i,s) for i,s in enumerate(steps) if 'download-artifact@' in s.get('uses','')]
        self.assertEqual(len(downloads),2)
        for i,s in downloads:
            self.assertGreater(i,pre);self.assertEqual(s['if'],"inputs.release_mode == 'dry-run'")
            self.assertNotIn('run-id',s['with']);self.assertNotIn('github-token',s['with'])
        for channel,filename in drf.CALLERS.items():
            jobs=yaml.safe_load((ROOT/'.github/workflows'/filename).read_text())['jobs']
            gate=jobs['release-execution'];self.assertEqual(gate['uses'],'./.github/workflows/release-execution.yml')
            self.assertNotIn('secrets',gate);self.assertIn('release-execution',jobs['prepare']['needs'])
            self.assertNotIn('always()',jobs['prepare'].get('if',''));self.assertEqual(gate['with']['channel'],channel)
            for lane in ('windows-build','platforms-build','android-build')+ (('wayland-build',) if channel=='nightly' else ()):
                self.assertIn('prepare',jobs[lane]['needs']);self.assertNotIn('always()',jobs[lane].get('if',''))


if __name__=='__main__':
    unittest.main()
