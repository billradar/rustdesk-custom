"""Local contracts for credential-free ordinary channel planning, not builds."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml

from scripts.ci import release_dryrun as drf
from scripts.ci.planner import digest, ROOT
from scripts.release import nightly, stable_lock
from scripts.upstream import patchsets

SHA = '95cca3f661f635b3cc85c04935fe8d96d8f432ef'
REPO = 'billradar/rustdesk-custom'


class ReleasePlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'resolved.json'
        ctx = patch.dict(os.environ, dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=REPO,
            GITHUB_REF='refs/heads/main', GITHUB_EVENT_NAME='workflow_dispatch',
            GITHUB_SHA='a'*40, GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='1',
            DRF_EXPECTED_UPSTREAM_SHA=SHA, DRF_EXPECTED_VERSION='1.5.3', DRF_EXPECTED_PATCHSET='v3',
            INCLUDE_WAYLAND='false', ANDROID_PRODUCTION_SIGNING_ENABLED='true'), clear=True)
        ctx.start(); self.addCleanup(ctx.stop)
        self.event = {'inputs': {'release_mode':'dry-run', 'formal_source_sha':''}}

    def caller(self, channel):
        os.environ['GITHUB_WORKFLOW_REF'] = REPO+'/.github/workflows/'+drf.CALLERS[channel]+'@refs/heads/main'

    def stable(self):
        self.caller('stable')
        result = stable_lock.create(dict(channel='stable', version='1.5.3', upstream_sha=SHA,
            upstream_tag='1.5.3', upstream_ref='1.5.3'), 'v3', self.path)
        os.environ.update(STABLE_LOCK_SHA256=result['lock_sha256'], EXPECTED_BUILD_IDENTITY=result['build_identity'])

    def nightly(self, *, separate=False, main_route=False):
        self.caller('nightly')
        os.environ['DRF_EXPECTED_WAYLAND'] = str(separate).lower()
        selection = patchsets.require_selection('1.5.3','v3',channel='nightly',source_sha=SHA)
        hashes = patchsets.verify('v3')['hashes']
        data = dict(channel='nightly', upstream_repository='rustdesk/rustdesk', upstream_sha=SHA,
                    upstream_ref=SHA, upstream_tag='', upstream_version='1.5.3', patchset='v3',
                    **selection, common_patch_hash=hashes['common'], sos_patch_hash=hashes['sos'],
                    wayland_generation='LEGACY', separate_wayland=separate,
                    wayland_policy_sha256=nightly.wayland_policy_hash(separate))
        if main_route:
            data.update(source_kind='main-route-plan', custom_repository_sha='a'*40, plan_id='b'*64,
                        main_route_run_id='70', main_route_run_attempt='1', build_signature='c'*64)
            self.event['inputs']['main_route_plan'] = '70:1:'+'b'*64
        else:
            data['official_run_id']='123'
        self.path.write_text(json.dumps(data))
        return data

    def check_plan(self,p,channel,n=15):
        self.assertEqual(p['schema'],'drf-release-plan-v1')
        self.assertEqual(p['channel'],channel)
        self.assertEqual(p['result'],'PLAN_READY')
        self.assertEqual(len(p['targets']),n)
        self.assertEqual(p['native_build'],'NOT_RUN')
        self.assertEqual(p['production_configuration'],'NOT_VERIFIED')
        for k in ('release_eligible','production_reusable','cross_run_reusable'):
            self.assertIs(p[k],False)
        self.assertEqual(p['plan_digest'],digest({k:v for k,v in p.items() if k!='plan_digest'}))
        self.assertEqual(p['run_id'],42)
        self.assertEqual(p['upstream_sha'],SHA)

    def test_stable_locked_plan_no_api(self):
        self.stable()
        with patch.object(stable_lock.channel,'api',side_effect=AssertionError('network forbidden')):
            self.check_plan(drf.make_plan('stable',self.path,self.event),'stable')
        self.path.write_text(self.path.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            drf.make_plan('stable',self.path,self.event)

    def test_nightly_legacy_matrix_and_distinct_wayland(self):
        for separate in (False,True):
            self.nightly(separate=separate)
            p=drf.make_plan('nightly',self.path,self.event)
            self.check_plan(p,'nightly',19 if separate else 15)
            self.assertEqual(sum('build_flavor' in r for r in p['targets']),4 if separate else 0)

    def test_nightly_head_plan(self):
        data=self.nightly()
        del data['official_run_id']
        data.update(source_kind='upstream-head', upstream_branch='master',wayland_generation='UNIFIED',
                    upstream_commit_url='https://github.com/rustdesk/rustdesk/commit/'+SHA)
        self.path.write_text(json.dumps(data))
        self.check_plan(drf.make_plan('nightly',self.path,self.event),'nightly')
        self.event['inputs']['expected_sha']='e'*40
        with self.assertRaisesRegex(ValueError,'HEAD dispatch mismatch'):
            drf.make_plan('nightly',self.path,self.event)

    def test_main_route_binding(self):
        data=self.nightly(separate=True,main_route=True)
        self.check_plan(drf.make_plan('nightly',self.path,self.event),'nightly',19)
        self.path.write_text(json.dumps(dict(data,plan_id='d'*64)))
        with self.assertRaisesRegex(ValueError,'Main Route discovery mismatch'):
            drf.make_plan('nightly',self.path,self.event)

    def test_identity_hash_and_legacy_drift_fail(self):
        data=self.nightly(separate=True)
        for changes in ({'common_patch_hash':'b'*64},{'upstream_sha':'b'*40},{'patchset':'v4'},
                        {'wayland_generation':'UNIFIED'},{'wayland_policy_sha256':'b'*64},
                        {'official_run_id':''},{'separate_wayland':False}):
            self.path.write_text(json.dumps(dict(data,**changes)))
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                drf.make_plan('nightly',self.path,self.event)

    def test_no_worker_secrets_or_release_context(self):
        self.stable()
        for key in ('RUSTDESK_KEY','RUSTDESK_PASSWORD','RELEASE_APP_PRIVATE_KEY','GH_TOKEN','BUILD_CONFIGURATION'):
            with self.subTest(key=key),patch.dict(os.environ,{key:'fixture-value'}),self.assertRaisesRegex(ValueError,'credential or worker'):
                drf.make_plan('stable',self.path,self.event)
        for change in ({'release_mode':'draft'},{'formal_source_sha':'a'*40}):
            with self.assertRaisesRegex(ValueError,'ordinary dry-run only'):
                drf.make_plan('stable',self.path,{'inputs':dict(self.event['inputs'],**change)})
        with patch.dict(os.environ,GITHUB_WORKFLOW_REF='wrong'),self.assertRaisesRegex(ValueError,'dispatch caller'):
            drf.make_plan('stable',self.path,self.event)

    def test_steps_precede_dedup_and_have_no_secret_expressions(self):
        for channel,filename in drf.CALLERS.items():
            workflow=yaml.safe_load((ROOT/'.github/workflows'/filename).read_text())
            steps=workflow['jobs']['resolve']['steps']
            found=[(i,s) for i,s in enumerate(steps) if 'scripts.ci.release_dryrun' in s.get('run','')]
            self.assertEqual(len(found),1)
            i,step=found[0]
            self.assertLess(i,next(j for j,s in enumerate(steps) if s.get('id')=='dedup'))
            condition = "inputs.release_mode == 'dry-run'"
            if channel == 'nightly':
                guard = "steps.resolve.outputs.dedup_state != 'RETIRED_PROFILE'"
                condition += ' && ' + guard
                self.assertEqual(next(s for s in steps if s.get('id')=='dedup')['if'], guard)
                self.assertIn("== 'RETIRED_PROFILE' && 'true'",workflow['jobs']['resolve']['outputs']['dedup_skip'])
            self.assertEqual(step['if'],condition)
            self.assertNotIn('secrets.',json.dumps(step))
            self.assertNotIn('GH_TOKEN',step['env'])
            self.assertEqual(steps[i+1]['with']['path'],'.work/drf-release-plan.json')
            self.assertEqual(steps[i+1]['if'],step['if'])
            self.assertEqual(workflow['permissions']['contents'],'read')
            self.assertIn('RUSTDESK_PASSWORD',workflow['jobs']['windows-build']['secrets'])


if __name__=='__main__':
    unittest.main()
