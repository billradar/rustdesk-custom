#!/usr/bin/env python3
"""Nightly must follow exact admitted official runs and never open production signing."""
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml
from scripts.release import nightly, qualification
ROOT = Path(__file__).resolve().parents[2]
CURRENT_V3 = "v3." + str(json.loads((ROOT / "patchsets/v3/patchset.json").read_text())["revision"])


def synthetic_reviewed_profile(test):
    # Existing synthetic dedup/run fixtures use placeholder SHA values. Bind
    # those fixture identities to the reviewed v3 policy; the separate source
    # routing contract exercises real and unknown SHA values without mocks.
    real = nightly.profile_for_version
    def fixture(version, channel='ci', source_sha=None):
        if version == '1.5.3' and source_sha in ('a'*40, 'b'*40, 'c'*40):
            source_sha = '95cca3f661f635b3cc85c04935fe8d96d8f432ef'
        return real(version, channel, source_sha=source_sha)
    mock = patch.object(nightly, 'profile_for_version', side_effect=fixture)
    mock.start(); test.addCleanup(mock.stop)


class NightlyTests(unittest.TestCase):
    def setUp(self):
        synthetic_reviewed_profile(self)
        # Older contracts use synthetic commits, not real upstream history.
        generation = patch.object(nightly, 'wayland_generation', return_value='LEGACY')
        generation.start()
        self.addCleanup(generation.stop)

    def run_fixture(self):
        return dict(status='completed', conclusion='success', head_branch='master', event='schedule',
                    path='.github/workflows/flutter-nightly.yml', head_repository={'full_name':nightly.OFFICIAL},
                    head_sha='b'*40, id=17, html_url='https://github.com/rustdesk/rustdesk/actions/runs/17')

    def discover(self, run, version='1.5.3', pinned='17', allow_skip=False):
        def api(path):
            if path == 'repos/'+nightly.OFFICIAL:
                return {'default_branch':'master'}
            if '/contents/' in path:
                self.assertIn('?ref='+'b'*40,path)
                return {'content':base64.b64encode(f'[package]\nversion="{version}"\n'.encode()).decode()}
            if path.endswith('/commits/master'):
                return {'sha':run['head_sha']}
            return run
        with patch.object(nightly,'api',side_effect=api):
            return nightly.discover(pinned, allow_retired_skip=allow_skip)

    def test_head_uses_active_patchset_for_archived_version(self):
        run = self.run_fixture()
        result = self.discover(run, '1.5.1', '', True)
        self.assertEqual(result['patchset'], 'v4')
        self.assertEqual(result['upstream_sha'], run['head_sha'])
        self.assertEqual(self.discover(run,'1.5.1','')['patchset'],'v4')

    def test_immutable_run_source_not_moving_nightly_tag(self):
        d=self.discover(self.run_fixture())
        self.assertEqual(d['upstream_sha'],'b'*40)
        self.assertEqual(d['upstream_ref'],d['upstream_sha'])
        self.assertEqual(d['upstream_tag'],'')
        self.assertEqual(d['patchset'],'v3')
        self.assertEqual(d['profile'], 'rd-1.5.3')
        self.assertFalse(d['compatibility_test_only'])

    def test_discovery_marks_unknown_version_as_test_only(self):
        d=self.discover(self.run_fixture(), version='1.5.4')
        self.assertEqual(d['upstream_ref'], 'b'*40)
        self.assertEqual(d['profile'], 'rd-1.5.5-ci-family')
        self.assertEqual(d['patchset'], 'v4')
        self.assertTrue(d['fallback'])
        self.assertTrue(d['compatibility_test_only'])
        self.assertFalse(d['stable_allowed'])

    def test_failed_running_foreign_or_wrong_workflow_is_blocked(self):
        for k,v in [('status','in_progress'),('conclusion','failure'),('head_branch','other'),
                    ('event','pull_request'),('path','.github/workflows/ci.yml'),
                    ('head_repository',{'full_name':'attacker/fork'}),('head_sha','nightly')]:
            r=self.run_fixture();r[k]=v
            with self.assertRaises(ValueError):self.discover(r)

    def signing_fixture(self):
        run = dict(self.run_fixture(), conclusion='failure', run_attempt=1)
        jobs = []
        for name in sorted(nightly._REQUIRED_UPSTREAM_JOBS | nightly._ALLOWED_SKIPS):
            jobs.append(dict(id=len(jobs)+100, run_id=17, run_attempt=1,
                             head_sha=run['head_sha'], status='completed',
                             name=nightly._NIGHTLY_PREFIX+name,
                             conclusion='skipped' if name in nightly._ALLOWED_SKIPS else 'success'))
        failed = next(j for j in jobs if j['name'].endswith('/ x86_64-pc-windows-msvc'))
        failed['conclusion'] = 'failure'
        failed['steps'] = [dict(name=n, status='completed', conclusion='success') for n in
                           ('Build rustdesk', 'Sign rustdesk files',
                            'Build self-extracted executable', 'Build msi')]
        failed['steps'].append(dict(name=nightly._FINAL_SIGN, status='completed', conclusion='failure'))
        return run, jobs, failed

    def signing_api(self, run, jobs, fallback=None):
        def api(path):
            if path == 'repos/'+nightly.OFFICIAL:
                return {'default_branch':'master'}
            if '/attempts/1/jobs?' in path:
                return {'jobs':jobs, 'total_count':len(jobs)}
            if '/contents/' in path:
                return {'content':base64.b64encode(b'[package]\nversion="1.5.3"\n').decode()}
            if '/workflows/' in path:
                self.assertIn('status=completed', path)
                return {'workflow_runs':[run]+([fallback] if fallback else [])}
            if path.endswith('/runs/17'):
                return run
            raise AssertionError(path)
        return api

    def test_official_final_signing_failure_admitted_by_router_and_resolve(self):
        run, jobs, failed = self.signing_fixture()
        with patch.object(nightly, 'api', side_effect=self.signing_api(run, jobs)):
            for pinned in ('17',):
                d = nightly.discover(pinned)
                self.assertEqual(d['upstream_sha'], run['head_sha'])
                self.assertEqual(d['official_admission'], 'WINDOWS_FINAL_SIGN_ONLY')
                self.assertEqual(d['official_run_attempt'], '1')
                self.assertEqual(d['official_failed_job_ids'], str(failed['id']))
                self.assertFalse(d['compatibility_test_only'])

    def test_unreviewed_failures_missing_jobs_and_wrong_identity_fail_closed(self):
        for scenario in ('compile', 'missing-build', 'missing-bridge', 'other-failure',
                         'cancelled', 'wrong-run', 'duplicate', 'unexpected-skip', 'no-failure'):
            run, jobs, failed = self.signing_fixture()
            if scenario == 'compile':
                failed['steps'][0]['conclusion'] = 'failure'
            elif scenario == 'missing-build':
                failed['steps'].pop(0)
            elif scenario == 'missing-bridge':
                jobs.remove(next(j for j in jobs if '/ generate-bridge /' in j['name']))
            elif scenario == 'other-failure':
                next(j for j in jobs if j['name'].endswith('/ aarch64-apple-darwin'))['conclusion'] = 'failure'
            elif scenario == 'cancelled':
                failed['conclusion'] = 'cancelled'
            elif scenario == 'wrong-run':
                failed['run_id'] = 18
            elif scenario == 'duplicate':
                jobs.append(dict(failed))
            elif scenario == 'unexpected-skip':
                next(j for j in jobs if j['name'].endswith('/ aarch64-apple-darwin'))['conclusion'] = 'skipped'
            elif scenario == 'no-failure':
                failed['conclusion'] = 'success'
            with self.subTest(scenario=scenario), patch.object(nightly, 'api', side_effect=self.signing_api(run, jobs)):
                with self.assertRaises(ValueError):
                    nightly.discover('17')

    def test_head_scope(self):
        from scripts.build import nightly_head
        with tempfile.TemporaryDirectory() as td:
            event=Path(td)/'event.json'
            env=dict(GITHUB_REF='refs/heads/main',GITHUB_REPOSITORY='example/repo',
                     GITHUB_WORKFLOW_REF='example/repo/.github/workflows/nightly.yml@refs/heads/main',
                     GITHUB_EVENT_NAME='workflow_dispatch',BUILD_CHANNEL='nightly',
                     GITHUB_EVENT_PATH=str(event),UPSTREAM_EXPECTED_SHA='a'*40)
            event.write_text(json.dumps(dict(inputs=dict(release_mode='draft'))))
            self.assertTrue(nightly_head.active('a'*40,env=env))
            self.assertFalse(nightly_head.active('b'*40,env=env))
            for change in (dict(BUILD_CHANNEL='stable'),dict(FORMAL_VALIDATION='true'),
                           dict(GITHUB_EVENT_NAME='pull_request'),dict(GITHUB_WORKFLOW_REF='other')):
                self.assertFalse(nightly_head.active(env=dict(env,**change)))
            for key in ('official_run_id','formal_source_sha','main_route_plan'):
                event.write_text(json.dumps(dict(inputs={'release_mode':'draft',key:'1'})))
                self.assertFalse(nightly_head.active(env=env))

    def test_latest_head_without_workflow_history(self):
        result = self.discover(self.run_fixture(), '1.5.5', pinned='')
        self.assertEqual(result['source_kind'], 'upstream-head')
        with patch.object(nightly,'api',side_effect=AssertionError('no compare API for HEAD')):
            self.assertEqual(nightly.build_generation(result),'UNIFIED')
        self.assertEqual(result['upstream_sha'], 'b'*40)
        self.assertNotIn('official_run_id',result)
        self.assertEqual(result['patchset'],'v4')
        nightly.require_nightly_build_profile(result)
        for change in (dict(upstream_branch='other'),dict(official_run_id='12'),
                       dict(upstream_commit_url='https://example.org'),dict(upstream_ref='master')):
            with self.assertRaises(ValueError):
                nightly.head_context(dict(result,**change))

    def test_signing_admission_rejects_incomplete_job_inventory_and_changed_attempt(self):
        run, jobs, failed = self.signing_fixture()
        original = self.signing_api(run, jobs)
        for scenario in ('incomplete', 'changed-attempt'):
            def api(path):
                if scenario == 'incomplete' and '/attempts/1/jobs?' in path:
                    return {'jobs':jobs, 'total_count':len(jobs)+1}
                if scenario == 'changed-attempt' and path.endswith('/runs/17'):
                    return dict(run, run_attempt=2)
                return original(path)
            with self.subTest(scenario=scenario), patch.object(nightly, 'api', side_effect=api):
                self.assertIsNone(nightly.official_admission(run))

    def test_dedup_and_bounded_retries(self):
        data=dict(upstream_sha='b'*40,patchset='v3',common_patch_hash='c'*64,
                  sos_patch_hash='d'*64,wayland_policy_sha256='e'*64)
        identity=nightly.nightly_identity(data,'draft')
        row=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+' / draft / wayland=true / android-signing=false',
                 _upstream_sha='b'*40, _nightly_identity=identity, head_sha='a'*40, event='workflow_dispatch',
                 head_branch='main', status='completed', conclusion='failure', id=21)
        state=lambda rows, build_id=identity:nightly.route_state(rows,build_id,upstream_sha=data['upstream_sha'])
        self.assertEqual(state([]),'RETRY')
        self.assertEqual(state([row]*3),'EXHAUSTED')
        self.assertEqual(state([dict(row,conclusion='success')]),'SUCCESS')
        self.assertEqual(state([dict(row,status='queued')]),'ACTIVE')
        # A different custom commit or official run ID does not change patch identity.
        self.assertEqual(state([dict(row,head_sha='f'*40,id=22,conclusion='success')]),'SUCCESS')
        self.assertEqual(state([dict(row,_upstream_sha='c'*40)]),'RETRY')
        changed_patch=dict(data,common_patch_hash='f'*64)
        self.assertEqual(state([row],nightly.nightly_identity(changed_patch)),'RETRY')
        self.assertEqual(nightly.nightly_identity(data),nightly.nightly_identity(dict(data,custom_repository_sha='f'*40)))
        # Mode/Wayland/signing do not change the two-input Lite identity.
        self.assertEqual(state([dict(row, conclusion='success', display_title=row['display_title'].replace('/ draft /','/ dry-run /'))]),'RETRY')
        self.assertEqual(state([dict(row, status='queued', display_title=row['display_title'].replace('/ draft /','/ dry-run /'))]),'RETRY')
        self.assertEqual(state([dict(row, conclusion='failure', display_title=row['display_title'].replace('/ draft /','/ dry-run /'))]*3),'RETRY')
        self.assertEqual(state([dict(row, conclusion='success', display_title=row['display_title'].replace('wayland=true','wayland=false'))]),'SUCCESS')
        self.assertEqual(nightly.nightly_identity(data, 'draft', 'true', 'false'),
                         nightly.nightly_identity(data, 'release', 'false', 'true'))
        self.assertEqual(nightly.route_state([dict(row,id=99)],identity,current_run_id='99'),'RETRY')

    def test_matching_run_without_discovery_fails_closed(self):
        suffix=' / draft / android-signing=false'
        unknown=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+suffix,
                     _upstream_sha='b'*40,_nightly_identity_unresolved=True,
                     event='workflow_dispatch',head_branch='main',status='completed',id=23)
        self.assertEqual(nightly.route_state([unknown], 'f'*64, upstream_sha='b'*40), 'UNKNOWN')
        active=dict(unknown,status='in_progress')
        self.assertEqual(nightly.route_state([active], 'f'*64, upstream_sha='b'*40), 'ACTIVE')
        other_source=dict(unknown,_upstream_sha='c'*40)
        self.assertEqual(nightly.route_state([other_source], 'f'*64, upstream_sha='b'*40), 'RETRY')

    def test_dry_run_history_does_not_read_discovery_or_count_as_unknown(self):
        rows=[dict(display_title='Nightly latest / '+'a'*40+
                   ' / dry-run / wayland=true / android-signing=false',
                   head_branch='main',event='workflow_dispatch',status=status,
                   conclusion=outcome,id=20+i)
              for i,(status,outcome) in enumerate([
                  ('queued',None),('in_progress',None),
                  ('completed','failure'),('completed','success')])]
        with patch.object(nightly,'source_sha_from_run',side_effect=AssertionError('Dry-run SHA read')) as source, \
             patch.object(nightly,'discovery_from_run',side_effect=AssertionError('Dry-run discovery read')) as discovery:
            nightly.annotate_history(rows,'b'*40)
        source.assert_not_called()
        discovery.assert_not_called()
        self.assertEqual(nightly.route_state(rows,'c'*64,upstream_sha='b'*40),'RETRY')

    def test_legacy_run_titles_recover_source_sha(self):
        old=dict(display_title='Nightly 17 / '+'a'*40+' / draft / wayland=true')
        with patch.object(nightly,'discover',return_value={'upstream_sha':'b'*40}):
            self.assertEqual(nightly.source_sha_from_run(old),'b'*40)
        modern=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+' / draft / wayland=true / android-signing=false')
        self.assertEqual(nightly.source_sha_from_run(modern),'b'*40)

    def test_prior_history_ignores_later_queued_run(self):
        current=dict(id=10,run_number=10)
        later=dict(id=11,run_number=11,status='queued')
        self.assertEqual(nightly.prior_history([current,later],'10'),[])
        with self.assertRaisesRegex(ValueError,'missing from workflow history'):
            nightly.prior_history([later],'10')

    def test_unresolvable_legacy_official_run_does_not_abort_history(self):
        row=dict(display_title='Nightly 17 / '+'a'*40+' / draft / wayland=true')
        with patch.object(nightly,'discover',side_effect=ValueError('missing run')):
            self.assertEqual(nightly.source_sha_from_run(row),'')

    def test_annotate_marks_runs_without_discovery_as_unresolved(self):
        row=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+' / draft / wayland=true / android-signing=false',
                 event='workflow_dispatch',head_branch='main',id=21)
        with patch.object(nightly,'source_sha_from_run',return_value='b'*40), \
             patch.object(nightly,'discovery_from_run',return_value=None):
            nightly.annotate_history([row], 'b'*40)
        self.assertTrue(row['_nightly_identity_unresolved'])

    def test_legacy_latest_without_discovery_stops_retries_conservatively(self):
        row=dict(display_title='Nightly latest / '+'a'*40+' / draft / wayland=true / android-signing=false',
                 event='workflow_dispatch',head_branch='main',status='completed',id=21)
        with patch.object(nightly,'source_sha_from_run',return_value=''), \
             patch.object(nightly,'discovery_from_run',return_value=None):
            nightly.annotate_history([row], 'b'*40)
        self.assertTrue(row['_nightly_identity_unresolved'])
        self.assertEqual(nightly.route_state([row],'f'*64,upstream_sha='b'*40), 'UNKNOWN')

    def test_manual_dedup_skips_active_or_successful_batch(self):
        env=dict(GITHUB_REPOSITORY='example/rustdesk-custom',GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',
                 GITHUB_RUN_ID='99',GITHUB_SHA='a'*40,UPSTREAM_EXPECTED_SHA='b'*40,
                 UPSTREAM_VERSION='1.5.3',PATCHSET='v3',RELEASE_MODE='draft',INCLUDE_WAYLAND='true')
        row=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+' / draft / wayland=true / android-signing=false',
                 _upstream_sha='b'*40,head_sha='a'*40,event='workflow_dispatch',head_branch='main',
                 status='completed',conclusion='success',id=21)
        current=dict(display_title='Nightly '+'b'*40+' / '+'a'*40+' / draft / wayland=true / android-signing=false',
                     head_sha='a'*40,event='workflow_dispatch',head_branch='main',
                     status='in_progress',conclusion='',id=99,run_number=12)
        row['run_number']=11
        artifact=dict(upstream_sha='b'*40,patchset='v3',common_patch_hash=nightly.patch_hash('common','v3'),
                      sos_patch_hash=nightly.patch_hash('sos','v3'),
                      wayland_policy_sha256=nightly.wayland_policy_hash(True))
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,dict(env,GITHUB_OUTPUT=str(Path(td)/'out'))), \
             patch.object(nightly,'api',return_value={'workflow_runs':[row,current]}), \
             patch.object(nightly,'discovery_from_run',return_value=artifact):
            nightly.dedup()
            self.assertIn('skip=true',(Path(td)/'out').read_text())

    def test_dedup_rejects_test_only_even_in_dry_run_before_history(self):
        env=dict(GITHUB_REPOSITORY='example/repo', GITHUB_REF='refs/heads/main',
                 GITHUB_EVENT_NAME='workflow_dispatch', RELEASE_MODE='dry-run',
                 UPSTREAM_EXPECTED_SHA='b'*40, UPSTREAM_VERSION='1.5.4', PATCHSET='v4')
        with patch.dict(os.environ, env), patch.object(nightly, 'api') as history:
            with self.assertRaisesRegex(ValueError, 'Compatibility-test-only'):
                nightly.dedup()
        history.assert_not_called()

    def test_manual_and_scheduled_entrypoints_both_resolve_latest(self):
        fixture = {'upstream_sha': 'b'*40, 'upstream_version': '1.5.3', 'patchset': 'v3'}
        for mode, event in [('resolve', 'workflow_dispatch'), ('route', 'schedule'), ('route', 'workflow_dispatch')]:
            with self.subTest(mode=mode, event=event), patch.dict(os.environ, GITHUB_EVENT_NAME=event), patch.object(nightly, 'discover', return_value=dict(fixture)) as discover, patch.object(nightly, 'save') as save, patch.object(nightly, 'route') as route:
                nightly.main([mode])
                discover.assert_called_once_with(**({'allow_retired_skip': True} if mode == 'route' else {}))
                save.assert_called_once_with(fixture)
                self.assertEqual(route.call_count, int(mode == 'route'))

    def test_auto_wayland_and_historical_titles(self):
        for value in ('', 'auto', 'true', 'false'):
            title = 'Nightly latest / ' + 'a'*40 + ' / dry-run' + (' / wayland=' + value if value else '') + ' / android-signing=false'
            self.assertTrue(nightly.is_dry_run(dict(display_title=title)))
            self.assertFalse(nightly.is_dry_run(dict(display_title=title.replace('dry-run','draft'))))
        for generation in ('LEGACY', 'UNIFIED'):
            with patch.object(nightly, 'wayland_generation', return_value=generation), patch.object(nightly,'write_discovery') as write:
                nightly.save(dict(upstream_sha='a'*40))
                self.assertEqual(write.call_args.args[0]['separate_wayland'], generation=='LEGACY')

    def test_retired_manual_dry_run_stops_before_build(self):
        data = dict(dedup_state='RETIRED_PROFILE', build_needed=False, skip_reason='Retired Patchset v2')
        with patch.dict(os.environ, RELEASE_MODE='dry-run', OFFICIAL_RUN_ID='', UPSTREAM_EXPECTED_SHA='',
                        NIGHTLY_DISPLAY_LABEL='', MAIN_ROUTE_PLAN='', GITHUB_STEP_SUMMARY=''), patch.object(
                nightly,'discover',return_value=data) as discover, patch.object(nightly,'write_discovery') as write, patch.object(
                nightly,'save') as save, patch.object(nightly,'require_nightly_build_profile') as admit:
            nightly.main(['resolve'])
            discover.assert_called_once_with(allow_retired_skip=True)
            write.assert_called_once_with(data)
            save.assert_not_called()
            admit.assert_not_called()

    def test_unknown_nightly_version_only_schedules_exact_source_compatibility(self):
        from scripts.upstream.patchsets import profile_for_version
        selection = profile_for_version('1.5.4', 'nightly')
        data = dict(upstream_sha='b'*40, upstream_version='1.5.4',
                    patchset=selection['selected'], **selection)
        self.assertTrue(data['compatibility_test_only'])
        with patch.object(nightly, 'discover', return_value=data), \
             patch.object(nightly, 'save') as save, \
             patch.object(nightly, 'route') as dispatch:
            nightly.main(['route'])
        dispatch.assert_not_called()
        self.assertEqual(save.call_args.args[0]['dedup_state'], 'COMPATIBILITY_TEST_ONLY')
        self.assertFalse(save.call_args.args[0]['build_needed'])

    def test_manual_nightly_resolve_rejects_test_only_profile(self):
        fallback = dict(upstream_sha='b'*40, upstream_version='1.5.4', patchset='v4')
        with patch.dict(os.environ, OFFICIAL_RUN_ID='', UPSTREAM_EXPECTED_SHA='', NIGHTLY_DISPLAY_LABEL=''), \
             patch.object(nightly, 'discover', return_value=fallback), \
             patch.object(nightly, 'save') as save:
            with self.assertRaisesRegex(ValueError, 'Compatibility-test-only'):
                nightly.main(['resolve'])
        self.assertEqual(save.call_args.args[0]['dedup_state'], 'PROFILE_REJECTED')

    def test_router_refuses_test_only_or_retired_profile_before_dispatch(self):
        env=dict(GITHUB_REPOSITORY='example/repo', GITHUB_REF='refs/heads/main',
                 GITHUB_EVENT_NAME='schedule')
        with patch.dict(os.environ, env), patch.object(nightly, 'api') as history, \
             patch.object(nightly.subprocess, 'run') as dispatch:
            for version, patchset in (('1.5.4', 'v3'), ('1.5.1', 'v2'), ('1.5.3', 'v2')):
                with self.subTest(version=version), self.assertRaises(ValueError):
                    nightly.route(dict(upstream_version=version, patchset=patchset))
        history.assert_not_called()
        dispatch.assert_not_called()

    def test_boolean_discovery_outputs_are_valid_for_workflow_routing(self):
        with tempfile.TemporaryDirectory() as td, \
             patch.dict(os.environ, GITHUB_OUTPUT=str(Path(td)/'output'), INCLUDE_WAYLAND='false'):
            old_cwd=Path.cwd()
            try:
                os.chdir(td)
                nightly.save(dict(upstream_sha='b'*40, compatibility_test_only=True,
                                  build_needed=False))
            finally:
                os.chdir(old_cwd)
            output=(Path(td)/'output').read_text()
            self.assertIn('compatibility_test_only=true\n', output)
            self.assertIn('build_needed=false\n', output)

    def test_resolve_uses_router_pinned_official_run_and_sha(self):
        fixture = dict(upstream_sha='b'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='c'*64, sos_patch_hash='d'*64)
        env = dict(RELEASE_MODE='dry-run', OFFICIAL_RUN_ID='17', UPSTREAM_EXPECTED_SHA='b'*40,
                   NIGHTLY_DISPLAY_LABEL=nightly.display_label(fixture),
                   GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_ACTOR='github-actions[bot]')
        with patch.dict(os.environ, env), patch.object(nightly, 'discover', return_value=fixture) as discover, \
             patch.object(nightly, 'save') as save:
            nightly.main(['resolve'])
        discover.assert_called_once_with('17')
        save.assert_called_once_with(fixture)

    def test_resolve_rejects_manual_pinned_source(self):
        env = dict(RELEASE_MODE='dry-run', OFFICIAL_RUN_ID='17', UPSTREAM_EXPECTED_SHA='b'*40,
                   GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_ACTOR='bill')
        with patch.dict(os.environ, env), patch.object(nightly, 'discover') as discover, \
             patch.object(nightly, 'save') as save:
            with self.assertRaisesRegex(ValueError, 'restricted to the GitHub Actions router'):
                nightly.main(['resolve'])
        discover.assert_not_called()
        save.assert_not_called()

    def test_resolve_rejects_router_sha_mismatch(self):
        fixture = dict(upstream_sha='c'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='c'*64, sos_patch_hash='d'*64)
        env = dict(RELEASE_MODE='dry-run', OFFICIAL_RUN_ID='17', UPSTREAM_EXPECTED_SHA='b'*40,
                   NIGHTLY_DISPLAY_LABEL='', GITHUB_EVENT_NAME='workflow_dispatch',
                   GITHUB_ACTOR='github-actions[bot]')
        with patch.dict(os.environ, env), patch.object(nightly, 'discover', return_value=fixture), \
             patch.object(nightly, 'save') as save:
            with self.assertRaisesRegex(ValueError, 'router-pinned expected SHA'):
                nightly.main(['resolve'])
        save.assert_called_once()
        saved = save.call_args.args[0]
        self.assertEqual(saved['dedup_state'], 'DISPLAY_MISMATCH')
        self.assertEqual(saved['upstream_sha'], 'c'*40)

    def test_route_rejects_non_main_before_dispatch(self):
        with patch.dict(os.environ,GITHUB_REPOSITORY=nightly.REPO,GITHUB_REF='refs/heads/development',GITHUB_EVENT_NAME='workflow_dispatch'),patch.object(nightly,'api') as api:
            with self.assertRaises(ValueError):nightly.route({})
            api.assert_not_called()

    def test_route_dispatches_latest_successful_source(self):
        clone='example/rustdesk-custom'
        env=dict(GITHUB_REPOSITORY=clone,GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='schedule',GITHUB_SHA='a'*40)
        with patch.dict(os.environ,env),patch.object(nightly,'api',return_value={'workflow_runs':[]}),patch.object(nightly.subprocess,'run') as dispatch:
            nightly.route({'official_run_id':'17','upstream_version':'1.5.3',
                           'upstream_sha':'b'*40,'patchset':'v3',
                           'common_patch_hash':'c'*64,'sos_patch_hash':'d'*64})
            args=dispatch.call_args.args[0]
            self.assertFalse(any(arg.startswith('official_run_id=') for arg in args))
            self.assertIn('expected_sha=' + 'b'*40, args)
            self.assertIn('release_mode=draft',args)
            self.assertIn('force_retry=false',args)
            self.assertIn('display_label=' + nightly.display_label(
                dict(upstream_version='1.5.3', upstream_sha='b'*40, patchset='v3',
                     common_patch_hash='c'*64, sos_patch_hash='d'*64)), args)
            self.assertEqual(args[args.index('--repo')+1],clone)
            self.assertEqual(args[args.index('--ref')+1],'main')


    def test_nightly_display_label_and_verification(self):
        from scripts.release.coordinator_lite import patchset_sha256
        fixture = dict(upstream_sha='a'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='b'*64, sos_patch_hash='c'*64)
        rendered = nightly.display_label(fixture)
        self.assertEqual(rendered, ('1.5.3 / upstream=aaaaaaaa / patchset=v3@' +
                         patchset_sha256('b'*64, 'c'*64)[:8] + ' / build=' +
                         nightly.nightly_identity(fixture)[:8]))
        nightly.verify_display_label(fixture, rendered)
        nightly.verify_display_label(fixture, '')  # manual latest is unchanged
        with self.assertRaisesRegex(ValueError, 'display label disagrees'):
            nightly.verify_display_label(fixture, rendered.replace('upstream=aaaaaaaa', 'upstream=bbbbbbbb'))
        self.assertNotEqual(rendered, nightly.display_label(dict(fixture, common_patch_hash='d'*64)))

    def test_new_title_history_and_dry_run_compatibility(self):
        fixture = dict(upstream_sha='a'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='b'*64, sos_patch_hash='c'*64)
        title = ('Nightly ' + nightly.display_label(fixture) +
                 ' / draft / wayland=true / android-signing=false')
        row = dict(id=90, display_title=title, event='workflow_dispatch',
                   head_branch='main', status='completed', conclusion='success')
        with patch.object(nightly, 'source_sha_from_run', return_value='a'*40), \
             patch.object(nightly, 'discovery_from_run', return_value=fixture):
            nightly.annotate_history([row], 'a'*40)
        self.assertEqual(row['_nightly_identity'], nightly.nightly_identity(fixture))
        self.assertEqual(nightly.route_state([row], nightly.nightly_identity(fixture),
                                             upstream_sha='a'*40), 'SUCCESS')
        dry = dict(row, display_title=title.replace(' / draft / ', ' / dry-run / '))
        dry.pop('_nightly_identity')
        self.assertTrue(nightly.is_dry_run(dry))
        with patch.object(nightly, 'source_sha_from_run', side_effect=AssertionError('dry-run source read')), \
             patch.object(nightly, 'discovery_from_run', side_effect=AssertionError('dry-run artifact read')):
            nightly.annotate_history([dry], 'a'*40)
        self.assertNotIn('_nightly_identity', dry)
        forged = dict(row, display_title=title.replace('upstream=aaaaaaaa', 'upstream=bbbbbbbb'))
        forged.pop('_nightly_identity')
        with patch.object(nightly, 'source_sha_from_run', return_value='a'*40), \
             patch.object(nightly, 'discovery_from_run', return_value=fixture):
            nightly.annotate_history([forged], 'a'*40)
        self.assertTrue(forged['_nightly_identity_unresolved'])

    def test_new_title_full_sha_is_sourced_from_artifact(self):
        import json
        from pathlib import Path
        fixture = dict(upstream_sha='a'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='b'*64, sos_patch_hash='c'*64)
        title = ('Nightly ' + nightly.display_label(fixture) +
                 ' / draft / wayland=true / android-signing=false')
        def download(args, **kwargs):
            Path(args[args.index('--dir')+1], 'nightly-discovery.json').write_text(json.dumps(fixture))
            return nightly.subprocess.CompletedProcess(args, 0)
        from scripts.release import artifacts
        run=dict(id=90,run_attempt=2,repository={'full_name':nightly.repository()})
        listing={'artifacts':[{'name':'nightly-discovery-90-attempt-1'}]}
        with patch.object(artifacts,'api',side_effect=[run,listing]),patch.object(nightly.subprocess, 'run', side_effect=download):
            self.assertEqual(nightly.source_sha_from_run(dict(id=90, display_title=title)),
                             fixture['upstream_sha'])

    def test_mismatched_manual_display_fails_before_save(self):
        fixture = dict(upstream_sha='a'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='b'*64, sos_patch_hash='c'*64)
        with patch.dict(os.environ, {'NIGHTLY_DISPLAY_LABEL': 'invalid'}), \
             patch.object(nightly, 'discover', return_value=fixture), \
             patch.object(nightly, 'save') as save:
            with self.assertRaisesRegex(ValueError, 'display label disagrees'):
                nightly.main(['resolve'])
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0]['dedup_state'], 'DISPLAY_MISMATCH')

    def test_display_mismatch_is_not_a_failed_build_attempt(self):
        fixture = dict(upstream_sha='b'*40, upstream_version='1.5.3', patchset='v3',
                       common_patch_hash='c'*64, sos_patch_hash='d'*64,
                       dedup_state='DISPLAY_MISMATCH')
        old = dict(fixture, upstream_sha='a'*40)
        row = dict(id=77, display_title=('Nightly ' + nightly.display_label(old) +
                   ' / draft / wayland=true / android-signing=false'),
                   event='workflow_dispatch', head_branch='main', status='completed',
                   conclusion='failure')
        with patch.object(nightly, 'source_sha_from_run', return_value='b'*40), \
             patch.object(nightly, 'discovery_from_run', return_value=fixture):
            nightly.annotate_history([row], 'b'*40)
        self.assertTrue(row['_nightly_identity_skipped'])
        self.assertNotIn('_nightly_identity', row)
        self.assertNotIn('_nightly_identity_unresolved', row)
        self.assertEqual(nightly.route_state([row], nightly.nightly_identity(fixture),
                                             upstream_sha='b'*40), 'RETRY')

    def test_nightly_cannot_enter_stable_publication(self):
        with patch.object(qualification,'aggregate') as gate:
            with self.assertRaisesRegex(ValueError,'publish-stable.yml'):
                qualification._release(Path('.'),True,'nightly')
            gate.assert_not_called()

    def test_matrix_matches_tag_and_excludes_dedicated_flavors(self):
        self.assertEqual({r['id'] for r in qualification.plan('nightly')['selected']},
                         {r['id'] for r in qualification.plan('stable')['selected']})
        self.assertFalse(any('wayland' in r['id'] for r in qualification.plan('nightly')['selected']))

    def test_aggregate_rejects_stale_channel_and_run_before_qualification(self):
        env=dict(UPSTREAM_EXPECTED_SHA='b'*40,UPSTREAM_VERSION='1.5.3',PATCHSET='v3',GITHUB_SHA='a'*40,GITHUB_RUN_ID='9')
        discovery=dict(channel='nightly',upstream_sha='b'*40,upstream_version='1.5.3',patchset='v3',upstream_repository=nightly.OFFICIAL)
        info=dict(discovery,custom_repository_sha='a'*40,common_patch_hash=nightly.patch_hash('common','v3'),build_run='9',upstream_tag='')
        with tempfile.TemporaryDirectory() as td,patch.dict(os.environ,env),patch.object(qualification,'aggregate') as gate:
            root=Path(td);d=root/'discovery.json';d.write_text(json.dumps(discovery))
            for edit in [dict(channel='stable'),dict(build_run='8'),dict(custom_repository_sha='c'*40),dict(upstream_sha='c'*40),dict(upstream_tag='1.5.3')]:
                (root/'build-info.json').write_text(json.dumps(dict(info,**edit)))
                with self.assertRaises(ValueError):nightly.aggregate(root,d)
                gate.assert_not_called()

    def test_aggregate_rejects_test_only_profile_before_artifact_access(self):
        env=dict(UPSTREAM_EXPECTED_SHA='b'*40, UPSTREAM_VERSION='1.5.4', PATCHSET='v4',
                 RELEASE_MODE='dry-run')
        discovery=dict(channel='nightly', upstream_repository=nightly.OFFICIAL,
                       upstream_sha='b'*40, upstream_version='1.5.4', patchset='v4',
                       compatibility_test_only=False)
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, env), \
             patch.object(qualification, 'aggregate') as gate:
            d=Path(td)/'discovery.json';d.write_text(json.dumps(discovery))
            with self.assertRaisesRegex(ValueError, 'Compatibility-test-only'):
                nightly.aggregate(Path(td), d)
            gate.assert_not_called()

    def test_draft_mode_requires_signed_android_aggregate(self):
        env=dict(UPSTREAM_EXPECTED_SHA='b'*40,UPSTREAM_VERSION='1.5.3',PATCHSET='v3',
                 GITHUB_SHA='a'*40,GITHUB_RUN_ID='9',RELEASE_MODE='draft',
                 ANDROID_PRODUCTION_SIGNING_ENABLED='true')
        discovery=dict(channel='nightly',upstream_sha='b'*40,upstream_version='1.5.3',patchset='v3',upstream_repository=nightly.OFFICIAL,
                       official_run_id='17',official_run_url='https://github.com/rustdesk/rustdesk/actions/runs/17')
        with tempfile.TemporaryDirectory() as td,patch.dict(os.environ,env):
            root=Path(td);(root/'.work/qualification-aggregate').mkdir(parents=True)
            (root/'discovery.json').write_text(json.dumps(discovery))
            for arch in ('aarch64','armv7','x86_64'):
                folder=root/arch;folder.mkdir()
                (folder/'build-info.json').write_text(json.dumps(dict(channel='nightly',upstream_sha='b'*40,upstream_version='1.5.3',patchset='v3',
                    custom_repository_sha='a'*40,common_patch_hash=nightly.patch_hash('common','v3'),build_run='9',upstream_tag='',platform='android',
                    signed_status='PRODUCTION SIGNED / IDENTITY VERIFIED',signing_identity_verified=True,signing_schemes=[2,3])))
            with patch.object(nightly,'ROOT',root),patch.object(qualification,'aggregate',return_value=dict(result='PASS')):
                report=nightly.aggregate(root,root/'discovery.json')
            self.assertTrue(report['android_production_signing'])
            self.assertEqual(os.environ['REQUIRE_ANDROID_PRODUCTION_SIGNING'],'true')

    def test_workflows_reuse_tag_cores_with_isolated_signing_and_draft(self):
        w=yaml.safe_load((ROOT/'.github/workflows/nightly.yml').read_text())
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertEqual(set(w['on']),{'workflow_dispatch'})
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['release_mode']['default'],'draft')
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['release_mode']['options'],['dry-run','draft'])
        self.assertIn("github.ref == 'refs/heads/main'",w['jobs']['resolve']['if'])
        self.assertNotIn('billradar/rustdesk-custom',w['jobs']['resolve']['if'])
        self.assertTrue(w['run-name'].startswith('Nightly ${{ inputs.stable_probe'))
        self.assertIn("format('latest / {0}', github.sha)", w['run-name'])
        self.assertEqual(set(w['on']['workflow_dispatch']['inputs']), {
            'release_mode', 'force_retry', 'display_label', 'stable_probe', 'candidate_pin',
            'official_run_id', 'expected_sha', 'formal_source_sha', 'main_route_plan'})
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['main_route_plan']['default'], '')
        self.assertNotIn('main-route-handoff', w['jobs'])
        self.assertEqual(w['jobs']['formal-gate']['if'], "inputs.formal_source_sha != ''")
        for name in ('formal-dry-run','android-sign','draft'):
            self.assertIn("inputs.main_route_plan == ''", w['jobs'][name]['if'])
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['display_label']['type'], 'string')
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['display_label']['default'], '')
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['force_retry']['type'], 'boolean')
        self.assertIs(w['on']['workflow_dispatch']['inputs']['force_retry']['default'], False)
        dedup_step = next(s for s in w['jobs']['resolve']['steps'] if s.get('id') == 'dedup')
        self.assertIn('inputs.force_retry', dedup_step['env']['FORCE_RETRY'])
        self.assertEqual(dedup_step['env']['UPSTREAM_VERSION'], '${{ steps.resolve.outputs.upstream_version }}')
        resolve_step = next(s for s in w['jobs']['resolve']['steps'] if s.get('id') == 'resolve')
        self.assertEqual(resolve_step['env']['MAIN_ROUTE_PLAN'], '${{ inputs.main_route_plan }}')
        self.assertEqual(w['jobs']['aggregate']['env']['MAIN_ROUTE_PLAN'], '${{ inputs.main_route_plan }}')
        self.assertIn("inputs.main_route_plan == '' || inputs.release_mode == 'dry-run'", w['jobs']['aggregate']['if'])
        self.assertIn('inputs.display_label', resolve_step['env']['NIGHTLY_DISPLAY_LABEL'])
        self.assertIn('inputs.official_run_id', resolve_step['env']['OFFICIAL_RUN_ID'])
        self.assertIn('inputs.expected_sha', resolve_step['env']['UPSTREAM_EXPECTED_SHA'])
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['official_run_id']['type'], 'string')
        self.assertEqual(w['on']['workflow_dispatch']['inputs']['expected_sha']['type'], 'string')
        # Caller-pinned source IDs are accepted only from the GITHUB_TOKEN
        # dispatch actor; human manual dispatches must resolve latest instead.
        self.assertIn('require_router_source_authority(run_id)', (ROOT/'scripts/release/nightly.py').read_text())
        resolve = next(s for s in w['jobs']['resolve']['steps'] if s.get('id') == 'resolve')
        self.assertEqual(resolve['run'], 'python3 scripts/release/nightly.py resolve')
        self.assertEqual(w['jobs']['resolve']['outputs']['dedup_skip'],"${{ steps.resolve.outputs.dedup_state == 'RETIRED_PROFILE' && 'true' || steps.dedup.outputs.skip }}")
        self.assertIn('dedup',w['jobs']['resolve']['steps'][next(i for i,s in enumerate(w['jobs']['resolve']['steps']) if s.get('id')=='dedup')]['run'])
        discovery_upload=next(s for s in w['jobs']['resolve']['steps'] if s.get('uses','').startswith('actions/upload-artifact@') and s.get('with',{}).get('path')=='.work/nightly-discovery.json')
        self.assertEqual(discovery_upload['if'],'always()')
        self.assertEqual(discovery_upload['with']['if-no-files-found'],'warn')
        self.assertIn('needs.resolve.outputs.dedup_skip',w['jobs']['prepare']['if'])
        self.assertIn('nightly-latest', w['concurrency']['group'])
        self.assertIn('rustdesk-production-v1', w['concurrency']['group'])
        self.assertNotIn('github.sha',w['concurrency']['group'])
        for family in ['windows','platforms','android']:
            j=w['jobs'][family+'-build']
            self.assertEqual(j['uses'],'./.github/workflows/build-stable-'+family+'.yml')
            self.assertEqual(j['with']['channel'],'nightly')
            self.assertEqual(set(j['secrets']),{'RUSTDESK_KEY','RUSTDESK_PASSWORD'})
        for name,j in w['jobs'].items():
            if name!='android-sign':self.assertNotIn('environment',j)
            if name not in ('draft','aggregate'):self.assertNotIn('write',json.dumps(j.get('permissions',{})))
            if name=='aggregate':self.assertEqual(j['permissions'],{'contents':'read','actions':'read','id-token':'write','attestations':'write'})
            if name!='android-sign':self.assertNotIn('YUBIKEY_PIV_PIN',json.dumps(j))
        signer=w['jobs']['android-sign'];tag=yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())['jobs']['android-sign']
        for key in ['runs-on','environment','concurrency']:self.assertEqual(signer[key],tag[key])
        for name in ['android-sign','draft']:
            guard=w['jobs'][name]['if']
            for token in ["github.ref == 'refs/heads/main'","github.event_name == 'workflow_dispatch'","inputs.release_mode == 'draft'","format('{0}/.github/workflows/nightly.yml@refs/heads/main', github.repository)"]:
                self.assertIn(token,guard)
        action=next(x for x in signer['steps'] if x.get('uses')=='./.github/actions/android-yubikey-sign')
        self.assertEqual(action['with']['channel'],'nightly')
        aggregate=w['jobs']['aggregate']
        self.assertEqual(set(aggregate['needs']),{'resolve','windows-build','platforms-build','android-build','wayland-build','android-sign','classify-2','recovery-2','recovery-3'})
        self.assertIn("needs.classify-2.outputs.platform == 'android' && needs.platforms-build.result == 'success'",aggregate['if'])
        self.assertIn("needs.classify-2.outputs.platform) && needs.android-build.result == 'success'",aggregate['if'])
        self.assertIn("inputs.release_mode == 'dry-run'", w['jobs']['windows-build']['with']['retry_helper'])
        self.assertNotIn('retry_helper', yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())['jobs']['windows-build']['with'])
        summary=aggregate['steps'][-1]
        self.assertEqual(summary['env']['VERIFIED'], '${{ steps.package-check.outcome }}')
        self.assertIn('GITHUB_STEP_SUMMARY',summary['run'])
        for n in (2,3):
            classify=w['jobs'][f'classify-{n}']
            for token in ("inputs.release_mode == 'dry-run'", "github.run_attempt == '1'",
                          "github.ref == 'refs/heads/main'", "!cancelled()", "inputs.formal_source_sha == ''"):
                self.assertIn(token,classify['if'])
            self.assertEqual(classify['permissions'],dict(contents='read',actions='read',checks='read'))
            worker=w['jobs'][f'recovery-{n}']
            self.assertEqual(worker['uses'],'./.github/workflows/build-platform.yml')
            self.assertEqual(worker['secrets'],w['jobs']['platforms-build']['secrets'])
            self.assertIn(f"needs.classify-{n}.result == 'success'",worker['if'])
            self.assertIn(f"needs.recovery-{n}.result == 'success'",aggregate['if'])
        self.assertIn("inputs.release_mode == 'dry-run' && !cancelled()",aggregate['if'])
        self.assertIn("needs.android-sign.result == 'success'",aggregate['if'])
        self.assertIn("inputs.release_mode != 'dry-run'",aggregate['env']['REQUIRE_ANDROID_PRODUCTION_SIGNING'])
        self.assertIn("vars.ANDROID_PRODUCTION_SIGNING_ENABLED == 'true'",aggregate['env']['REQUIRE_ANDROID_PRODUCTION_SIGNING'])
        self.assertTrue(any('nightly.py aggregate' in s.get('run','') for s in aggregate['steps']))
        unsigned=next(x for x in aggregate['steps'] if x.get('with',{}).get('pattern')=='android-build-input-nightly-*')
        self.assertIn("inputs.release_mode == 'dry-run'",unsigned['if'])
        self.assertIn("vars.ANDROID_PRODUCTION_SIGNING_ENABLED != 'true'",unsigned['if'])
        draft=w['jobs']['draft']
        # Optional skipped ancestors must not suppress a qualified Draft.
        # Keep explicit direct-dependency success and production mode guards.
        self.assertIn('!cancelled()',draft['if'])
        self.assertIn("needs.resolve.result == 'success'",draft['if'])
        self.assertIn("needs.aggregate.result == 'success'",draft['if'])
        self.assertIn("inputs.release_mode == 'draft'",draft['if'])
        stable_draft=yaml.safe_load((ROOT/'.github/workflows/tag.yml').read_text())['jobs']['draft']
        self.assertIn('!cancelled()',stable_draft['if'])
        self.assertIn("needs.aggregate.result == 'success'",stable_draft['if'])
        self.assertIn("needs.aggregate.outputs.draft_needed == 'true'",stable_draft['if'])
        self.assertIn("inputs.release_mode == 'draft'",stable_draft['if'])
        self.assertEqual(draft['permissions'],{'contents':'write','actions':'read'})
        self.assertNotIn('propose-interface-review',w['jobs'])
        self.assertNotIn('interface-review',w['jobs'])
        self.assertEqual(draft['concurrency'],{'group':'rustdesk-nightly-release-write','cancel-in-progress':False})
        self.assertIn('aggregate',draft['needs'])
        self.assertTrue(any('nightly.py draft' in s.get('run','') for s in draft['steps']))
        for token in ['qualification.py release','secrets: inherit','continue-on-error']:
            self.assertNotIn(token,(ROOT/'.github/workflows/nightly.yml').read_text())

    def test_stable_and_nightly_reuse_exact_platform_approval_and_reject_drift(self):
        from scripts.platform import platform_adapter as adapter
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for name in adapter.FILES:
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('# immutable fixture input\n')
            workflow={'env':{'RUST_VERSION':'1.75','FLUTTER_VERSION':'3.24.5','VCPKG_COMMIT_ID':'a'*40},
                      'jobs':{'build-rustdesk-linux':{'strategy':{'matrix':{'job':[
                          {'arch':'x86_64','on':'ubuntu-22.04','target':'x86_64-unknown-linux-gnu',
                           'vcpkg-triplet':'x64-linux'}]}}}}}
            (root/'.github/workflows/flutter-build.yml').write_text(yaml.safe_dump(workflow))
            signature=adapter.inspect(root,'linux','x86_64')[0]['signature']
            metadata=root/'metadata/platform/adapter-profiles.json';metadata.parent.mkdir(parents=True)
            metadata.write_text(json.dumps({'approved':{'linux':[signature]}}))
            with patch.object(adapter,'ROOT',root):
                for channel in ('nightly','stable'):
                    with patch.dict(os.environ,BUILD_CHANNEL=channel):
                        self.assertEqual(adapter.check(root,'linux','x86_64')[0]['signature'],signature)
                (root/'build.rs').write_text('# unreviewed source drift\n')
                for channel in ('nightly','stable'):
                    with patch.dict(os.environ,BUILD_CHANNEL=channel):
                        with self.assertRaisesRegex(ValueError,'unreviewed official linux'):
                            adapter.check(root,'linux','x86_64')

    def test_all_platform_review_happens_before_bridge_dependencies(self):
        w=yaml.safe_load((ROOT/'.github/workflows/prepare-source.yml').read_text())
        steps=w['jobs']['prepare']['steps']
        index=next(i for i,s in enumerate(steps) if 'nightly.py preflight' in s.get('run',''))
        self.assertEqual(steps[index]['if'],"inputs.channel == 'nightly'")
        self.assertLess(index,next(i for i,s in enumerate(steps) if s.get('name')=='Install official bridge prerequisites'))
        with patch.dict(os.environ,UPSTREAM_EXPECTED_SHA='b'*40),patch.object(nightly.subprocess,'check_output',return_value='c'*40):
            with self.assertRaisesRegex(ValueError,'SHA mismatch'):nightly.preflight(Path('.'))

    def test_polling_and_unique_plan_artifacts(self):
        main=yaml.safe_load((ROOT/'.github/workflows/upstream-main-compatibility.yml').read_text())
        self.assertEqual(set(main['jobs']),{'resolve','nightly','stable','history'})
        for channel in ('nightly','stable'):
            self.assertFalse((ROOT/f'.github/workflows/upstream-{channel}.yml').exists())
            self.assertEqual(main['jobs'][channel]['needs'],'resolve')
        self.assertEqual(main['on']['schedule'],[{'cron':'41 * * * *'},
                                                 {'cron':'17 7,19 * * *'},
                                                 {'cron':'7 6 * * *'}])
        self.assertEqual(main['jobs']['nightly']['permissions'],{'contents':'read','actions':'write'})
        self.assertIn('MAIN_HEAD',main['jobs']['nightly']['env'])
        names=[]
        for family in ['platforms','android']:
            w=yaml.safe_load((ROOT/f'.github/workflows/build-stable-{family}.yml').read_text())
            names += [s['with']['name'] for s in w['jobs']['plan']['steps'] if s.get('uses','').startswith('actions/upload-artifact@')]
        self.assertEqual(len(names),len(set(names)))


class NightlyDraftTests(unittest.TestCase):
    def make_manifest(self, assets):
        from scripts.release import attestation as a
        info=dict(platform='android',architecture='aarch64',variant='standard',upstream_version='1.5.3',
                  upstream_sha='b'*40,custom_repository_sha='a'*40,patchset='v3',patch_revision=None,
                  common_patch_hash=nightly.patch_hash('common','v3'),sos_patch_hash=nightly.patch_hash('sos','v3'))
        info['signed_status']='PRODUCTION SIGNED / IDENTITY VERIFIED'
        entries=[a.entry(assets/'client.apk',info)]
        for arch in ('armv7','x86_64'):
            path=assets/(arch+'.apk');path.write_bytes(b'production package fixture')
            entries.append(a.entry(path,dict(info,architecture=arch)))
        self.verified_manifest=a.write(assets,'nightly',entries,info,{'result':'PASS','official_run_id':'17','official_run_url':'https://github.com/rustdesk/rustdesk/actions/runs/17'})
        internal=assets.parent/'build-proof';internal.mkdir()
        (internal/a.BUNDLE).write_text('{}')

    def setUp(self):
        synthetic_reviewed_profile(self)
        from scripts.release import attestation as a
        reader=patch.object(a,'read_release',side_effect=lambda *args,**kw:self.verified_manifest)
        reader.start();self.addCleanup(reader.stop)
        self.verified_manifest={'channel':'nightly'}
        signature=patch.object(a,'verify_signature');signature.start();self.addCleanup(signature.stop)
        attach=patch.object(a,'attach',side_effect=lambda directory,channel:a.verify_local(directory,channel,Path(directory).parent/'build-proof'/a.BUNDLE))
        attach.start();self.addCleanup(attach.stop)
        self.repo='billradar/rustdesk-custom'
        self.env={'GITHUB_REPOSITORY':self.repo,'GITHUB_REF':'refs/heads/main',
                  'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_WORKFLOW_REF':self.repo+'/.github/workflows/nightly.yml@refs/heads/main',
                  'RELEASE_MODE':'draft','GITHUB_SHA':'a'*40,'GITHUB_RUN_ID':'9',
                  'REQUIRE_ANDROID_PRODUCTION_SIGNING':'true'}
        self.data=dict(channel='nightly',upstream_sha='b'*40,upstream_version='1.5.3',patchset='v3',
                       official_run_id='17',official_run_url='https://github.com/rustdesk/rustdesk/actions/runs/17')
        self.upstream_notes='# This is a nightly build, which is built every day with the latest code.\n\nChangelog\n\n# Added\n\n- [Example change #123](https://github.com/rustdesk/rustdesk/pull/123)'

    def perform(self, mode='ok'):
        import hashlib
        with tempfile.TemporaryDirectory() as td,patch.dict(os.environ,self.env):
            root=Path(td);assets=root/'.work/qualification-aggregate/assets';assets.mkdir(parents=True)
            (assets/'client.apk').write_bytes(b'validated package fixture')
            self.make_manifest(assets)
            if mode == 'missing-proof':(assets.parent/'build-proof'/'release-attestation.json').unlink()
            if mode == 'bad-checksum':
                (assets/'update-manifest.json').write_text('{}')
            if mode == 'forbidden-json':
                (assets/'build-info-secret.json').write_text('{}')
            discovery=root/'discovery.json';discovery.write_text(json.dumps(self.data))
            uploaded=[dict(name=p.name,state='uploaded',size=p.stat().st_size,digest='sha256:'+hashlib.sha256(p.read_bytes()).hexdigest()) for p in assets.iterdir()]
            if mode=='bad-upload':uploaded[0]['digest']='sha256:'+'0'*64
            def api(path,missing=False):
                if path==f'repos/{nightly.OFFICIAL}/releases/tags/nightly':return {'name':'nightly','tag_name':'nightly','body':self.upstream_notes}
                if '/releases/tags/' in path:
                    if mode=='published':return {'id':7,'tag_name':'nightly','name':'nightly','draft':False,'prerelease':True,'body':'channel=nightly'}
                    return {'id':7} if mode=='existing' else None
                if '/git/ref/tags/' in path:
                    return None if mode in ('missing-tag','bad-tag-create') else {'object': {'sha': ('c'*40 if mode == 'move-tag' else 'a'*40)}}
                if '/releases?' in path:return []
                if '/actions/runs/' in path:return {'jobs':[]}
                if '/assets?' in path:return uploaded
                if path.endswith('/releases/7'):return {'id':7,'tag_name':'nightly','draft':True}
                raise AssertionError(path)
            report=dict(result='PASS',android_production_signing=mode!='unsigned')
            def release_write(method,path,payload):
                if path == f'repos/{self.repo}/git/refs':
                    return {'ref':'refs/tags/nightly','object':{'sha':('c'*40 if mode == 'bad-tag-create' else 'a'*40)}}
                if path == f'repos/{self.repo}/git/refs/tags/nightly':
                    return {'object':{'sha':'a'*40}}
                return {'id':7,'draft':True,'prerelease':True,'tag_name':'nightly','target_commitish':'a'*40}
            with patch.object(nightly,'ROOT',root),patch.object(nightly,'ASSETS',assets),patch.object(nightly,'aggregate',return_value=report),patch.object(nightly,'api',side_effect=api),patch.object(nightly.time,'sleep'),patch('scripts.release.github.gh') as upload,patch('scripts.release.github.request',side_effect=release_write) as write:
                if mode not in ('ok','missing-tag','move-tag'):
                    with self.assertRaises(ValueError):nightly.draft(root,discovery)
                    if mode in ['unsigned','existing','published','bad-checksum','forbidden-json','missing-proof']:
                        write.assert_not_called()
                        upload.assert_not_called()
                    if mode=='bad-upload':self.assertEqual(write.call_count,1)
                    if mode=='bad-tag-create':
                        self.assertEqual(write.call_count,1)
                        self.assertEqual(write.call_args.args[:2],('POST',f'repos/{self.repo}/git/refs'))
                        upload.assert_not_called()
                else:
                    result=nightly.draft(root,discovery)
                    self.assertTrue(result['draft']);self.assertTrue(result['prerelease'])
                    release_calls=[call for call in write.call_args_list if '/releases' in call.args[1]]
                    self.assertEqual(len(release_calls),2)
                    if mode == 'missing-tag':
                        self.assertEqual(write.call_count,3)
                        self.assertEqual(write.call_args_list[0].args[:2],('POST',f'repos/{self.repo}/git/refs'))
                        self.assertEqual(write.call_args_list[0].args[2],{'ref':'refs/tags/nightly','sha':'a'*40})
                    elif mode == 'move-tag':
                        self.assertEqual(write.call_count,3)
                        self.assertEqual(write.call_args_list[0].args[:2],('PATCH',f'repos/{self.repo}/git/refs/tags/nightly'))
                        self.assertEqual(write.call_args_list[0].args[2],{'sha':'a'*40,'force':True})
                    else:
                        self.assertEqual(write.call_count,2)
                    for call in release_calls:
                        self.assertTrue(call.args[2]['draft']);self.assertTrue(call.args[2]['prerelease'])
                    body=write.call_args.args[2]['body']
                    self.assertTrue(body.startswith(self.upstream_notes+'\n\n'))
                    self.assertEqual(write.call_args.args[2]['name'],'nightly')
                    self.assertIn('## Patchset ' + CURRENT_V3,body)
                    self.assertIn('Current included customizations',body)
                    for noise in ('automation_state=', 'asset_inventory=', 'version_semantics=', 'Common Patch Hash:', 'Known limitations:', '<!-- rustdesk-custom-release-metadata'):
                        self.assertNotIn(noise,body)
                    self.assertRegex(write.call_args.args[2]['body'],r'Latest packages verified \(UTC\): `[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z`')
                    self.assertIn(f'https://github.com/{self.repo}/actions/runs/9',write.call_args.args[2]['body'])
                    self.assertNotIn('--clobber',upload.call_args.args)
                    self.assertEqual(result['tag'], 'nightly')

    def test_create_verified_draft_only(self):self.perform()

    def test_first_nightly_draft_creates_moving_tag_without_publishing(self):
        self.perform('missing-tag')

    def test_existing_nightly_tag_is_force_moved_not_deleted(self):
        self.perform('move-tag')

    def test_failed_initial_tag_write_leaves_no_draft(self):
        self.perform('bad-tag-create')

    def test_complete_matching_draft_is_deleted_and_created_with_new_id(self):
        self.refresh_matching_draft()

    def test_missing_tag_is_restored_before_deleting_legacy_draft(self):
        self.refresh_matching_draft(tag_missing=True)

    def test_failed_tag_restoration_preserves_old_draft(self):
        self.refresh_matching_draft(tag_missing=True, invalid_tag=True)

    def refresh_matching_draft(self, tag_missing=False, invalid_tag=False):
        import hashlib
        with tempfile.TemporaryDirectory() as td,patch.dict(os.environ,self.env):
            root=Path(td);assets=root/'.work/qualification-aggregate/assets';assets.mkdir(parents=True)
            (assets/'client.apk').write_bytes(b'validated package fixture')
            digest=hashlib.sha256((assets/'client.apk').read_bytes()).hexdigest()
            self.make_manifest(assets)
            discovery=root/'discovery.json';discovery.write_text(json.dumps(self.data))
            remote=[dict(name=p.name,state='uploaded',size=p.stat().st_size,digest='sha256:'+hashlib.sha256(p.read_bytes()).hexdigest()) for p in assets.iterdir()]
            create_payload={}
            def first_request(method,path,payload):
                if method=='POST':create_payload.update(payload);return {'id':7,'draft':True,'prerelease':True,'tag_name':'nightly','target_commitish':'a'*40}
                if method=='PATCH':create_payload['body']=payload['body']
                return {'id':7,'draft':True,'prerelease':True,'tag_name':'nightly'}
            def first_api(path,missing=False):
                if path==f'repos/{nightly.OFFICIAL}/releases/tags/nightly':return {'name':'nightly','body':self.upstream_notes}
                if '/releases/tags/' in path:return None
                if '/git/ref/tags/' in path:return {'object':{'sha':'a'*40}}
                if '/releases?' in path:return []
                if '/releases?' in path:return []
                if '/actions/runs/' in path:return {'jobs':[]}
                if '/assets?' in path:return remote
                if path.endswith('/releases/7'):return {'id':7,'tag_name':'nightly','draft':True}
                raise AssertionError(path)
            with patch.object(nightly,'ROOT',root),patch.object(nightly,'ASSETS',assets),patch.object(nightly,'aggregate',return_value=dict(result='PASS',android_production_signing=True)),patch.object(nightly,'api',side_effect=first_api),patch.object(nightly.time,'sleep'),patch('scripts.release.github.gh'),patch('scripts.release.github.request',side_effect=first_request):
                first=nightly.draft(root,discovery)
            old=dict(id=7,name='nightly',tag_name='nightly',draft=True,prerelease=True,
                     body=create_payload['body'],target_commitish='a'*40,updated_at='2026-10-28T07:34:13Z')
            deleted=False
            tag_exists=not tag_missing
            events=[]
            def recreated_api(path,missing=False):
                if path==f'repos/{nightly.OFFICIAL}/releases/tags/nightly':return {'name':'nightly','tag_name':'nightly','body':self.upstream_notes}
                if '/releases/tags/' in path:return old
                if '/git/ref/tags/' in path:return {'object':{'sha':'a'*40}} if tag_exists else None
                if '/releases?' in path:return []
                if '/actions/runs/' in path:return {'jobs':[]}
                if '/assets?' in path:return remote
                if path.endswith('/releases/7'):return None if deleted else old
                if path.endswith('/releases/8'):return dict(old,id=8)
                raise AssertionError(path)
            def recreate(method,path,payload):
                nonlocal tag_exists
                if path==f'repos/{self.repo}/git/refs':
                    self.assertFalse(deleted)
                    self.assertEqual(method,'POST')
                    self.assertEqual(payload,dict(ref='refs/tags/nightly',sha='a'*40))
                    if invalid_tag:
                        return {'object':{'sha':'c'*40}}
                    tag_exists=True
                    events.append('restore-tag')
                    return {'object':{'sha':'a'*40}}
                if method=='POST':
                    self.assertTrue(deleted)
                    events.append('create')
                    return {'id':8,'draft':True,'prerelease':True,'tag_name':'nightly','target_commitish':'a'*40}
                self.assertTrue(path.endswith('/releases/8'))
                events.append('complete')
                return {'id':8,**payload}
            def gh(*args):
                nonlocal deleted
                if args[:3]==('api','--method','DELETE'):
                    self.assertEqual(args[3],f'repos/{self.repo}/releases/7')
                    self.assertTrue(tag_exists)
                    deleted=True
                    events.append('delete')
                elif args[:2]==('release','upload'):
                    self.assertTrue(deleted)
                    events.append('upload')
                else:raise AssertionError(args)
            with patch.object(nightly,'ROOT',root),patch.object(nightly,'ASSETS',assets),patch.object(nightly,'aggregate',return_value=dict(result='PASS',android_production_signing=True)),patch.object(nightly,'api',side_effect=recreated_api),patch('scripts.release.github.gh',side_effect=gh),patch('scripts.release.github.request',side_effect=recreate):
                if invalid_tag:
                    with self.assertRaisesRegex(ValueError,'tag could not be recreated'):
                        nightly.draft(root,discovery)
                    self.assertFalse(deleted)
                    self.assertEqual(events,[])
                    return
                second=nightly.draft(root,discovery)
            self.assertFalse(second.get('reused',False))
            self.assertEqual(second['tag'],first['tag'])
            self.assertNotEqual(second['release_id'],first['release_id'])
            self.assertEqual(events,(['restore-tag'] if tag_missing else [])+['delete','create','upload','complete'])

    def test_draft_delete_rejects_public_foreign_immutable_and_changed_records(self):
        old=dict(id=7,name='nightly',tag_name='nightly',draft=True,prerelease=True,
                 body='channel=nightly',target_commitish='a'*40,updated_at='original')
        for change in ({'draft':False},{'prerelease':False},{'immutable':True}):
            with self.subTest(change=change),patch.dict(os.environ,self.env),patch.object(nightly,'api') as api,patch('scripts.release.github.gh') as gh:
                with self.assertRaises(ValueError):nightly.delete_refresh_draft(dict(old,**change))
                api.assert_not_called();gh.assert_not_called()
        for fresh in (None,dict(old,updated_at='changed'),dict(old,draft=False)):
            with self.subTest(fresh=fresh),patch.dict(os.environ,self.env),patch.object(nightly,'api',return_value=fresh),patch('scripts.release.github.gh') as gh:
                with self.assertRaises(ValueError):nightly.delete_refresh_draft(old)
                gh.assert_not_called()

    def test_draft_delete_requires_fresh_attested_json_even_with_ownership_body(self):
        old=dict(id=7,tag_name='nightly',draft=True,prerelease=True,body='channel=nightly')
        with patch.dict(os.environ,self.env),patch.object(nightly,'api',return_value=old),patch('scripts.release.attestation.read_release',side_effect=ValueError('invalid proof')),patch('scripts.release.github.gh') as gh:
            with self.assertRaisesRegex(ValueError,'invalid proof'):nightly.delete_refresh_draft(old)
            gh.assert_not_called()

    def test_old_draft_recheck_does_not_inherit_new_signing_requirement(self):
        from scripts.release import attestation
        old=dict(id=7,tag_name='nightly',draft=True,prerelease=True)
        with patch.dict(os.environ,dict(self.env,REQUIRE_ANDROID_PRODUCTION_SIGNING='true')),patch.object(nightly,'api',side_effect=[old,None]),patch.object(attestation,'read_release',return_value={}) as reader,patch('scripts.release.github.gh'):
            nightly.delete_refresh_draft(old)
        self.assertIs(reader.call_args.kwargs['enforce_current_signing'],False)

    def test_failed_delete_blocks_creation_and_never_deletes_tag(self):
        old=dict(id=7,tag_name='nightly',draft=True,prerelease=True,body='channel=nightly')
        with patch.dict(os.environ,self.env),patch.object(nightly,'api',return_value=old),patch('scripts.release.github.gh') as gh:
            with self.assertRaisesRegex(ValueError,'still exists'):nightly.delete_refresh_draft(old)
            gh.assert_called_once_with('api','--method','DELETE',f'repos/{self.repo}/releases/7')


    def test_legacy_public_cleanup_cannot_delete_any_channel(self):
        with patch('scripts.release.github.gh') as write:
            with self.assertRaises(ValueError):nightly.cleanup_superseded_nightly_releases(7,'nightly')
            write.assert_not_called()

    def test_release_mode_is_rejected_before_any_nightly_work(self):
        with patch.dict(os.environ,dict(self.env,RELEASE_MODE='release')),patch.object(nightly,'aggregate') as gate,patch('scripts.release.github.request') as write:
            with self.assertRaises(ValueError):nightly.draft(Path('.'),Path('.'))
            gate.assert_not_called();write.assert_not_called()

    def test_public_nightly_cleanup_is_disabled(self):
        with patch('scripts.release.github.gh') as write,patch.object(nightly,'api') as read:
            with self.assertRaisesRegex(ValueError,'disabled'):nightly.cleanup_superseded_nightly_releases(7,'nightly')
            write.assert_not_called();read.assert_not_called()

    def test_unsigned_matrix_blocks_all_writes(self):self.perform('unsigned')
    def test_existing_release_never_overwritten(self):self.perform('existing')
    def test_draft_refresh_does_not_hide_a_published_release(self):self.perform('published')
    def test_missing_attestation_cannot_create_or_publish_a_release(self):self.perform('missing-proof')

    def test_bad_upload_digest_cannot_mark_draft_complete(self):self.perform('bad-upload')
    def test_bad_checksums_block_publication(self):self.perform('bad-checksum')
    def test_nonpublic_json_blocks_publication(self):self.perform('forbidden-json')

    def test_wrong_branch_event_or_mode_blocks_before_validation(self):
        for key,value in [('GITHUB_REF','refs/heads/development'),('GITHUB_EVENT_NAME','pull_request'),('RELEASE_MODE','dry-run')]:
            with patch.dict(os.environ,dict(self.env,**{key:value})),patch.object(nightly,'aggregate') as validate:
                with self.assertRaises(ValueError):nightly.draft(Path('.'),Path('.'))
                validate.assert_not_called()


if __name__ == '__main__':unittest.main()
