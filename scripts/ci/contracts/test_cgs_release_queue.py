"""Structural tests for the release/control-plane critical section."""
import copy
import json
import unittest
from pathlib import Path
import yaml
from scripts.ci.global_scheduler_contract import GROUP, RELEASE_GROUP, RELEASE_JOBS, RELEASE_LOCK, check

ROOT=Path(__file__).resolve().parents[3]

class ReleaseQueueTests(unittest.TestCase):
    def setUp(self):
        self.policy=json.loads((ROOT/'metadata/ci/global-scheduler-policy.json').read_text())
        self.workflows={}
        root_lock={'group':GROUP,'queue':'max','cancel-in-progress':'false'}
        for category in ('root','dual_use','reusable','control'):
            for name in self.policy[category]:
                events={'workflow_call':{}} if category=='reusable' else {'workflow_dispatch':{}}
                w={'name':name,'on':events,'jobs':{'noop':{'runs-on':'ubuntu-22.04','steps':[]}}}
                if category=='root':w['concurrency']=copy.deepcopy(root_lock)
                if category=='dual_use':
                    events['workflow_call']={}
                    w['concurrency']=dict(root_lock,group=("${{ startsWith(github.workflow_ref, format('{0}/.github/workflows/"+name+"@', github.repository)) "
                            "&& '"+GROUP+"' || format('cgs-child-"+name+"-{0}', github.run_id) }}"))
                if category=='control':w['jobs']['noop']['concurrency']=copy.deepcopy(RELEASE_LOCK)
                for jid in RELEASE_JOBS.get(name,set()):
                    w['jobs'][jid]={'runs-on':'ubuntu-22.04','steps':[],'concurrency':copy.deepcopy(RELEASE_LOCK)}
                self.workflows[name]=w
    def verify(self):
        return check({n:yaml.safe_dump(w,sort_keys=False) for n,w in self.workflows.items()},self.policy)
    def test_release_and_all_controls_share_nonpreemptive_queue(self):
        self.assertEqual(self.verify(),33)
    def test_each_publication_job_requires_guard(self):
        for name,ids in RELEASE_JOBS.items():
            for jid in ids:
                with self.subTest(name=name,jid=jid):
                    lock=self.workflows[name]['jobs'][jid].pop('concurrency')
                    with self.assertRaisesRegex(ValueError,'missing protected release queue'):self.verify()
                    self.workflows[name]['jobs'][jid]['concurrency']=lock
    def test_every_control_job_waits(self):
        for name in self.policy['control']:
            with self.subTest(name=name):
                self.workflows[name]['jobs']['extra']={'runs-on':'ubuntu-22.04','steps':[]}
                with self.assertRaisesRegex(ValueError,'missing protected release queue'):self.verify()
                del self.workflows[name]['jobs']['extra']
    def test_no_preemption_or_single_slot(self):
        for key,value in [('cancel-in-progress','true'),('queue','single'),('group','other')]:
            with self.subTest(key=key):
                self.workflows['publish-stable.yml']['jobs']['publish']['concurrency']=dict(RELEASE_LOCK,**{key:value})
                with self.assertRaisesRegex(ValueError,'missing protected release queue'):self.verify()
    def test_new_release_writer_requires_review(self):
        self.workflows['nightly.yml']['jobs']['future-publish']={'permissions':{'contents':'write'},'steps':[]}
        with self.assertRaisesRegex(ValueError,'unclassified release writer'):self.verify()
    def test_new_app_token_writer_requires_review(self):
        self.workflows['tag.yml']['jobs']['future-publish']={'steps':[{'uses':'actions/create-github-app-token@abc','with':{'permission-contents':'write'}}]}
        with self.assertRaisesRegex(ValueError,'unclassified release writer'):self.verify()
    def test_no_double_acquire_root_lock(self):
        self.workflows['tag.yml']['jobs']['draft']['concurrency']['group']=GROUP
        with self.assertRaisesRegex(ValueError,'nested global lease'):self.verify()
    def test_no_release_lock_at_workflow_level(self):
        self.workflows['cgs-control.yml']['concurrency']=copy.deepcopy(RELEASE_LOCK)
        with self.assertRaisesRegex(ValueError,'release write lease must be job-local'):self.verify()
    def test_signing_lock_remains_independent(self):
        self.workflows['tag.yml']['jobs']['android-sign']={'concurrency':{'group':'rustdesk-android-yubikey-signing','cancel-in-progress':'false'},'steps':[]}
        self.assertEqual(self.verify(),33)

if __name__=='__main__':unittest.main()
