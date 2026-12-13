"""Optional paired scheduling must retain both real reports and isolate source."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml
from scripts.ci import bfp_desktop as pair, native_scope as scope, bfp_telemetry
from scripts.ci.planner import ROOT
from scripts.ci.workflow import canonical_matrix, workflow_plan


class DesktopTests(unittest.TestCase):
    def test_projection_does_not_reduce_target_coverage(self):
        p=workflow_plan(canonical_matrix(),None,event='pull_request',custom_sha='a'*40,run_id=42,attempt=1)
        g=scope.verify_plan(p,canonical_matrix(),p['custom_sha'])
        for lane,n in [('package',6),('windows_arm64',1)]:
            rows=g[lane];paired=scope.desktop_schedule(rows,True)
            self.assertEqual(len(paired),n)
            self.assertEqual(len(scope.desktop_schedule(rows)),len(rows))
            expanded=[]
            for r in paired:
                expanded.append(r['id'])
                if r['paired']:
                    self.assertNotEqual(r['platform'],'android')
                    expanded.append(r['id'].removesuffix('standard')+'sos')
            self.assertEqual(sorted(expanded),sorted(r['id'] for r in rows))
            for r in rows:
                self.assertFalse(scope.desktop_schedule([r],True)[0]['paired'])
        self.assertEqual(len(g['linux']),4)
        self.assertEqual(len(p['targets']),15)

    def test_both_targets_must_be_planned(self):
        p=workflow_plan(canonical_matrix(),None,event='pull_request',custom_sha='a'*40,run_id=42,attempt=1)
        env=dict(BFP_DESKTOP_PAIR='true',RUNNER_ENVIRONMENT='github-hosted',PLATFORM='windows',PLATFORM_ARCH='x86_64',
                 RUNNER_OS='Windows',RUNNER_ARCH='X64',VARIANT='standard',CIF_PLAN=json.dumps(p),GITHUB_SHA='a'*40,
                 GITHUB_RUN_ID='42',GITHUB_RUN_ATTEMPT='1',EXPECTED_RUNNER='windows-2022')
        with patch.object(pair,'active_context',return_value=True):
            pair.verify_context(env)
            for change in ({'RUNNER_ARCH':'ARM64'},{'EXPECTED_RUNNER':'other'},{'VARIANT':'bad'},
                           {'GH_TOKEN':'fixture-token'},{'CARGO_TARGET_DIR':'outside'},{'BFP_DESKTOP_PAIR':'false'}):
                with self.assertRaises(ValueError):pair.verify_context(dict(env,**change))
            p=workflow_plan(canonical_matrix(),['patchsets/v4/sos/test.patch'],event='pull_request',custom_sha='a'*40,run_id=42,attempt=1)
            with self.assertRaisesRegex(ValueError,'both exact targets'):pair.verify_context(dict(env,CIF_PLAN=json.dumps(p)))

    def test_recipe_drift_and_native_reset(self):
        before=dict(profile_digest='a',sdk_patch='b',vcpkg='c'*40,manifest='d')
        self.assertTrue(pair.same_recipe(before,dict(before,manifest='e')))
        for key in ('profile_digest','sdk_patch','vcpkg'):
            self.assertFalse(pair.same_recipe(before,dict(before,**{key:'different'})))
        with tempfile.TemporaryDirectory() as td:
            d=Path(td).resolve();r=d/'vcpkg';r.mkdir()
            for name in ('installed','packages','buildtrees','downloads','archives'):
                x=r/name;x.mkdir();(x/'data').write_text('data')
            with patch.object(pair.subprocess,'check_output',side_effect=['c'*40+'\n','']):
                pair.remove_native_dependencies(r,r,'c'*40)
            self.assertEqual({p.name for p in r.iterdir()},{'downloads','archives'})
            with self.assertRaises(ValueError):pair.remove_native_dependencies(r,d/'other','c'*40)
            (r/'installed').symlink_to(r/'archives',target_is_directory=True)
            with patch.object(pair.subprocess,'check_output',side_effect=['c'*40+'\n','']),self.assertRaisesRegex(ValueError,'unsafe'):
                pair.remove_native_dependencies(r,r,'c'*40)
            self.assertTrue((r/'archives/data').exists())

    def test_paired_workflow_has_explicit_rollback_and_receipts(self):
        w=yaml.safe_load((ROOT/'.github/workflows/dry-run.yml').read_text())
        step=next(s for s in w['jobs']['matrix-plan']['steps'] if s.get('id')=='plan')
        self.assertIn("vars.CIF_BFP_DESKTOP_PAIR == 'on'",step['env']['BFP_DESKTOP_PAIR'])
        self.assertIn("vars.CIF_BFP_CACHE != 'off'",step['env']['BFP_DESKTOP_PAIR'])
        for j in ('package','windows-arm64-fixture'):
            job=w['jobs'][j];steps=job['steps'];ids={s['id']:s for s in steps if 'id' in s}
            self.assertIn('matrix.paired',job['env']['BFP_DESKTOP_PAIR'])
            for k in ('pair-switch','pair-source','pair-sdk','pair-build','pair-completion','pair-report'):
                self.assertIn('matrix.paired',ids[k]['if'])
                self.assertIn('!cancelled()',ids[k]['if'])
                self.assertIn("steps.pair-ready.outcome == 'success'",ids[k]['if'])
            self.assertIn('VARIANT=sos',ids['pair-switch']['run'])
            self.assertIn('--variant sos',ids['pair-source']['run'])
            self.assertIn('scripts.ci.bfp_desktop second',ids['pair-source']['run'])
            self.assertIn('scripts.ci.bfp_sdk reset',ids['pair-sdk']['run'])
            self.assertIn('scripts/platform/run_platform.py',ids['pair-build']['run'])
            self.assertIn('scripts.ci.native_completion',ids['pair-completion']['run'])
            self.assertIn('sos-report',ids['pair-report']['with']['name'])
            self.assertIn("steps.pair-completion.outcome == 'success'",ids['pair-report']['if'])
            self.assertNotIn('secrets.',json.dumps(job))
        self.assertEqual(w['jobs']['package']['steps'][-1]['name'],'Record observed BFP cache and setup metrics (not qualification)')

    def test_telemetry_is_observation_only(self):
        r=bfp_telemetry.observations(dict(SDK_REUSED='true',SDK_RESULT='success',SDK_SECONDS='1.25',VCPKG_HIT='false'))
        self.assertEqual(r['Flutter archive'],'hit');self.assertEqual(r['vcpkg archive cache'],'miss')
        self.assertEqual(r['Gradle download cache'],'not observed')
        self.assertEqual(bfp_telemetry.observations({'SDK_SECONDS':'nan'})['Flutter archive verification and extraction'],'not observed')
