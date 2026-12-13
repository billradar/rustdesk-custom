"""Exercise actual standalone and CD Formal DRF boundaries without native builds."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml
from scripts.ci import dryrun_entry as entry, native_scope, workflow
from scripts.ci.planner import digest, ROOT
from scripts.build import formal_validation as formal

SOURCE = formal.STABLE_CANDIDATE
REF = 'refs/heads/refactor/cif-unified-dryrun'
BASE = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=entry.REPO,
            GITHUB_REF=REF, GITHUB_EVENT_NAME='workflow_dispatch',
            GITHUB_SHA='1'*40, GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='1',
            BUILD_CHANNEL='ci', BUILD_CONFIGURATION='TEST ONLY', PATCHSET='v4',
            UPSTREAM_EXPECTED_SHA=SOURCE)
IDENTITY = dict(custom_sha='1'*40, run_id=42, attempt=1)


def fixture(kind):
    file = {'manual':entry.MANUAL, 'stable-formal':'tag.yml', 'nightly-formal':'nightly.yml'}[kind]
    env = dict(BASE, GITHUB_WORKFLOW_REF=f'{entry.REPO}/.github/workflows/{file}@{REF}')
    inputs = {'source_sha':SOURCE} if kind=='manual' else dict(formal_source_sha=SOURCE, release_mode='dry-run', force_retry='false')
    if kind=='nightly-formal':inputs['include_wayland']='false'
    return env, dict(inputs=inputs)


class EntryTests(unittest.TestCase):
    def test_all_callers_full_ci_only(self):
        for kind in sorted(entry.KINDS):
            with self.subTest(kind=kind):
                env,event = fixture(kind)
                self.assertEqual(entry.dispatch_kind(env,event),kind)
                self.assertTrue(native_scope.cif_context(env,event))
                p = entry.make_plan(env,event)
                self.assertEqual(p['entry_kind'],kind)
                self.assertEqual(p['purpose'],entry.PURPOSE)
                self.assertEqual(p['level'],'L3')
                self.assertEqual(len(p['targets']),15)
                self.assertFalse(p['release_eligible'])
                self.assertNotIn('jobs',p)
                workflow.verify_identity(p,**IDENTITY)
                native_scope.verify_plan(p,workflow.canonical_matrix(),env['GITHUB_SHA'])
                entry.verify_caller_plan(p,env,event)
                with self.assertRaisesRegex(ValueError,'native-only'):
                    workflow.gate(p,{},**IDENTITY)
                with tempfile.TemporaryDirectory() as td:
                    f = Path(td)/'event.json'; f.write_text(json.dumps(event))
                    with patch.dict(os.environ,dict(env,GITHUB_EVENT_PATH=str(f)),clear=True):
                        self.assertFalse(formal.context(SOURCE)['release_eligible'])

    def test_historical_or_mixed_inputs_fail_closed(self):
        for kind in sorted(entry.KINDS):
            env,event = fixture(kind)
            source_key = 'source_sha' if kind=='manual' else 'formal_source_sha'
            cases = [{source_key:formal.recipe_admission.BASE}, {source_key:formal.CANDIDATE}, {'unknown':'x'}]
            if kind!='manual':cases += [{'release_mode':'draft'}, {'force_retry':'true'}]
            if kind=='stable-formal':cases += [{'upstream_ref':'1.5.3'}]
            if kind=='nightly-formal':cases += [{'include_wayland':'true'}, {'main_route_plan':'1:1:p'}, {'expected_sha':'a'*40}, {'official_run_id':'123'}, {'display_label':'router'}]
            for change in cases:
                with self.subTest(kind=kind,change=change):
                    bad = dict(inputs=dict(event['inputs'],**change))
                    self.assertIsNone(entry.dispatch_kind(env,bad))
                    self.assertFalse(native_scope.cif_context(env,bad))
                    with self.assertRaises(ValueError):entry.make_plan(env,bad)

    def test_wrong_caller_and_production_configuration(self):
        for kind in sorted(entry.KINDS):
            env,event = fixture(kind)
            for changes in ({'GITHUB_EVENT_NAME':'push'}, {'GITHUB_REPOSITORY':'fork/repo'}, {'GITHUB_WORKFLOW_REF':'other'}):
                bad=dict(env,**changes)
                self.assertIsNone(entry.dispatch_kind(bad,event))
                self.assertFalse(native_scope.cif_context(bad,event))
            for changes in ({'BUILD_CHANNEL':'stable'}, {'BUILD_CONFIGURATION':'PRODUCTION'}, {'CLIENT_RELEASE_IDENTITY':'true'}, {'CLIENT_PATCH_REVISION':'1'}, {'BUILD_FLAVOR':'unattended-wayland'}):
                self.assertFalse(native_scope.cif_context(dict(env,**changes),event))
            if kind!='manual':
                main=dict(env,GITHUB_REF='refs/heads/main',GITHUB_WORKFLOW_REF=env['GITHUB_WORKFLOW_REF'].replace(REF,'refs/heads/main'))
                self.assertIsNone(entry.dispatch_kind(main,event))
                self.assertFalse(native_scope.cif_context(main,event))

    def test_caller_plan_cannot_be_relabelled_or_shrunk(self):
        env,event=fixture('stable-formal');p=entry.make_plan(env,event)
        for changes in ({'entry_kind':'manual'}, {'purpose':'release'}, {'targets':p['targets'][:-1]}, {'run_id':43}, {'custom_sha':'2'*40}):
            bad=dict(p,**changes);bad.pop('plan_digest');bad['plan_digest']=digest(bad)
            with self.assertRaisesRegex(ValueError,'caller or native-only plan'):
                entry.verify_caller_plan(bad,env,event)
        env2,event2=fixture('manual')
        with self.assertRaises(ValueError):entry.verify_caller_plan(p,env2,event2)
        entry.verify_caller_plan(p,dict(env,GITHUB_RUN_ATTEMPT='2'),event)
        ci_env=dict(env,GITHUB_WORKFLOW_REF=f'{entry.REPO}/.github/workflows/ci.yml@{REF}')
        with self.assertRaisesRegex(ValueError,'not a CIF plan'):
            entry.verify_caller_plan(p,ci_env,{'inputs':{}})

    def test_real_native_input_cli_checks_event_and_plan(self):
        env,event=fixture('manual');p=entry.make_plan(env,event)
        with tempfile.TemporaryDirectory() as td:
            td=Path(td);ep=td/'event.json';ep.write_text(json.dumps(event));out=td/'output'
            child={k:os.environ[k] for k in ('PATH','HOME','SYSTEMROOT','TMPDIR','LANG','LC_ALL') if k in os.environ}
            child.update(env,GITHUB_EVENT_PATH=str(ep),GITHUB_OUTPUT=str(out),CIF_PLAN=json.dumps(p))
            result=subprocess.run([sys.executable,'-m','scripts.ci.native_scope'],cwd=ROOT,env=child,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            values=dict(line.split('=',1) for line in out.read_text().splitlines())
            self.assertEqual(sum(len(json.loads(values[k])['include']) for k in ('package','linux','windows_arm64')),15)
            child['CIF_PLAN']=json.dumps(dict(p,entry_kind='stable-formal'))
            result=subprocess.run([sys.executable,'-m','scripts.ci.native_scope'],cwd=ROOT,env=child,text=True,capture_output=True)
            self.assertNotEqual(result.returncode,0)

    def test_native_receipt_preserves_entry_identity(self):
        from scripts.ci.contracts.test_workflow import WorkflowTests
        from scripts.ci.native_gate import gate as native_gate
        from scripts.ci.dryrun_evidence import verify
        for kind in sorted(entry.KINDS):
            env,event=fixture(kind);p=entry.make_plan(env,event)
            needs=WorkflowTests().native_results(p)
            result=native_gate(p,needs,**IDENTITY)
            evidence=verify(p,result)
            from scripts.ci.matrix_acceptance import check
            self.assertEqual(check(evidence, env)['targets'], 15)
            with self.assertRaises(ValueError):
                check(evidence, dict(env, GITHUB_SHA='2'*40))
            self.assertEqual(evidence['identity']['entry_kind'],kind)
            self.assertFalse(result['release_eligible'])
            self.assertFalse(evidence['cross_run_reusable'])
            self.assertFalse(evidence['production_reusable'])

    def test_entry_workflows_read_only_and_not_publish_graph(self):
        path=ROOT/'.github/workflows'/entry.MANUAL
        w=yaml.safe_load(path.read_text())
        self.assertEqual(set(w['on']),{'workflow_dispatch'})
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertFalse(w['concurrency']['cancel-in-progress'])
        self.assertEqual(w['jobs']['native']['uses'],'./.github/workflows/dry-run.yml')
        self.assertNotIn('secrets',path.read_text())
        for file in entry.FORMAL:
            w=yaml.safe_load((ROOT/'.github/workflows'/file).read_text())
            jobs=w['jobs']
            self.assertEqual(jobs['formal-gate']['if'],"inputs.formal_source_sha != ''")
            self.assertEqual(jobs['formal-gate']['permissions'],{'contents':'read'})
            self.assertEqual(jobs['formal-dry-run']['uses'],'./.github/workflows/dry-run.yml')
            self.assertEqual(jobs['formal-dry-run']['with'],{'cif_plan':'${{ needs.formal-gate.outputs.plan }}'})
            self.assertNotIn('secrets',jobs['formal-dry-run'])
            for k in ('resolve','android-sign','aggregate','draft'):
                self.assertIn("inputs.formal_source_sha == ''",jobs[k]['if'])


if __name__=='__main__':unittest.main()
