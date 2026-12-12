"""Closed leaf restoration: exact snapshot, full replay and mutation guards."""
import copy
import unittest
from scripts.ci import stack_lifecycle as l
from scripts.ci import stack_ci as s
from scripts.ci.contracts.test_stack_ci import chain, run

CLOSE='2026-12-12T02:00:00Z'
BEFORE='2026-12-12T01:00:00Z'
AFTER='2026-12-12T03:00:00Z'
ENV=dict(GITHUB_EVENT_NAME='pull_request',GITHUB_REPOSITORY=s.REPO)


def setup(count=3):
    rows=chain(count)
    child=rows.pop();child.update(state='closed',merged=False,closed_at=CLOSE,merged_at=None)
    event=dict(action='closed',number=child['number'],pull_request=copy.deepcopy(child))
    return rows,child,event


def candidate(rows,child,event):
    return l.closed_leaf(event,ENV,rows,lambda _:child,lambda a,b:True)


class LifecycleTests(unittest.TestCase):
    def test_leaf_and_singleton(self):
        for n in (2,3,7):
            rows,child,event=setup(n);state=candidate(rows,child,event)
            self.assertEqual(state['parent'],l.entry(rows[-1]))
            self.assertEqual(state['child'],l.entry(child))
            self.assertEqual(state['stack'] is None,n==2)

    def test_refuses_unsafe_close(self):
        for kind in ('merged','reopened','changed_parent','fork','sibling','descendant','non_draft','stale_close','no_parent'):
            rows,child,event=setup()
            if kind=='merged':event['pull_request']['merged']=True
            if kind=='reopened':child['state']='open'
            if kind=='changed_parent':rows[-1]['head']['sha']='e'*40
            if kind=='fork':event['pull_request']['head']['repo']={'full_name':'fork/repo'}
            if kind=='sibling':
                sibling=copy.deepcopy(child);sibling.update(number=999,state='open');sibling['head']['ref']='sibling';rows.append(sibling)
            if kind=='descendant':
                kid=chain(4)[-1];rows.append(kid)
            if kind=='non_draft':rows[-1]['draft']=False
            if kind=='stale_close':child['closed_at']=AFTER
            if kind=='no_parent':rows=[]
            self.assertIsNone(candidate(rows,child,event),kind)

    def test_ancestry_and_broken_parent(self):
        rows,child,event=setup()
        with self.assertRaisesRegex(ValueError,'ancestry'):
            l.closed_leaf(event,ENV,rows,lambda _:child,lambda a,b:False)
        rows.pop(0)
        with self.assertRaises(ValueError):candidate(rows,child,event)

    def fake(self, *, active=False, newer=False, after=False):
        rows,child,event=setup();state=candidate(rows,child,event)
        parent=run(state['parent'],42)
        parent.update(run_number=10,run_attempt=1,created_at=BEFORE,run_started_at=AFTER if after else BEFORE,
                      status='in_progress' if active else 'completed',conclusion=None if active else 'cancelled')
        leaf=run(state['child'],43);leaf.update(run_number=11,run_attempt=1,created_at=BEFORE)
        calls=[]
        def api(path,method='GET'):
            if method=='POST':
                calls.append(path)
                if path.endswith('/42/cancel'):parent.update(status='completed',conclusion='cancelled')
                if path.endswith('/42/rerun'):parent.update(status='queued',run_attempt=2,run_started_at=AFTER)
                if path.endswith('/43/cancel'):leaf.update(status='completed',conclusion='cancelled')
                return None
            if 'workflows/' in path:
                if 'branch='+__import__('urllib.parse',fromlist=['quote_plus']).quote_plus(state['parent']['head_ref']) in path:
                    return dict(workflow_runs=[parent,dict(parent,id=44,run_number=12,head_sha='f'*40)] if newer else [parent])
                return dict(workflow_runs=[leaf,dict(leaf,id=45,path='.github/workflows/tag.yml')])
            if path.endswith('/43'):return leaf
            raise AssertionError(path)
        return state,api,calls

    def test_restore_and_duplicate(self):
        state,api,calls=self.fake()
        result=l.restore(state,lambda:state,api,lambda _:None)
        self.assertEqual(result['result'],'PARENT_RERUN_ACCEPTED')
        self.assertEqual(calls,['/actions/runs/42/rerun','/actions/runs/43/cancel'])
        calls.clear()
        self.assertEqual(l.restore(state,lambda:state,api,lambda _:None)['result'],'PARENT_ALREADY_REVALIDATING')
        self.assertEqual(calls,[])

    def test_active_preclose_parent_replaced(self):
        state,api,calls=self.fake(active=True)
        self.assertEqual(l.restore(state,lambda:state,api,lambda _:None)['result'],'PARENT_RERUN_ACCEPTED')
        self.assertEqual(calls,['/actions/runs/42/cancel','/actions/runs/42/rerun','/actions/runs/43/cancel'])

    def test_newer_or_changed_topology_never_mutates(self):
        state,api,calls=self.fake(newer=True)
        with self.assertRaisesRegex(ValueError,'not exact'):l.restore(state,lambda:state,api,lambda _:None)
        self.assertEqual(calls,[])
        state,api,calls=self.fake()
        with self.assertRaisesRegex(ValueError,'changed'):l.restore(state,lambda:None,api,lambda _:None)
        self.assertEqual(calls,[])

    def test_root_full(self):
        rows,child,event=setup(2);root=rows[0]
        env=dict(ENV,GITHUB_RUN_ATTEMPT='2')
        pe=dict(pull_request=root)
        self.assertTrue(l.restored_root(env,pe,lambda _:[child],lambda a,b:True))
        self.assertFalse(l.restored_root(env,pe,lambda _:[],lambda a,b:True))
        self.assertTrue(l.restored_root(env,pe,lambda _:None,lambda a,b:True))
        child['base']['sha']='f'*40
        self.assertFalse(l.restored_root(env,pe,lambda _:[child],lambda a,b:True))
