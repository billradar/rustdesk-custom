"""Exercise exact historical cleanup, persisted archive confirmation and failures."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import yaml

from scripts.ci import artifact_cleanup as acf, artifact_history as history, artifact_batch as batch
from scripts.ci.contracts.test_artifact_cleanup import Fixture


class BatchTests(unittest.TestCase):
    def plan(self, f, root):
        return history.prepare([42],root/'stage',get=f.get)

    def test_confirmed_plan_deletes_known_mixed_but_retains_metadata(self):
        f = Fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self.plan(f,root)
            data = (root/'stage'/'plan.json').read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            producer = dict(id=77, name='ACF historical artifact scan and cleanup',
                path='.github/workflows/artifact-history.yml', event='workflow_dispatch',
                status='in_progress', run_attempt=1, head_branch='main', head_sha='e'*40,
                repository=dict(id=acf.REPO_ID,full_name=acf.REPO),
                head_repository=dict(id=acf.REPO_ID,full_name=acf.REPO))
            row = dict(id=88, name='acf-history-plan-77-attempt-1', expired=False,
                size_in_bytes=len(data), digest='sha256:'+digest,
                workflow_run=dict(id=77,head_sha='e'*40,head_branch='main',
                    repository_id=acf.REPO_ID,head_repository_id=acf.REPO_ID))
            def get(path):
                if path=='/actions/artifacts/88': return row
                if path=='/actions/runs/77': return producer
                return f.get(path)
            confirmed=batch.confirm_upload(root/'stage',88,77,digest,get=get)
            self.assertEqual(confirmed,plan)
            producer['head_branch']='development'
            with self.assertRaises(ValueError):
                batch.confirm_upload(root/'stage',88,77,digest,get=get)
            self.assertEqual(f.removed,[])
            producer['head_branch']='main'
            with self.assertRaises(ValueError):
                batch.confirm_upload(root/'stage',88,77,'0'*64,get=get)
            extra=root/'stage'/'unexpected.exe'
            extra.write_bytes(b'MZ')
            with self.assertRaises(ValueError):
                batch.confirm_upload(root/'stage',88,77,digest,get=get)
            extra.unlink()
            result=batch.apply(confirmed,root/'receipts',get=f.get,remove=f.delete)
            self.assertEqual(result['runs'][0]['deleted'],[100,101,106])
            self.assertEqual(result['runs'][0]['held'],[107])
            self.assertEqual(set(a['id'] for a in f.rows),{102,103,104,105,107})

    def test_partial_delete_and_safe_compensation(self):
        f=Fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);plan=self.plan(f,root)
            def flaky(aid):
                if aid==100:
                    raise OSError('temporary failure')
                f.delete(aid)
                raise OSError('response lost after deletion')
            first=batch.apply(plan,root/'first',get=f.get,remove=flaky)['runs'][0]
            self.assertEqual(first['result'],'PARTIAL')
            self.assertEqual(first['remaining'],[100])
            self.assertEqual(first['deleted'],[101,106])
            second=batch.apply(plan,root/'second',get=f.get,remove=f.delete)['runs'][0]
            self.assertEqual(second['already_absent'],[101,106])
            self.assertEqual(second['deleted'],[100])
            self.assertEqual(f.removed,[101,106,100])

    def test_new_artifact_missing_proof_or_changed_attempt_blocks(self):
        for change in ('new','proof','attempt','digest'):
            f=Fixture()
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);plan=self.plan(f,root)
                if change=='new': f.add('new-artifact')
                elif change=='proof': f.rows=[a for a in f.rows if a['id']!=102]
                elif change=='attempt': f.run['run_attempt']=2
                else: f.rows[0]['digest']='sha256:'+'f'*64
                result=batch.apply(plan,root/'receipts',get=f.get,remove=f.delete)['runs'][0]
                self.assertEqual(result['result'],'BLOCKED')
                self.assertEqual(f.removed,[])

    def test_history_workflow_permissions_and_defaults(self):
        w=yaml.safe_load((acf.ROOT/'.github/workflows/artifact-history.yml').read_text())
        self.assertEqual(set(w['on']),{'workflow_dispatch'})
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertFalse(w['on']['workflow_dispatch']['inputs']['delete']['default'])
        self.assertNotIn('migrate',w['on']['workflow_dispatch']['inputs'])
        self.assertEqual(w['jobs']['apply']['permissions'],{'contents':'read','actions':'write'})
        self.assertIn('inputs.delete',w['jobs']['apply']['if'])
        self.assertEqual(w['jobs']['apply']['needs'],'prepare')
        for j in w['jobs'].values():
            self.assertIn("github.run_attempt == '1'",j['if'])
            self.assertEqual(j['steps'][0]['with']['ref'],'\x24{{ github.sha }}')
            self.assertFalse(j['steps'][0]['with']['persist-credentials'])
