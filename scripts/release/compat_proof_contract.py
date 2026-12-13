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
