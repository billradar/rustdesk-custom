"""Exercise actual workflow job plans, scopes and fail-closed fan-in."""
import copy
import json
import unittest
import yaml
from scripts.ci.workflow import ROOT, canonical_matrix, compatibility_evidence, gate, workflow_plan
from scripts.ci.native_gate import gate as native_gate
from scripts.ci.native_scope import partition

IDENTITY = dict(custom_sha='1'*40, run_id=42, attempt=1)


class WorkflowTests(unittest.TestCase):
    def plan(self, paths, event='pull_request', **kw):
        return workflow_plan(canonical_matrix(), paths, event=event, **IDENTITY, **kw)

    def results(self, p):
        needs={k:dict(result='success' if v else 'skipped',outputs={}) for k,v in p['jobs'].items()}
        if p['jobs']['compatibility']:
            needs['compatibility']['outputs']=dict(validation_result='PASS',validated_sha='2'*40)
            needs['resolve']['outputs']=dict(upstream_sha='2'*40)
        return needs

    def native_results(self,p):
        g=partition(canonical_matrix(),[r['id'] for r in p['targets']]);base=bool(g['package'] or g['linux']);arm=bool(g['windows_arm64'])
        jobs={'matrix-plan':True,'compatibility':True,'formal-prepare':True,'macos-arm64-bridge':g['need_bridge'],'package':bool(g['package']),'linux':bool(g['linux']),'formal-summary':base,'windows-arm64-fixture':arm,'windows-arm64-summary':arm}
        needs={k:dict(result='success' if v else 'skipped',outputs={}) for k,v in jobs.items()}
        needs['compatibility']['outputs']=dict(validation_result='PASS',validated_sha=p['native_source']['sha'])
        marker=dict(release_eligible=False,upstream_sha=p['native_source']['sha'],custom_repository_sha=IDENTITY['custom_sha'],workflow_run=str(IDENTITY['run_id']))
        for key,rows in [('formal-summary',g['package']+g['linux']),('windows-arm64-summary',g['windows_arm64'])]:
            if rows:
                needs[key]['outputs']['cif_evidence']=json.dumps(dict(target_ids=sorted(r['id'] for r in rows),formal_validation=marker,variants={r['variant']:('a' if r['variant']=='standard' else 'b')*64 for r in rows},report_sha256='c'*64,completions={r['id']:dict(sha256='d'*64,run_attempt=p['planning_attempt']) for r in rows}))
        return needs

    def test_yaml_gate_exact_dependency_set(self):
        ci=yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text());p=self.plan(None)
        self.assertEqual(set(ci['jobs']['cif-required-gate']['needs']),set(p['jobs']))
        self.assertEqual(set(ci['jobs'])-{'cif-required-gate','dashboard'},set(p['jobs']))
        self.assertEqual(ci['jobs']['cif-required-gate']['if'],"always() && needs.classify.outputs.validation_mode != 'NONE'")
        self.assertEqual(ci['jobs']['native']['uses'],'./.github/workflows/dry-run.yml')
        self.assertIs(ci['jobs']['dashboard']['continue-on-error'],True)
        for name in ('action-runtime','api-failover','diagnostic-logs','macos-arm64-compatibility','nightly-admission-audit','dry-run'):
            w=yaml.safe_load((ROOT/f'.github/workflows/{name}.yml').read_text())
            self.assertIn('workflow_call',w['on']);self.assertNotIn('pull_request',w['on']);self.assertNotIn('push',w['on'])

    def test_docs_gate(self):
        p=self.plan(['README.md']);needs=self.results(p)
        self.assertEqual(gate(p,needs,**IDENTITY)['level'],'L0')
        for status in ('failure','cancelled','skipped'):
            bad=copy.deepcopy(needs);bad['fast']['result']=status
            with self.assertRaises(ValueError):gate(p,bad,**IDENTITY)
        bad=copy.deepcopy(needs);bad['native']['result']='success'
        with self.assertRaises(ValueError):gate(p,bad,**IDENTITY)
        del needs['fast']
        with self.assertRaises(ValueError):gate(p,needs,**IDENTITY)

    def test_event_policy(self):
        for event in ('push','pull_request'):
            self.assertEqual(self.plan(None,event)['level'],'L3')
            self.assertEqual(self.plan(['unknown'],event)['level'],'L3')
        self.assertEqual(self.plan(['scripts/build/linux.sh'],'push')['level'],'L1')
        self.assertEqual(self.plan(None,'schedule')['level'],'L3')
        self.assertEqual(self.plan(None,'workflow_dispatch',automation_source='upstream-stable-router')['level'],'L1')
        self.assertEqual(self.plan(None,'workflow_dispatch',full_validation=False,upstream_ref='v1.5.3')['level'],'L1')
        with self.assertRaises(ValueError):self.plan(None,'workflow_dispatch',upstream_ref='v1.5.3')

    def test_scoped_and_full_gate(self):
        for paths, count in [(['scripts/build/linux.sh'],4),(['scripts/build/windows.sh'],4),(['scripts/build/android.sh'],3),(['patchsets/v4/sos/foo.patch'],6),(None,15)]:
            with self.subTest(paths=paths):
                p=self.plan(paths);n=self.native_results(p);receipt=native_gate(p,n,**IDENTITY)
                self.assertEqual(len(receipt['target_ids']),count);self.assertIs(receipt['release_eligible'],False)
                needs=self.results(p);needs['native']['outputs']['cif_receipt']=json.dumps(receipt)
                self.assertEqual(gate(p,needs,**IDENTITY)['result'],'PASS')
                needs['compatibility']['outputs']['validated_sha']='3'*40
                with self.assertRaises(ValueError):gate(p,needs,**IDENTITY)

    def test_compatibility_evidence(self):
        reports=[dict(upstream_sha='1'*40,patchset='v4',Overall='PASS',variants={v:{'Patch Apply':'PASS',key:'PASS'}}) for v in ('standard','sos') for key in ('Rust real-config compile','Flutter Analyze')]
        self.assertTrue(compatibility_evidence(reports,'1'*40,'v4'))
        self.assertFalse(compatibility_evidence(reports[:-1],'1'*40,'v4'))
        self.assertFalse(compatibility_evidence(reports+[reports[0]],'1'*40,'v4'))
        self.assertFalse(compatibility_evidence([dict(reports[0],simulated=True)]+reports[1:],'1'*40,'v4'))
        self.assertFalse(compatibility_evidence(reports,'2'*40,'v4'))

    def test_native_negative(self):
        p=self.plan(None);n=self.native_results(p)
        for key in ('formal-prepare','package','windows-arm64-fixture'):
            bad=copy.deepcopy(n);bad[key]['result']='skipped'
            with self.assertRaises(ValueError):native_gate(p,bad,**IDENTITY)
        for field,val in [('target_ids',[]),('report_sha256','bad'),('variants',{'sos':'e'*64,'standard':'d'*64})]:
            bad=copy.deepcopy(n);r=json.loads(bad['windows-arm64-summary']['outputs']['cif_evidence']);r[field]=val;bad['windows-arm64-summary']['outputs']['cif_evidence']=json.dumps(r)
            with self.assertRaises(ValueError):native_gate(p,bad,**IDENTITY)
        for change in ('missing','future','invalid_digest'):
            bad=copy.deepcopy(n);r=json.loads(bad['formal-summary']['outputs']['cif_evidence'])
            target=next(iter(r['completions']))
            if change=='missing':del r['completions'][target]
            elif change=='future':r['completions'][target]['run_attempt']=IDENTITY['attempt']+1
            else:r['completions'][target]['sha256']='bad'
            bad['formal-summary']['outputs']['cif_evidence']=json.dumps(r)
            with self.assertRaises(ValueError):native_gate(p,bad,**IDENTITY)
        with self.assertRaises(ValueError):native_gate(p,n,**dict(IDENTITY,run_id=43))

    def test_drf_binds_configured_recipe_and_scope(self):
        from scripts.ci.dryrun_evidence import verify
        from scripts.upstream import patchsets
        for paths in (None,['scripts/build/android.sh'],['scripts/build/linux.sh'],['scripts/build/windows.sh'],['patchsets/v4/sos/foo.patch']):
            with self.subTest(paths=paths):
                p=self.plan(paths);r=native_gate(p,self.native_results(p),**IDENTITY)
                e=verify(p,r);i=e['identity']
                self.assertEqual(i['patch_hashes'],patchsets.verify('v4')['hashes'])
                self.assertEqual(i['patch_revision'],patchsets.verify('v4')['revision'])
                self.assertEqual(i['mode'],'full' if paths is None else 'scoped')
                self.assertEqual(set(i['targets']),set(e['target_ids']))
                self.assertEqual(i['toolchain_observation'],'PARTIAL_WORKER_OBSERVATIONS')
                self.assertFalse(e['cross_run_reusable']);self.assertFalse(e['production_reusable'])
                for t in i['targets'].values():
                    self.assertEqual(t['configuration'],'CI_PACKAGE_TEST' if t['platform']=='linux' else 'TEST ONLY')

    def test_drf_gate_rejects_missing_or_rewritten_receipt(self):
        from scripts.ci.planner import digest
        p=self.plan(None);r=native_gate(p,self.native_results(p),**IDENTITY)
        cases=[]
        missing=copy.deepcopy(r);del missing['drf_evidence'];cases.append(missing)
        for field,value in [('cross_run_reusable',True),('production_reusable',True),('run_id',99),('run_attempt',2),('result','FAIL'),('target_ids',[])]:
            bad=copy.deepcopy(r);bad['drf_evidence'][field]=value
            bad['drf_evidence_digest']=digest(bad['drf_evidence']);cases.append(bad)
        for field,value in [('patch_revision',99),('patch_hashes',{}),('upstream_sha','f'*40),('recipe_digest','f'*64),('toolchain_observation','VERIFIED'),('purpose','release')]:
            bad=copy.deepcopy(r);i=bad['drf_evidence']['identity'];i[field]=value
            bad['drf_evidence']['identity_digest']=digest(i)
            bad['drf_evidence_digest']=digest(bad['drf_evidence']);cases.append(bad)
        bad=copy.deepcopy(r);bad['reports']={};cases.append(bad)
        bad=copy.deepcopy(r);bad['variant_manifest_sha256']={'standard':'a'*64,'sos':'a'*64};cases.append(bad)
        for k,bad in enumerate(cases):
            with self.subTest(case=k):
                needs=self.results(p);needs['native']['outputs']['cif_receipt']=json.dumps(bad)
                with self.assertRaises(ValueError):gate(p,needs,**IDENTITY)

    def test_drf_policy_cannot_enable_cross_run_or_release_reuse(self):
        from scripts.ci import dryrun_evidence as drf
        from unittest.mock import patch
        import tempfile
        from pathlib import Path
        original=drf.policy()
        with tempfile.TemporaryDirectory() as td:
            policy=Path(td)/'policy.json'
            for field in ('cross_run_reuse','release_reuse','release_eligible'):
                policy.write_text(json.dumps(dict(original,**{field:True})))
                with patch.object(drf,'POLICY',policy),self.assertRaises(ValueError):drf.policy()

    def test_retired_entry_has_no_live_consumers(self):
        workflows=ROOT/'.github/workflows'
        self.assertFalse((workflows/'build-validation.yml').exists())
        callers=set()
        for path in workflows.glob('*.yml'):
            w=yaml.safe_load(path.read_text())
            for key,job in w.get('jobs',{}).items():
                uses=job.get('uses','')
                self.assertNotIn('build-validation.yml',uses)
                if uses=='./.github/workflows/dry-run.yml':
                    callers.add((path.name,key))
                    self.assertEqual(set(job['with']),{'cif_plan'})
                    self.assertNotIn('secrets',job)
        self.assertEqual(callers,{('ci.yml','native'),('tag.yml','formal-dry-run'),
                                  ('nightly.yml','formal-dry-run'),('dry-run-manual.yml','native'),
                                  ('bfp-compiler-pilot.yml','native')})
        pilot=yaml.safe_load((workflows/'bfp-compiler-pilot.yml').read_text())
        self.assertEqual(set(pilot['on']),{'workflow_dispatch'})
        self.assertEqual(pilot['permissions'],{})
        for item in pilot["jobs"].values():
            self.assertEqual(item["permissions"], {"contents":"read", "actions":"read"})
        self.assertEqual(set(pilot["on"]["workflow_dispatch"]["inputs"]),
                         {"custom_sha","source_sha","cif_run","recipe_digest","profile"})
        self.assertIn("github.ref_protected", pilot["jobs"]["plan"]["if"])
        self.assertNotIn("secrets", str(pilot))
        self.assertEqual(set(pilot['jobs']),{'plan','native'})
        for job in pilot['jobs'].values():
            self.assertNotIn('secrets',job)
            self.assertFalse(any(v=='write' for v in job.get('permissions',{}).values()))
        self.assertEqual(pilot['jobs']['native']['needs'],'plan')
        self.assertEqual(pilot['jobs']['native']['with']['cif_plan'],
                         '${{ needs.plan.outputs.plan }}')
        w=yaml.safe_load((workflows/'dry-run.yml').read_text())
        self.assertEqual(w['on']['workflow_call']['inputs'],{'cif_plan':{'type':'string','required':True}})
        self.assertIs(w['jobs']['linux']['with']['reuse_prepared'],True)
        self.assertIs(w['jobs']['linux']['with']['observe_completion'],True)
        self.assertEqual(w['jobs']['native-gate']['if'],'always()')

    def test_drf_core_has_no_production_privileges(self):
        path=ROOT/'.github/workflows/dry-run.yml';w=yaml.safe_load(path.read_text())
        self.assertEqual(set(w['on']),{'workflow_call'})
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertNotIn('secrets.',path.read_text())
        for job in w['jobs'].values():
            self.assertNotIn('secrets',job)
            self.assertFalse(any(v=='write' for v in job.get('permissions',{}).values()))
        self.assertIn('drf-ci-evidence-',path.read_text())

if __name__=='__main__':unittest.main()
