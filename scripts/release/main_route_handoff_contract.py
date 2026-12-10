"""Offline handoff contract tests; no upstream or release credentials."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.release import main_route_handoff as handoff
from scripts.upstream import main_route_receipt as route


class HandoffContract(unittest.TestCase):
    def setUp(self):
        self.plan = dict(schema='main-route-build-plan-v1',
                         upstream_repository='rustdesk/rustdesk', upstream_branch='master',
                         upstream_sha='a'*40, upstream_version='1.5.4',
                         custom_repository_sha='b'*40, patchset='v4', patch_revision=2,
                         patch_hashes={'common':'d'*64,'sos':'e'*64}, build_signature='c'*64,
                         wayland_generation='UNIFIED', separate_wayland=False,
                         wayland_policy_sha256='', release_mode='dry-run',
                         targets=[dict(id='linux-aarch64-standard',runner='ubuntu-22.04-arm',required=True)])
        self.plan_id = route.plan_digest(self.plan)
        self.receipt = dict(self.plan, schema='main-route-compatibility-v1',
                            decision='DRY_RUN_PLAN_READY', compatibility_result='PASS',
                            interface_review_result='success', reason='COMPATIBILITY_AND_POLICY_PASS',
                            custom_ref='refs/heads/main', workflow_run_id='123', workflow_run_attempt='2',
                            nightly_build_admitted=False, release_eligible=False, dispatch_enabled=False,
                            plan_id=self.plan_id, build_plan=self.plan)
        self.env = dict(GITHUB_REPOSITORY=handoff.REPO, GITHUB_REF='refs/heads/main',
                        GITHUB_WORKFLOW_REF=handoff.REPO+'/'+handoff.NIGHTLY+'@refs/heads/main',
                        GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_SHA='b'*40,
                        RELEASE_MODE='dry-run', FORCE_RETRY='false', INCLUDE_WAYLAND='false',
                        MAIN_ROUTE_PLAN='123:2:'+self.plan_id)
        self.run = dict(id=123, run_attempt=2, repository={'full_name':handoff.REPO},
                        head_repository={'full_name':handoff.REPO}, head_branch='main',
                        head_sha='b'*40, path=handoff.ROUTE, event='schedule',
                        status='completed', conclusion='success')
        self.meta = dict(revision=2, hashes=self.plan['patch_hashes'])

    def test_context_rejects_release_legacy_and_foreign_inputs(self):
        self.assertEqual(handoff.context(self.env), ('123','2',self.plan_id))
        for key, value in [('RELEASE_MODE','draft'),('GITHUB_REF','refs/heads/development'),
                           ('GITHUB_REPOSITORY','fork/repo'),('GITHUB_EVENT_NAME','pull_request'),
                           ('MAIN_ROUTE_PLAN','123:0:'+self.plan_id),('OFFICIAL_RUN_ID','42'),
                           ('FORCE_RETRY','true'),('INCLUDE_WAYLAND','true'),
                           ('FORMAL_SOURCE_SHA','a'*40),('ROUTER_EXPECTED_SHA','a'*40)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                handoff.context(dict(self.env, **{key:value}))

    def test_run_requires_current_successful_protected_route_attempt(self):
        handoff.validate_run(self.run,'123','2','b'*40)
        for key, value in [('run_attempt',3),('head_sha','f'*40),('head_branch','development'),
                           ('event','pull_request'),('path',handoff.NIGHTLY),
                           ('conclusion','failure'),('status','in_progress'),
                           ('head_repository',{'full_name':'fork/repo'})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                handoff.validate_run(dict(self.run, **{key:value}),'123','2','b'*40)

    def validate(self, data):
        return handoff.validate_receipt(data,'123','2',self.plan_id,'b'*40)

    def test_receipt_identity_and_patch_drift(self):
        with patch.object(handoff.patchsets,'verify',return_value=self.meta):
            self.assertEqual(self.validate(self.receipt),self.plan)
            for key, value in [('decision','BLOCKED'),('release_eligible',True),
                               ('dispatch_enabled',True),('nightly_build_admitted',True),
                               ('workflow_run_attempt','1'),('upstream_sha','f'*40)]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.validate(dict(self.receipt, **{key:value}))
            altered=copy.deepcopy(self.receipt)
            altered['build_plan']['targets'][0]['runner']='other'
            with self.assertRaisesRegex(ValueError,'digest mismatch'):
                self.validate(altered)
        with patch.object(handoff.patchsets,'verify',return_value=dict(self.meta,revision=3)):
            with self.assertRaisesRegex(ValueError,'patch bytes differ'):
                self.validate(self.receipt)

    def test_exact_attempt_download_and_no_execution_grant(self):
        name='main-route-compatibility-123-attempt-2'
        artifact=dict(name=name,expired=False,size_in_bytes=1000)
        with tempfile.TemporaryDirectory() as td:
            dest=Path(td)/'input'
            def download(args, **kwargs):
                self.assertIn(name,args)
                (dest/'main-route-compatibility.json').write_text(json.dumps(self.receipt))
            with patch.object(handoff,'api',side_effect=[self.run,{'artifacts':[artifact]},self.run]), \
                    patch.object(handoff.subprocess,'run',side_effect=download) as gh, \
                    patch.object(handoff.patchsets,'verify',return_value=self.meta):
                result=handoff.consume(self.env,dest)
            gh.assert_called_once()
            self.assertEqual(result['result'],'PASS')
            self.assertFalse(result['execution_enabled'])
            self.assertFalse(result['release_eligible'])

    def test_worker_inputs_preserve_plan_and_never_admit_candidate(self):
        from scripts.release import nightly, qualification
        handoff_data = dict(build_plan=self.plan, plan_id=self.plan_id,
                            main_route_run_id='123', main_route_run_attempt='2')
        selected = dict(profile='maintained', selected='v4', source_match=True,
                        fallback=False, compatibility_test_only=False, stable_allowed=True)
        with patch.object(handoff.patchsets, 'require_selection', return_value=selected), \
                patch.object(qualification, 'plan', return_value={'selected':self.plan['targets']}), \
                patch.object(nightly, 'wayland_policy_hash', return_value=''):
            data = handoff.worker_discovery(handoff_data)
            self.assertEqual(data['source_kind'], 'main-route-plan')
            self.assertEqual(data['plan_id'], self.plan_id)
            self.assertEqual(data['upstream_sha'], self.plan['upstream_sha'])
            self.assertNotIn('official_run_id', data)
            self.assertNotIn('official_run_url', data)
        with patch.object(handoff.patchsets, 'require_selection',
                          return_value=dict(selected, compatibility_test_only=True)):
            with self.assertRaisesRegex(ValueError, 'worker admission migration'):
                handoff.worker_discovery(handoff_data)

    def test_worker_rejects_matrix_drift(self):
        from scripts.release import qualification
        selected = dict(profile='maintained', selected='v4', source_match=True,
                        fallback=False, compatibility_test_only=False, stable_allowed=True)
        with patch.object(handoff.patchsets, 'require_selection', return_value=selected), \
                patch.object(qualification, 'plan', return_value={'selected':[]}):
            with self.assertRaisesRegex(ValueError, 'worker matrix'):
                handoff.worker_discovery(dict(build_plan=self.plan))

    def test_never_falls_back_to_previous_attempt(self):
        artifact=dict(name='main-route-compatibility-123-attempt-1',expired=False,size_in_bytes=1000)
        with tempfile.TemporaryDirectory() as td, \
                patch.object(handoff,'api',side_effect=[self.run,{'artifacts':[artifact]}]), \
                patch.object(handoff.subprocess,'run') as gh:
            with self.assertRaisesRegex(ValueError,'attempt artifact'):
                handoff.consume(self.env,Path(td)/'input')
            gh.assert_not_called()


if __name__ == '__main__':
    unittest.main()
