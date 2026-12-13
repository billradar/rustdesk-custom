import unittest
from unittest.mock import patch
from scripts.release import compat_proof as proof


class Proof(unittest.TestCase):
    def test_binding(self):
        key = proof.identity('a'*40,'1.5.5','b'*40)
        self.assertNotEqual(key, proof.identity('c'*40,'1.5.5','b'*40))
        self.assertNotEqual(key, proof.identity('a'*40,'1.5.5','c'*40))

    def test_verified_job(self):
        revision='d'*40
        run=dict(id=10,run_attempt=2,head_sha=revision,path=proof.PATH,head_branch='main',
                 head_repository=dict(full_name=proof.REPO),repository=dict(full_name=proof.REPO),
                 event='workflow_dispatch',status='completed',conclusion='success')
        job=dict(run_id=10,run_attempt=2,head_sha=revision,status='completed',
                 conclusion='success',name='Compatibility '+'a'*64)
        with patch.object(proof,'api',return_value=dict(jobs=[job])):
            self.assertTrue(proof.proven(run,revision,'a'*64))
            self.assertFalse(proof.proven(run,revision,'b'*64))
            for delta in (dict(run_attempt=1),dict(path='other'),dict(head_branch='dev'),
                          dict(head_repository={}),dict(conclusion='failure'),dict(event='pull_request')):
                self.assertFalse(proof.proven(dict(run,**delta),revision,'a'*64))
            job['conclusion']='skipped'
            self.assertFalse(proof.proven(run,revision,'a'*64))

    def test_probe_or_proof(self):
        data=dict(upstream_sha='a'*40,version='1.5.5',upstream_tag='1.5.5')
        with patch.dict(proof.os.environ,GITHUB_SHA='b'*40,COORDINATED_HEAD=''), patch.object(proof,'history',return_value=[]), patch('subprocess.run') as start:
            self.assertIsNone(proof.find_or_probe(data))
            self.assertIn('release_mode=dry-run',start.call_args.args[0])
            self.assertIn('expected_sha='+'a'*40,start.call_args.args[0])
        with patch.dict(proof.os.environ,GITHUB_SHA='b'*40), patch.object(proof,'history',return_value=[dict(id=1,run_attempt=2)]), patch.object(proof,'proven',return_value=True):
            self.assertEqual(proof.find_or_probe(data),'1:2:'+'a'*40)

    def test_probe_cannot_create_a_draft(self):
        from scripts.release import nightly
        with patch.dict(proof.os.environ,STABLE_PROBE='1.5.5',RELEASE_MODE='draft'), patch.object(nightly,'api',return_value={'default_branch':'master'}):
            with self.assertRaisesRegex(ValueError,'Only the main router'):
                nightly.discover()

    def test_token_binding(self):
        with patch.object(proof,'api',return_value=dict(id=1,run_attempt=2)),patch.object(proof,'proven',return_value=True):
            proof.verify_record('1:2:'+'a'*40,'a'*40,'1.5.5','b'*40)
            for token in ('1:1:'+'a'*40,'1:2:'+'c'*40,'bad'):
                with self.assertRaises(ValueError):
                    proof.verify_record(token,'a'*40,'1.5.5','b'*40)

    def test_same_head_routes_wait_one_poll(self):
        data=dict(upstream_sha='a'*40,version='1.5.5',upstream_tag='1.5.5')
        with patch.dict(proof.os.environ,GITHUB_SHA='b'*40,COORDINATED_HEAD='a'*40,GITHUB_RUN_ID='9'), \
             patch.object(proof,'history',return_value=[]),patch('subprocess.run') as start, \
             patch.object(proof,'api',side_effect=[dict(workflow_runs=[]),
                 dict(workflow_runs=[dict(id=8,status='completed')]),
                 dict(artifacts=[dict(name='upstream-history-8-1-'+'a'*40)])]):
            proof.find_or_probe(data)
            start.assert_not_called()
            proof.find_or_probe(data)
            start.assert_called_once()

    def test_official_tag_and_proof_rechecked_before_draft(self):
        import json
        import tempfile
        from pathlib import Path
        sha='a'*40
        token='15:1:'+sha
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'event'
            path.write_text(json.dumps(dict(inputs=dict(release_mode='draft',compatibility_proof=token,upstream_ref='1.5.5'))))
            env=dict(GITHUB_EVENT_PATH=str(path),GITHUB_REPOSITORY=proof.REPO,GITHUB_SHA='b'*40,
                     GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',
                     GITHUB_WORKFLOW_REF=f'{proof.REPO}/.github/workflows/tag.yml@refs/heads/main')
            data=dict(upstream_tag='1.5.5',version='1.5.5',upstream_sha=sha)
            with patch.dict(proof.os.environ,env),patch.object(proof,'api',return_value=dict(object=dict(sha=sha,type='commit'))),patch.object(proof,'verify_record') as check:
                self.assertEqual(proof.verify_dispatch(data),token)
                check.assert_called_once_with(token,sha,'1.5.5','b'*40)
                with patch.dict(proof.os.environ,GITHUB_REF='refs/heads/dev'),self.assertRaises(ValueError):
                    proof.verify_dispatch(data)
                with patch.object(proof,'api',return_value=dict(object=dict(sha='f'*40,type='commit'))),self.assertRaises(ValueError):
                    proof.verify_dispatch(data)
