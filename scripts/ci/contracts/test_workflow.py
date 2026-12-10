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
                needs[key]['outputs']['cif_evidence']=json.dumps(dict(target_ids=sorted(r['id'] for r in rows),formal_validation=marker,variants={r['variant']:('a' if r['variant']=='standard' else 'b')*64 for r in rows},report_sha256='c'*64))
        return needs

    def test_yaml_gate_exact_dependency_set(self):
        ci=yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text());p=self.plan(None)
        self.assertEqual(set(ci['jobs']['cif-required-gate']['needs']),set(p['jobs']))
        self.assertEqual(set(ci['jobs'])-{'cif-required-gate','dashboard'},set(p['jobs']))
        self.assertEqual(ci['jobs']['cif-required-gate']['if'],'always()')
        self.assertIs(ci['jobs']['dashboard']['continue-on-error'],True)
        for name in ('action-runtime','api-failover','diagnostic-logs','macos-arm64-compatibility','nightly-admission-audit','build-validation'):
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
        with self.assertRaises(ValueError):native_gate(p,n,**dict(IDENTITY,run_id=43))

if __name__=='__main__':unittest.main()
