"""Offline contracts: no real Actions API or runner needed."""
from __future__ import annotations
import base64
import copy
import hashlib
import itertools
import unittest
from urllib.parse import urlsplit, parse_qs
from urllib.error import HTTPError
from scripts.ci import global_scheduler as cgs


def run(n, *, branch='topic', head=cgs.REPO, path=cgs.CI_PATH, status='queued', event='pull_request', attempt=1, title=None):
    return dict(id=1000+n, workflow_id=5 if path==cgs.CI_PATH else 6 if path==cgs.MAIN_PATH else 7,
                run_number=n, run_attempt=attempt, head_sha=('%040x'%n), path=path+'@refs/heads/main',
                head_repository={'full_name':head}, repository={'full_name':cgs.REPO},
                head_branch=branch, status=status, event=event,
                display_title=title if title is not None else 'CIF branch '+branch)


class Fake:
    def __init__(self,rows):
        self.rows={r['id']:copy.deepcopy(r) for r in rows};self.posts=[];self.overrides={};self.corrupt=None
    def get(self,path):
        if path in self.overrides:
            val=self.overrides[path]
            return val() if callable(val) else copy.deepcopy(val)
        url=urlsplit(path);parts=url.path.split('/')
        if url.path.startswith('/actions/runs/'):
            return copy.deepcopy(self.rows[int(parts[-1])])
        if url.path.startswith('/actions/workflows/'):
            file=parts[3];wf='.github/workflows/'+file
            if len(parts)==4:
                return dict(path=wf,id=5 if wf==cgs.CI_PATH else 6)
            q=parse_qs(url.query);status=q['status'][0];page=int(q['page'][0]);size=int(q['per_page'][0])
            rows=[r for r in self.rows.values() if cgs.workflow_path(r)==wf and r['status']==status]
            rows.sort(key=lambda r:r['run_number'],reverse=True)
            if self.corrupt == (wf,status):
                return dict(workflow_runs=rows[:size],total_count=1001)
            return dict(workflow_runs=copy.deepcopy(rows[(page-1)*size:page*size]),total_count=len(rows))
        raise AssertionError(path)
    def cancel(self,rid):
        self.posts.append(rid)
        # Real API only requests cancellation; fake models a delayed release.


class SchedulerTests(unittest.TestCase):
    def test_same_branch_only_newest_survives(self):
        f=Fake([run(1,status='in_progress'),run(2),run(3,status='pending')]);r=cgs.reconcile(f.get,f.cancel)
        self.assertEqual(f.posts,[1002,1001]);self.assertEqual({x['superseded_by'] for x in r['accepted']},{1003})
        self.assertEqual(f.rows[1001]['status'],'in_progress')  # accepted is not terminal
    def test_different_branches_wait(self):
        f=Fake([run(1,branch='a'),run(2,branch='b')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_fork_identity_is_independent(self):
        f=Fake([run(1,head='fork/other'),run(2)]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_exact_upstream_is_never_cancelled(self):
        f=Fake([run(1,event='workflow_dispatch',title='CIF exact-upstream compatibility'),run(2)]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_exact_run_cannot_cancel_normal(self):
        f=Fake([run(1),run(2,event='workflow_dispatch',title='CIF exact-upstream compatibility')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_cd_never_cancelled(self):
        f=Fake([run(1,path='.github/workflows/tag.yml',event='workflow_dispatch'),run(2),run(3,path='.github/workflows/nightly.yml',event='workflow_dispatch')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_old_rerun_cannot_preempt_newer(self):
        f=Fake([run(1,attempt=4,status='in_progress'),run(2,attempt=1)]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[1001])
    def test_terminal_history_not_cancelled(self):
        for status in ('completed','failure','cancelled'):
            with self.subTest(status=status):
                f=Fake([run(1,status=status),run(2)]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_cancelled_newest_does_not_cancel_old(self):
        f=Fake([run(1),run(2,status='completed')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_all_normal_event_types_share_scope(self):
        for a,b in itertools.product(cgs.EVENTS,repeat=2):
            with self.subTest(a=a,b=b):
                f=Fake([run(1,event=a),run(2,event=b)]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[1001])
    def test_new_attempt_race(self):
        f=Fake([run(1),run(2)]);f.overrides['/actions/runs/1001']=run(1,attempt=2)
        r=cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[]);self.assertEqual(r['skipped'],[1001])
    def test_new_completed_race(self):
        f=Fake([run(1),run(2)]);f.overrides['/actions/runs/1002']=run(2,status='completed')
        cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_head_changed_race(self):
        f=Fake([run(1),run(2)]);f.overrides['/actions/runs/1001']=dict(run(1),head_sha='a'*40)
        cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_foreign_repository_rejected(self):
        row=run(1);row['repository']['full_name']='other/repo';f=Fake([row,run(2)])
        with self.assertRaises(cgs.Refused):cgs.reconcile(f.get,f.cancel)
        self.assertEqual(f.posts,[])
    def test_unknown_title_does_not_grant_cancel(self):
        f=Fake([run(1),run(2,title='something else')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[])
    def test_incomplete_inventory_no_posts(self):
        f=Fake([run(1),run(2)]);f.corrupt=(cgs.MAIN_PATH,'requested')
        with self.assertRaises(cgs.Refused):cgs.reconcile(f.get,f.cancel)
        self.assertEqual(f.posts,[])
    def test_paginated_active_runs(self):
        f=Fake([run(i) for i in range(1,104)]);r=cgs.reconcile(f.get,f.cancel)
        self.assertEqual(len(f.posts),102);self.assertNotIn(1103,f.posts)
        self.assertEqual({r['superseded_by'] for r in r['accepted']},{1103})
    def test_ambiguous_order_no_posts(self):
        a=run(1);b=dict(run(2),run_number=1);f=Fake([a,b]);
        with self.assertRaises(cgs.Refused):cgs.reconcile(f.get,f.cancel)
        self.assertEqual(f.posts,[])
    def test_main_upstream_lane(self):
        f=Fake([run(1,path=cgs.MAIN_PATH,branch='main',event='schedule'),run(2,path=cgs.MAIN_PATH,branch='main',event='workflow_dispatch'),run(3,path=cgs.MAIN_PATH,branch='other',event='workflow_dispatch'),run(4,branch='main')]);cgs.reconcile(f.get,f.cancel);self.assertEqual(f.posts,[1001])
    def test_conflict_completion_is_not_counted_as_accepted(self):
        f=Fake([run(1),run(2)])
        def cancel(rid):
            f.posts.append(rid);f.rows[rid]['status']='completed';raise HTTPError('https://api.github.com',409,'conflict',{},None)
        result=cgs.reconcile(f.get,cancel);self.assertEqual(f.posts,[1001]);self.assertEqual(result['accepted'],[]);self.assertEqual(result['skipped'],[1001])
    def test_ambiguous_post_is_not_retried(self):
        f=Fake([run(1),run(2)])
        def cancel(rid):f.posts.append(rid);raise TimeoutError('network')
        with self.assertRaises(TimeoutError):cgs.reconcile(f.get,cancel)
        self.assertEqual(f.posts,[1001])
    def test_recovery_exact_queued_blob(self):
        row=run(1,status='completed');raw=('name: CI\n'+cgs.LOCK_BLOCK+'jobs: {}\n').encode()
        def get(path):
            self.assertIn('ref='+row['head_sha'],path)
            return dict(type='file',path=cgs.CI_PATH,encoding='base64',content=base64.b64encode(raw).decode(),sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest())
        self.assertTrue(cgs.require_queued_revision(row,get))
        for raw in (b'name: old\nconcurrency:\n  group: old\n',b'name: old\n  concurrency:\n  group: rustdesk-custom-global-v1\n  queue: max\n  cancel-in-progress: false\n'):
            with self.assertRaises(cgs.Refused):cgs.require_queued_revision(row,get)
    def test_recovery_wrong_blob(self):
        row=run(1,status='completed');raw=('name: CI\n'+cgs.LOCK_BLOCK).encode()
        with self.assertRaises(cgs.Refused):cgs.require_queued_revision(row,lambda _:dict(type='file',path=cgs.CI_PATH,encoding='base64',content=base64.b64encode(raw).decode(),sha='b'*40))
    def test_recovery_fork_denied_before_fetch(self):
        with self.assertRaises(cgs.Refused):cgs.require_queued_revision(run(1,head='fork/repo'),lambda _:self.fail('unexpected fetch'))
    def test_trusted_controller_context(self):
        env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=cgs.REPO,GITHUB_REF='refs/heads/main',GITHUB_WORKFLOW_REF=cgs.REPO+'/.github/workflows/cgs-control.yml@refs/heads/main',GITHUB_EVENT_NAME='workflow_run',GITHUB_SHA='a'*40)
        cgs.context(env)
        for k,v in [('GITHUB_REF','refs/heads/topic'),('GITHUB_EVENT_NAME','pull_request'),('GITHUB_WORKFLOW_REF','other'),('GITHUB_SHA','0'*40),('GITHUB_REPOSITORY','fork/repo')]:
            with self.subTest(k=k),self.assertRaises(cgs.Refused):cgs.context(dict(env,**{k:v}))

if __name__=='__main__':unittest.main()
