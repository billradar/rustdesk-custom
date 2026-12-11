"""Stack deferral, one-mode planning and tightly scoped cancellation."""
import copy
import unittest
from scripts.ci import stack_ci as s
from scripts.ci.workflow import canonical_matrix, workflow_plan, gate, verify_identity
from scripts.ci.planner import digest

REPO={'full_name':s.REPO}
IDENTITY=dict(custom_sha='a'*40,run_id=7,attempt=1)

def chain(count=len(s.BRANCHES)):
    rows=[]
    for i,branch in enumerate(s.BRANCHES[:count]):
        rows.append(dict(number=298+i,state='open',draft=True,
            head=dict(repo=REPO,ref=branch,sha=str(i+2)*40),
            base=dict(repo=REPO,ref='main' if i==0 else s.BRANCHES[i-1],sha=str(i+1)*40)))
    return rows

def snapshot(rows,index=-1):
    pr=rows[index];env=dict(GITHUB_EVENT_NAME='pull_request',GITHUB_REPOSITORY=s.REPO,
      GITHUB_REF=f"refs/pull/{pr['number']}/merge",GITHUB_HEAD_REF=pr['head']['ref'],GITHUB_BASE_REF=pr['base']['ref'])
    return s.snapshot(rows,dict(number=pr['number'],pull_request=pr),env,lambda a,b:True)

def run(entry,id=42):
    return dict(id=id,status='queued',event='pull_request',path='.github/workflows/ci.yml',
                repository=REPO,head_repository=REPO,head_branch=entry['head_ref'],head_sha=entry['head_sha'],
                pull_requests=[dict(number=entry['number'],head=dict(ref=entry['head_ref'],sha=entry['head_sha']),base=dict(ref=entry['base_ref'],sha=entry['base_sha']))])

class StackTests(unittest.TestCase):
    def plan(self,paths,**kwargs):return workflow_plan(canonical_matrix(),paths,event='pull_request',**IDENTITY,**kwargs)
    def test_modes(self):
        for paths,mode in [(['README.md'],'NORMAL'),(['scripts/build/linux.sh'],'NORMAL'),(None,'FULL')]:
            p=self.plan(paths);self.assertEqual(p['validation_mode'],mode)
            self.assertTrue(p['jobs']['fast'])
        for i in range(len(s.BRANCHES)):
            snap=snapshot(chain(),i);p=self.plan(['README.md'],stack=snap)
            self.assertEqual(p['validation_mode'],'FULL' if i==len(s.BRANCHES)-1 else 'NONE')
            if i<len(s.BRANCHES)-1:
                self.assertEqual(p['required'],['classify']);self.assertEqual(p['targets'],[])
                with self.assertRaisesRegex(ValueError,'deferred'):gate(p,{},stack=snap,**IDENTITY)
            else:self.assertEqual(len(p['targets']),15)
    def test_drift(self):
        for field,value in [('draft',False),('state','closed')]:
            rows=chain();rows[0][field]=value
            with self.assertRaises(ValueError):snapshot(rows)
        rows=chain();rows[-1]['base']['sha']='f'*40
        with self.assertRaises(ValueError):snapshot(rows)
        rows=chain();del rows[2]
        with self.assertRaises(ValueError):snapshot(rows)
    def test_forged_mode(self):
        p=self.plan(None);p['validation_mode']='NORMAL';p['plan_digest']=digest({k:v for k,v in p.items() if k!='plan_digest'})
        with self.assertRaisesRegex(ValueError,'identity'):verify_identity(p,**IDENTITY)
    def test_exact_cancel(self):
        entry=snapshot(chain())['chain'][0];r=run(entry)
        self.assertTrue(s.cancellable(r,entry))
        for key,value in [('event','push'),('path','.github/workflows/tag.yml'),('status','completed'),('head_sha','f'*40),('head_branch','other'),('pull_requests',[]),('head_repository',{'full_name':'fork/repo'})]:
            self.assertFalse(s.cancellable(dict(r,**{key:value}),entry),key)
        other=copy.deepcopy(r);other['pull_requests'][0]['base']['sha']='f'*40
        self.assertFalse(s.cancellable(other,entry))
    def test_cancel_calls(self):
        snap=snapshot(chain(2));r=run(snap['chain'][0]);calls=[]
        def api(path,method='GET'):
            calls.append((path,method))
            if 'workflows/' in path:return {'workflow_runs':[r,dict(r,id=43,event='workflow_dispatch')]}
            if method=='GET':return r
            return None
        self.assertEqual(s.cancel_ancestors(snap,get=api,refresh=lambda:snap),[42])
        self.assertEqual([x for x in calls if x[1]=='POST'],[('/actions/runs/42/cancel','POST')])
        calls.clear()
        with self.assertRaisesRegex(ValueError,'changed'):s.cancel_ancestors(snap,get=api,refresh=lambda:None)
        self.assertFalse(any(x[1]=='POST' for x in calls))
        with self.assertRaises(ValueError):s.cancel_ancestors(snapshot(chain(2),0),get=api)
