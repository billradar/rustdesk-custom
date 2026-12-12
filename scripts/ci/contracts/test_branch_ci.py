"""Latest branch wins, unfinished scope survives cancellation/failure."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from scripts.ci import branch_ci as b
from scripts.ci.planner import digest
from scripts.ci.workflow import canonical_matrix, workflow_plan, gate

REPO={'full_name': b.REPO}
IDENTITY=dict(repository=b.REPO,branch='topic',head_sha='3'*40)
CURRENT=dict(id=30,run_number=30,run_attempt=1,head_sha='3'*40,
             head_branch='topic',event='push',path=b.WORKFLOW,repository=REPO,
             head_repository=REPO,created_at='2026-12-11T10:00:00Z',status='in_progress')


def run(i, status='in_progress', conclusion=None, **kw):
    return dict(CURRENT, **dict(id=i,run_number=i,head_sha='2'*40,status=status,
        conclusion=conclusion,updated_at='2026-12-11T09:00:00Z',**kw))


def make_plan(r, level='L3', paths=None):
    p=dict(schema='cif-plan-v1',run_id=r['id'],planning_attempt=r['run_attempt'],
           custom_sha=r['head_sha'],event=r['event'],release_eligible=False,
           level=level,validation_mode='FULL' if level=='L3' else 'NORMAL',paths=paths,
           branch_ci=dict(schema='cif-branch-v1',repository=b.REPO,branch='topic',head_sha=r['head_sha']))
    p['plan_digest']=digest(p)
    return p


def archive(value, kind, r):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:z.writestr('cif-'+kind+'.json',json.dumps(value))
    blob=out.getvalue();aid=r['id']*10+(kind=='gate')
    return dict(id=aid,name=f"cif-{kind}-{r['id']}-attempt-{r['run_attempt']}",expired=False,
        workflow_run=dict(id=r['id'],head_sha=r['head_sha'],head_branch=r['head_branch']),
        size_in_bytes=len(blob),digest='sha256:'+hashlib.sha256(blob).hexdigest()),blob


class Tests(unittest.TestCase):
    def history(self, rows, plans, gates=(), corrupt=False):
        artifacts={};blobs={}
        for r,p in plans:
            a,data=archive(p,'plan',r);artifacts[a['name']]=a;blobs[a['id']]=data
        for r,p in gates:
            g=dict(schema='cif-gate-v1',run_id=r['id'],run_attempt=r['run_attempt'],result='PASS',
                custom_sha=p['custom_sha'],plan_digest=p['plan_digest'],validation_mode=p['validation_mode'],
                branch_ci=p['branch_ci'],release_eligible=False)
            a,data=archive(g,'gate',r);artifacts[a['name']]=a;blobs[a['id']]=data
        def get(path):
            name=path.split('name=')[1];a=artifacts.get(name);rows=[a] if a else []
            return dict(artifacts=rows,total_count=len(rows))
        return b.history(IDENTITY,CURRENT,rows,get,lambda aid:blobs[aid]+(b'bad' if corrupt else b''))

    def test_full_debt_all_unfinished_states(self):
        for status,conclusion in [(s,None) for s in ('requested','queued','pending','waiting','in_progress')]+[
            ('completed',c) for c in ('failure','timed_out','cancelled','action_required','neutral','skipped','stale')]:
            with self.subTest(status=status,conclusion=conclusion):
                r=run(29,status,conclusion);out=self.history([r],[(r,make_plan(r))]);self.assertTrue(out['inherit_full']);self.assertEqual(out['reason'],'UNFINISHED_FULL')

    def test_matrix_of_replacement_modes(self):
        for old in ('L2','L3'):
            for new in (['README.md'],['unknown.py']):
                r=run(29,'completed','cancelled');prior=make_plan(r,old,['scripts/build/linux.sh'])
                debt=self.history([r],[(r,prior)])
                plan=workflow_plan(canonical_matrix(),new,event='pull_request',custom_sha='3'*40,run_id=30,attempt=1,branch_ci=debt)
                expected='FULL' if old=='L3' or new==['unknown.py'] else 'NORMAL'
                self.assertEqual(plan['validation_mode'],expected)
                if expected=='NORMAL':self.assertIn('scripts/build/linux.sh',plan['paths'])
                else:self.assertEqual(len(plan['targets']),15)

    def test_multiple_cancelled_normal_scopes(self):
        r1=run(29,'completed','failure');r2=run(28,'completed','cancelled')
        out=self.history([r2,r1],[(r1,make_plan(r1,'L2',['scripts/build/linux.sh'])),(r2,make_plan(r2,'L2',['scripts/build/windows.sh']))])
        self.assertFalse(out['inherit_full']);self.assertEqual(out['pending_paths'],['scripts/build/linux.sh','scripts/build/windows.sh'])

    def test_full_success_clears_only_verified_debt(self):
        green=run(29,'completed','success');old=run(28,'completed','failure');p=make_plan(green);q=make_plan(old)
        self.assertFalse(self.history([green,old],[(green,p),(old,q)],[(green,p)])['inherit_full'])
        self.assertTrue(self.history([green,old],[(green,p),(old,q)])['inherit_full'])
        late=dict(green,updated_at='2026-12-11T11:00:00Z')
        self.assertTrue(self.history([late],[(late,p)],[(late,p)])['inherit_full'])

    def test_missing_or_invalid_history_fails_full(self):
        r=run(29,'completed','cancelled');p=make_plan(r,'L2',['README.md'])
        for result in (self.history([r],[]),self.history([r],[(r,p)],corrupt=True)):
            self.assertEqual(result['reason'],'UNKNOWN_HISTORY');self.assertTrue(result['inherit_full'])

    def test_scope_excludes_other_source(self):
        for r in (dict(run(29),head_branch='other'),dict(run(29),head_repository={'full_name':'fork/repo'}),dict(run(29),path='.github/workflows/tag.yml'),dict(run(29),event='workflow_dispatch',display_title=b.EXACT_TITLE)):
            self.assertFalse(b.matches(r,IDENTITY));self.assertFalse(self.history([r],[])['inherit_full'])
        with self.assertRaises(b.StaleRun):self.history([run(31)],[])

    def test_branch_scope_and_stale_gate(self):
        env=dict(GITHUB_EVENT_NAME='push',GITHUB_REPOSITORY=b.REPO,GITHUB_REF='refs/heads/topic',GITHUB_SHA='3'*40,GITHUB_RUN_ID='30')
        self.assertEqual(b.scope(env,{}),IDENTITY)
        self.assertIsNone(b.scope(dict(env,GITHUB_EVENT_NAME='workflow_dispatch'),{'inputs':{'upstream_ref':'1.5.3'}}))
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'event.json';f.write_text('{}');env['GITHUB_EVENT_PATH']=str(f)
            receipt=dict(schema='cif-branch-v1',**IDENTITY)
            def api(path):
                if path.startswith('/git/ref/'):return {'object':{'sha':'3'*40}}
                if path=='/actions/runs/30':return CURRENT
                return {'workflow_runs':[CURRENT,run(29)]}
            with patch.object(b,'get',side_effect=api):b.verify_current(receipt,env)
            with patch.object(b,'get',return_value={'object':{'sha':'4'*40}}):
                with self.assertRaisesRegex(ValueError,'stale branch'):b.verify_current(receipt,env)
            with self.assertRaisesRegex(ValueError,'identity'):b.verify_current(None,env)

    def test_full_debt_overrides_manual_normal(self):
        debt=dict(schema='cif-branch-v1',**IDENTITY,inherit_full=True,pending_paths=[])
        p=workflow_plan(canonical_matrix(),None,event='workflow_dispatch',custom_sha='3'*40,run_id=30,attempt=1,full_validation=False,branch_ci=debt)
        self.assertEqual(p['validation_mode'],'FULL');self.assertEqual(len(p['targets']),15)
