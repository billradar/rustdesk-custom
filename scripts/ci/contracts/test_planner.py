import subprocess
import tempfile
import unittest
from pathlib import Path
from scripts.ci.planner import plan, gate, git_paths, concurrency

SHA='1'*40
import json
MATRIX=json.loads((Path(__file__).resolve().parents[3]/'metadata/platform/matrix.json').read_text())

class Tests(unittest.TestCase):
    def p(self, paths, **kwargs):
        return plan(MATRIX,paths,**dict(event='pull_request',custom_sha=SHA,**kwargs))
    def test_docs(self): self.assertEqual(self.p(['README.md'])['level'],'L0')
    def test_unknown_docs(self): self.assertEqual(self.p(['docs/audits/evidence.json'])['level'],'L3')
    def test_unknown_markdown(self): self.assertEqual(self.p(['docs/audits/policy.md'])['level'],'L3')
    def test_windows(self): self.assertEqual(len(self.p(['scripts/build/windows.sh'])['targets']),4)
    def test_linux(self): self.assertEqual(len(self.p(['scripts/build/linux.sh'])['targets']),4)
    def test_android(self): self.assertEqual(len(self.p(['scripts/build/android.sh'])['targets']),3)
    def test_multiple(self): self.assertEqual(len(self.p(['scripts/build/windows.sh','scripts/build/linux.sh'])['targets']),8)
    def test_sos(self): self.assertEqual(len(self.p(['patchsets/v4/sos/0001.patch'])['targets']),6)
    def test_sos_plus_linux(self): self.assertEqual(len(self.p(['patchsets/v4/sos/0001.patch','scripts/build/linux.sh'])['targets']),8)
    def test_common(self): self.assertEqual(len(self.p(['patchsets/v4/common/0001.patch'])['targets']),15)
    def test_shared_bridge(self): self.assertEqual(self.p(['scripts/build/generate_flutter344_bridge.sh'])['level'],'L3')
    def test_signing(self): self.assertEqual(self.p(['scripts/signing/foo.py'])['level'],'L3')
    def test_missing(self): self.assertEqual(self.p(None)['level'],'L3')
    def test_empty(self): self.assertEqual(self.p([])['level'],'L3')
    def test_force(self): self.assertEqual(self.p(['README.md'],force=True)['level'],'L3')
    def test_determinism(self): self.assertEqual(self.p(['README.md','scripts/build/linux.sh']),self.p(['scripts/build/linux.sh','README.md']))
    def test_concurrency(self):
        for event in ('pull_request','push','workflow_dispatch','schedule'):
            self.assertEqual(concurrency(event,'a/b',branch='topic'),('cif-branch-a/b-topic',True))
        self.assertNotEqual(concurrency('pull_request','a/b',branch='topic'),concurrency('pull_request','a/b',branch='other'))
        self.assertNotEqual(concurrency('pull_request','a/b',branch='topic'),concurrency('pull_request','fork/b',branch='topic'))
        self.assertEqual(concurrency('workflow_dispatch','a/b',branch='main',router=True),('action-created-ci',False))
        self.assertFalse(concurrency('workflow_dispatch','a/b',branch='main',upstream_ref='1.5.3',custom_sha=SHA)[1])
    def test_dynamic_stack_concurrency(self):
        import yaml
        wf=yaml.safe_load((Path(__file__).resolve().parents[3]/'.github/workflows/ci.yml').read_text())
        group=wf['concurrency']['group']
        self.assertNotIn('CIF_STACK_TIP',group)
        self.assertNotIn('stack/cif-',group)
        self.assertEqual(wf['concurrency'], {'group':'rustdesk-custom-global-v1','queue':'max','cancel-in-progress':False})
        self.assertNotIn('concurrency',wf['jobs']['native'])
        control=yaml.safe_load((Path(__file__).resolve().parents[3]/'.github/workflows/stack-ci-control.yml').read_text())
        cond=control['jobs']['cancel-ancestor-ci']['if']
        self.assertNotIn('stack/cif-',cond)
        self.assertIn('github.event.pull_request.draft == true',cond)
        self.assertIn('github.event.pull_request.base.repo.full_name == github.repository',cond)
        self.assertIn('closed',control['on']['pull_request']['types'])
        restore=control['jobs']['restore-parent-ci']
        self.assertIn("github.event.action == 'closed'",restore['if'])
        self.assertIn('github.event.pull_request.merged == false',restore['if'])
        self.assertEqual(restore['permissions']['actions'],'write')
        self.assertEqual(restore['steps'][0]['with']['ref'],'${{ github.event.pull_request.head.sha }}')
        self.assertIn('scripts.ci.stack_lifecycle',restore['steps'][1]['run'])
    def test_gate(self):
        p=self.p(['scripts/build/windows.sh']); args=dict(custom_sha=SHA,run_id=5,run_attempt=1)
        receipts=[dict(job=j,result='success',plan_digest=p['plan_digest'],**args) for j in p['required']]
        self.assertEqual(gate(p,receipts,**args),[])
        self.assertTrue(gate(p,receipts[:-1],**args))
        self.assertTrue(gate(p,receipts+[receipts[0]],**args))
        for status in ['failure','cancelled','skipped','missing']:
            self.assertTrue(gate(p,[dict(receipts[0],result=status)]+receipts[1:],**args))
        self.assertTrue(gate(p,[dict(receipts[0],run_attempt=2)]+receipts[1:],**args))
        self.assertTrue(gate(p,[dict(receipts[0],custom_sha='2'*40)]+receipts[1:],**args))
        with self.assertRaises(ValueError): gate(dict(p,required=['fast']),receipts,**args)
    def test_git_diff(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*a): return subprocess.check_output(['git','-C',d,*a],stderr=subprocess.DEVNULL).decode().strip()
            git('init');git('config','user.email','test@example.invalid');git('config','user.name','Test')
            root=Path(d); (root/'README.md').write_text('readme');(root/'old.py').write_text('functional');git('add','.');git('commit','-m','base');base=git('rev-parse','HEAD')
            git('mv','old.py','new.py');git('commit','-m','rename');(root/'README.md').write_text('updated');git('add','.');git('commit','-m','docs');head=git('rev-parse','HEAD')
            for event in ['pull_request','push']:
                self.assertEqual(git_paths(event,base,head,d),['README.md','new.py','old.py'])
            self.assertIsNone(git_paths('push','0'*40,head,d))
            self.assertIsNone(git_paths('pull_request','2'*40,head,d))

if __name__=='__main__': unittest.main()
