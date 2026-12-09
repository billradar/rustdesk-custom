#!/usr/bin/env python3
"""Offline contracts for the scheduled Stable router."""
import os
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.release import stable_router as router


class StableRouterContract(unittest.TestCase):
    def test_non_main_stable_dry_run_remains_available(self):
        import yaml
        root=Path(__file__).resolve().parents[2]
        jobs=yaml.safe_load((root/'.github/workflows/tag.yml').read_text())['jobs']
        steps=jobs['resolve']['steps']
        boundary=next(step for step in steps
                      if step.get('name')=='Validate Stable branch and mode boundary')
        self.assertIn('refs/heads/main',boundary['run'])
        self.assertIn('dry-run',boundary['run'])
        self.assertIn('exit 1',boundary['run'])
        gate=next(step for step in steps if step.get('id')=='dedup')
        self.assertEqual(gate['if'],"github.ref == 'refs/heads/main'")
        self.assertEqual(jobs['draft-preflight']['if'],
                         "needs.resolve.outputs.dedup_skip != 'true'")
        self.assertIn("github.ref == 'refs/heads/main'",jobs['draft']['if'])

    def test_force_checkbox_is_wired_from_router_to_build(self):
        import yaml
        root = Path(__file__).resolve().parents[2]
        router_yaml = yaml.safe_load((root/'.github/workflows/upstream-stable.yml').read_text())
        build_yaml = yaml.safe_load((root/'.github/workflows/tag.yml').read_text())
        for workflow in (router_yaml, build_yaml):
            option = workflow['on']['workflow_dispatch']['inputs']['force_retry']
            self.assertEqual(option['type'], 'boolean')
            self.assertIs(option['default'], False)
        self.assertIn('inputs.force_retry', router_yaml['jobs']['route']['env']['FORCE_RETRY'])
        gate = next(step for step in build_yaml['jobs']['resolve']['steps'] if step.get('id') == 'dedup')
        self.assertIn('inputs.force_retry', gate['env']['FORCE_RETRY'])
        with patch.object(router.subprocess, 'run') as run:
            router.dispatch('v1.5.1', force_retry=True)
        self.assertIn('force_retry=true', run.call_args.args[0])

    def test_force_router_passes_authorization_to_both_gates(self):
        source = dict(upstream_tag='v1.5.1', upstream_sha='a'*40, patchset='v2')
        with patch.dict(os.environ, {'GITHUB_REF':'refs/heads/main',
                                     'GITHUB_EVENT_NAME':'workflow_dispatch',
                                     'FORCE_RETRY':'true'}), \
             patch.object(router,'verify_context'), \
             patch.object(router,'discovery', return_value=source), \
             patch.object(router,'patch_hash',side_effect=['b'*64,'c'*64]), \
             patch.object(router,'workflow_runs',return_value=[]), \
             patch.object(router,'existing_build',return_value=False), \
             patch.object(router,'decide',return_value='RETRY') as decision, \
             patch.object(router,'dispatch') as dispatch:
            router.route()
        self.assertTrue(decision.call_args.kwargs['force_retry'])
        dispatch.assert_called_once_with('v1.5.1', force_retry=True)

    def test_trusted_context_is_required(self):
        base = dict(GITHUB_REPOSITORY=router.REPOSITORY, GITHUB_REF='refs/heads/main',
                    GITHUB_EVENT_NAME='schedule', GITHUB_SHA='a' * 40)
        for key, value in [('GITHUB_REPOSITORY', 'attacker/repo'),
                           ('GITHUB_REF', 'refs/heads/development'),
                           ('GITHUB_EVENT_NAME', 'pull_request'),
                           ('GITHUB_SHA', 'invalid')]:
            with self.subTest(key=key), patch.dict(os.environ, {**base, key: value}):
                with self.assertRaises(ValueError):
                    router.verify_context()

    def test_retry_budget_and_active_run(self):
        success = {'status': 'completed'}
        self.assertEqual(router.run_state([]), 'RETRY')
        self.assertEqual(router.run_state([success]), 'RETRY')
        self.assertEqual(router.run_state([success] * 3), 'EXHAUSTED')
        self.assertEqual(router.run_state([{'status': 'queued'}]), 'ACTIVE')

    def test_run_lookup_skips_any_active_same_source_configuration(self):
        identity = 'e' * 64
        rows = [
            {'display_title': 'Stable v1.5.1 / dry-run / wayland=false / android-signing=false',
             'head_branch': 'main', 'event': 'workflow_dispatch', 'status': 'queued'},
            {'display_title': 'Stable latest / release / wayland=true / android-signing=true',
             'head_branch': 'main', 'event': 'workflow_dispatch', 'status': 'in_progress'},
            {'display_title': 'Stable v1.5.0 / draft / wayland=true / android-signing=false',
             'head_branch': 'main', 'event': 'workflow_dispatch', 'status': 'in_progress'},
            {'display_title': 'Stable v1.5.1 / draft / wayland=true / android-signing=false',
             'head_branch': 'feature', 'event': 'workflow_dispatch', 'status': 'queued'},
        ]
        with patch.object(router, 'api', return_value={'workflow_runs': rows}):
            selected = router.workflow_runs('v1.5.1', identity)
        self.assertEqual(selected, [rows[1]])

    def test_dry_run_history_never_blocks_or_downloads_a_stable_lock(self):
        rows = [dict(display_title='Stable v1.5.1 / dry-run / wayland=true / android-signing=false',
                     head_branch='main', event='workflow_dispatch', id=i,
                     status=status, conclusion=conclusion)
                for i,(status,conclusion) in enumerate([
                    ('queued', None), ('in_progress', None),
                    ('completed', 'success'), ('completed', 'failure')], 20)]
        with patch.object(router, 'api', return_value={'workflow_runs': rows}), \
             patch.object(router, 'recorded_identity', side_effect=AssertionError('Dry-run lock downloaded')) as download:
            self.assertEqual(router.workflow_runs('v1.5.1','e'*64), [])
        download.assert_not_called()

    def test_stable_dry_run_bypasses_lite_before_lock_or_history(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'out'
            env=dict(GITHUB_REPOSITORY=router.REPOSITORY,GITHUB_REF='refs/heads/main',
                     GITHUB_EVENT_NAME='workflow_dispatch',RELEASE_MODE='dry-run',
                     GITHUB_OUTPUT=str(output))
            with patch.dict(os.environ, env), patch.object(router,'workflow_runs') as history:
                router.dedup()  # No .work/stable-lock.json exists.
            history.assert_not_called()
            self.assertIn('skip=false', output.read_text())

    def test_manual_stable_runs_are_deduplicated_by_actual_lock_when_completed(self):
        active={'display_title':'Stable v1.5.1 / draft / wayland=true / android-signing=false / identity=manual',
                'head_branch':'main','event':'workflow_dispatch','status':'in_progress'}
        completed=dict(active,status='completed',id=123)
        with patch.object(router, 'api', return_value={'workflow_runs':[active,completed]}), \
             patch.object(router, 'recorded_identity', return_value='e'*64):
            selected=router.workflow_runs('v1.5.1','e'*64)
        self.assertEqual(selected,[active,completed])

    def test_automatic_run_dedup_uses_recorded_identity_and_blocks_unknown_active(self):
        base = dict(display_title='Stable latest / draft / wayland=true / android-signing=false',
                    head_branch='main', event='workflow_dispatch', status='completed')
        matching, different, active = [dict(base, id=i) for i in (1, 2, 3)]
        active['status'] = 'queued'
        with patch.object(router, 'api', return_value={'workflow_runs': [matching, different, active]}), patch.object(router, 'recorded_identity', side_effect=['e'*64, 'f'*64]) as read:
            self.assertEqual(router.workflow_runs('v1.5.1', 'e'*64), [matching, active])
            self.assertEqual(read.call_count, 2)
        with patch.object(router, 'api', return_value={'workflow_runs': [matching]}), patch.object(router, 'recorded_identity', side_effect=ValueError('missing lock')):
            with self.assertRaisesRegex(ValueError, 'missing lock'):
                router.workflow_runs('v1.5.1', 'e'*64)

    def test_historical_lock_reads_latest_attempt_and_checks_run_binding(self):
        from scripts.release.stable_lock import SCHEMA
        data = dict(schema=SCHEMA, channel='stable', workflow_run='123',
                    custom_repository_sha='a'*40, upstream_sha='b'*40, version='1.5.3',
                    patchset='v3', common_patch_hash='c'*64, sos_patch_hash='d'*64,
                    wayland_included=True, wayland_policy_sha256='f'*64,
                    android_signing_enabled=False)
        data['build_identity'] = router.build_identity(data['upstream_sha'], 'v3', 'c'*64, 'd'*64,
            wayland_included=True, wayland_policy_sha256='f'*64, android_signing_enabled=False)
        def download(args, **kwargs):
            root = Path(args[args.index('--dir')+1])
            for attempt in (1, 2):
                folder = root / f'stable-build-lock-123-{attempt}'
                folder.mkdir()
                (folder/'stable-lock.json').write_text(json.dumps(data if attempt == 2 else {}))
            return SimpleNamespace(returncode=0)
        row = dict(id=123, head_sha='a'*40)
        with patch.object(router.subprocess, 'run', side_effect=download):
            self.assertEqual(router.recorded_identity(row),
                             router.lite_identity(data['upstream_sha'],
                                                  data['common_patch_hash'], data['sos_patch_hash']))
            data['dedup_state'] = 'ACTIVE'
            self.assertIsNone(router.recorded_identity(row))
            data.pop('dedup_state')
            with self.assertRaisesRegex(ValueError, 'provenance'):
                router.recorded_identity(dict(row, head_sha='e'*40))
        with patch.object(router.subprocess, 'run', return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(ValueError, 'unavailable'): router.recorded_identity(row)

    def test_retired_historical_lock_does_not_admit_a_new_legacy_build(self):
        from scripts.release.stable_lock import SCHEMA
        data = dict(schema=SCHEMA, channel='stable', workflow_run='123',
                    custom_repository_sha='a'*40, upstream_sha='b'*40, version='1.5.1',
                    patchset='v2', common_patch_hash='c'*64, sos_patch_hash='d'*64,
                    wayland_included=False, wayland_policy_sha256='', android_signing_enabled=False)
        data['build_identity'] = router.build_identity(data['upstream_sha'], 'v2', 'c'*64, 'd'*64,
            wayland_included=False, wayland_policy_sha256='', android_signing_enabled=False)
        def download(args, **kwargs):
            root = Path(args[args.index('--dir')+1]) / 'stable-build-lock-123-1'
            root.mkdir()
            (root/'stable-lock.json').write_text(json.dumps(data))
            return SimpleNamespace(returncode=0)
        row = dict(id=123, head_sha='a'*40, head_branch='main', event='workflow_dispatch',
                   status='completed', conclusion='success',
                   display_title='Stable latest / draft / wayland=false / android-signing=false')
        with patch.object(router.subprocess, 'run', side_effect=download):
            historical = router.recorded_identity(row)
            self.assertEqual(historical, router.lite_identity('b'*40, 'c'*64, 'd'*64))
            with patch.object(router, 'api', return_value={'workflow_runs':[row]}):
                self.assertEqual(router.workflow_runs('v1.5.3', 'e'*64), [])
                self.assertEqual(router.workflow_runs('v1.5.3', historical), [row])
            data['patchset']='v3'
            with self.assertRaisesRegex(ValueError, 'historical Stable patchset'):
                router.recorded_identity(row)
        for version in ('1.4.9','1.5.0','1.5.1'):
            with patch.object(router, 'choose_stable', return_value=dict(upstream_tag='v'+version,upstream_sha='b'*40,version=version)):
                with self.assertRaisesRegex(ValueError, 'Retired'):
                    router.discovery()

    def test_historical_profiles_never_fall_back_for_unknown_versions(self):
        for version,selected in [('1.4.9','v1'),('v1.5.0','v2'),('1.5.1','v2'),('1.5.3','v3')]:
            self.assertEqual(router._historical_patchset(version), selected)
        for version in ('1.5.2','1.5.4','garbage',''):
            with self.assertRaises(ValueError): router._historical_patchset(version)

    def test_existing_build_delegates_to_unified_preflight(self):
        data = {'channel': 'stable'}
        with patch.object(router, 'release_preflight', return_value={'build_needed': False}) as gate:
            self.assertTrue(router.existing_build(data))
            gate.assert_called_once_with(data)
        with patch.object(router, 'release_preflight', return_value={'build_needed': True}):
            self.assertFalse(router.existing_build(data))

    def test_same_version_changed_patchset_is_checked(self):
        with patch.object(router, 'verify_context'), \
             patch.object(router, 'discovery', return_value={'version':'1.5.0','upstream_tag':'v1.5.0',
                                                             'upstream_sha':'a'*40, 'patchset':'v2'}), \
             patch.object(router, 'existing_build', return_value=False), \
             patch.object(router, 'patch_hash', side_effect=['b'*64, 'c'*64]), \
             patch.object(router, 'workflow_runs', return_value=[]), \
             patch.object(router, 'dispatch') as dispatch:
            router.route()
        dispatch.assert_called_once_with('v1.5.0', force_retry=False)

    def test_dispatch_pins_official_tag_and_private_draft_mode(self):
        with patch.object(router.subprocess, 'run') as run:
            router.dispatch('v1.5.1')
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ['gh', 'workflow', 'run', 'tag.yml'])
        self.assertIn('--ref', args)
        self.assertIn('-f', args)
        self.assertIn('upstream_ref=v1.5.1', args)
        self.assertIn('release_mode=draft', args)
        self.assertFalse(any(x.startswith('include_wayland=') for x in args))
        self.assertIn('force_retry=false', args)
        self.assertFalse(any(x.startswith('expected_build_identity=') for x in args))
        self.assertTrue(run.call_args.kwargs['check'])

    def test_stable_direct_dispatch_skips_older_active_batch(self):
        lock = dict(channel='stable', workflow_run='20',
                    custom_repository_sha='a'*40, upstream_tag='v1.5.1',
                    upstream_sha='b'*40, common_patch_hash='c'*64, sos_patch_hash='d'*64)
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            old_dir = os.getcwd()
            try:
                os.chdir(td)
                Path('.work').mkdir()
                Path('.work/stable-lock.json').write_text(json.dumps(lock))
                env = dict(GITHUB_REPOSITORY=router.REPOSITORY, GITHUB_REF='refs/heads/main',
                           GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_RUN_NUMBER='20',
                           GITHUB_RUN_ID='20', GITHUB_SHA='a'*40, RELEASE_MODE='draft',
                           GITHUB_OUTPUT=str(Path(td)/'out'))
                with patch.dict(os.environ, env), patch.object(router, 'workflow_runs',
                     return_value=[{'status':'queued', 'conclusion':None}]) as history:
                    router.dedup()
                self.assertIn('skip=true', Path(td, 'out').read_text())
                self.assertEqual(json.loads(Path('.work/stable-lock.json').read_text())['dedup_state'], 'ACTIVE')
                self.assertEqual(history.call_args.kwargs['prior_run_number'], 20)
            finally:
                os.chdir(old_dir)

    def test_stable_release_dispatch_is_rejected_before_history_lookup(self):
        with patch.dict(os.environ,GITHUB_REPOSITORY=router.REPOSITORY,GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',RELEASE_MODE='release'),patch.object(router,'workflow_runs') as read:
            with self.assertRaisesRegex(ValueError,'mode'):router.dedup()
            read.assert_not_called()

if __name__ == '__main__':
    unittest.main()
