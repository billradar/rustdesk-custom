"""Test the real owner-only metadata entry; mocks never dispatch or run candidate code."""
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml

from scripts.ci import bfp_admission_only as a
from scripts.ci.contracts import test_bfp_candidate as fixtures

REPOSITORY, NOW = fixtures.REPOSITORY, fixtures.NOW
from scripts.ci.planner import ROOT

MAIN, RUN, WID = 'a'*40, 12, 13
OWNER = dict(login=a.OWNER, id=a.OWNER_ID)


class Controller(unittest.TestCase):
    def setUp(self):
        self.cif = fixtures.Candidate(methodName='test_valid_tip_keeps_ci_only_boundaries')
        self.cif.setUp()
        self.env = dict(GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted',
                        GITHUB_REPOSITORY=a.candidate.REPO, GITHUB_REPOSITORY_ID=str(a.candidate.REPO_ID),
                        GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_REF=a.REF, GITHUB_REF_PROTECTED='true',
                        GITHUB_WORKFLOW_REF=f'{a.candidate.REPO}/{a.PATH}@{a.REF}', GITHUB_WORKFLOW_SHA=MAIN,
                        GITHUB_SHA=MAIN, GITHUB_RUN_ATTEMPT='1', GITHUB_RUN_ID=str(RUN),
                        GITHUB_ACTOR=a.OWNER, GITHUB_ACTOR_ID=str(a.OWNER_ID), CIF_STACK_TOKEN='fixture')
        self.event = dict(sender=OWNER, repository=REPOSITORY, ref='main',
                          inputs={k: str(v) for k,v in self.cif.request.items()})
        self.run = dict(id=RUN, workflow_id=WID, run_attempt=1, status='in_progress', path=a.PATH,
                        actor=OWNER, event='workflow_dispatch', head_branch='main', head_sha=MAIN,
                        repository=REPOSITORY, head_repository=REPOSITORY)

    def get(self, url):
        if url == '':
            return dict(REPOSITORY, owner=OWNER, default_branch='main')
        if url == '/actions/workflows/bfp-candidate-admission.yml':
            return dict(id=WID, path=a.PATH, state='active')
        if url == f'/actions/runs/{RUN}':
            return deepcopy(self.run)
        return self.cif.get(url)

    def test_metadata_only_manual_controller_workflow(self):
        w = yaml.safe_load((ROOT / a.PATH).read_text())
        self.assertEqual(set(w['on']), {'workflow_dispatch'})
        self.assertEqual(set(w['on']['workflow_dispatch']['inputs']), a.candidate.REQUEST_KEYS)
        self.assertEqual(w['permissions'], dict(contents='read', actions='read', **{'pull-requests':'read'}))
        self.assertEqual(set(w['jobs']), {'inspect'})
        job = w['jobs']['inspect']
        self.assertEqual(job['runs-on'], 'ubuntu-22.04')
        self.assertEqual(len(job['steps']), 3)
        pre, checkout, execute = job['steps']
        self.assertIn(a.REF, pre['run'])
        self.assertIn('GITHUB_ACTOR_ID', pre['run'])
        self.assertIn('GITHUB_WORKFLOW_SHA', pre['run'])
        self.assertEqual(checkout['with'], {'ref':'${{ github.sha }}','fetch-depth':1,'persist-credentials':False,'submodules':False})
        self.assertEqual(execute['run'], 'python3 -m scripts.ci.bfp_admission_only')

    def test_deny_wrong_ref_actor_repository_workflow_attempt_and_stale_main(self):
        self.assertEqual(a.context(self.env, self.event, self.get, MAIN)['run_id'], RUN)
        for key, value in dict(GITHUB_REF='refs/heads/stack/other', GITHUB_REF_PROTECTED='false',
                               GITHUB_WORKFLOW_SHA='b'*40, GITHUB_ACTOR_ID='9',
                               GITHUB_WORKFLOW_REF='unreviewed.yml@refs/heads/main',
                               GITHUB_RUN_ATTEMPT='2', GITHUB_EVENT_NAME='push', RUNNER_ENVIRONMENT='self-hosted').items():
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'owner-dispatched'):
                a.context(dict(self.env, **{key:value}), self.event, self.get, MAIN)
        with patch.dict(self.cif.root['commit'], sha='b'*40):
            with self.assertRaisesRegex(ValueError, 'default branch'):
                a.context(self.env, self.event, self.get, MAIN)
        with patch.dict(self.run, path='.github/workflows/swap.yml'):
            with self.assertRaisesRegex(ValueError, 'live canonical'):
                a.context(self.env, self.event, self.get, MAIN)
        with self.assertRaisesRegex(ValueError, 'owner-dispatched'):
            a.context(self.env, dict(self.event, sender={'login':a.OWNER,'id':9}), self.get, MAIN)

    def test_fetch_exact_public_merge_as_data_with_scrubbed_environment(self):
        with patch.dict(os.environ, dict(self.env, HTTPS_PROXY='http://proxy.invalid:8080')), patch.object(a.candidate, 'git', side_effect=[b'true\n', b'd'*40+b'\n']), \
             patch.object(a.subprocess, 'run') as run:
            a.fetch_candidate(self.cif.request, self.get)
            command = run.call_args.args[0]
            clean = run.call_args.kwargs['env']
            self.assertEqual(command[-2:], ['https://github.com/'+a.candidate.REPO+'.git', 'refs/pull/2/merge'])
            self.assertIn('--unshallow', command)
            self.assertIn('--no-recurse-submodules', command)
            self.assertNotIn('checkout', command)
            self.assertNotIn('CIF_STACK_TOKEN', clean)
            self.assertNotIn('GH_TOKEN', clean)
            self.assertEqual(clean['HTTPS_PROXY'], 'http://proxy.invalid:8080')
        with patch.dict(self.cif.rows[1], merge_commit_sha='a'*40), patch.object(a.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'changed before object fetch'):
                a.fetch_candidate(self.cif.request, self.get)
            run.assert_not_called()

    def test_real_controller_entry_reaches_same_verifier_and_writes_read_only_summary(self):
        c = self.cif
        real = a.candidate.resolve
        def resolve(request, get, inventory, download):
            return real(request, get, inventory, download, ancestor=c.ancestor, read_parents=c.parents,
                        read_file=c.file, clock=lambda: NOW)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            event = p/'event.json'
            event.write_text(json.dumps(self.event))
            summary = p/'summary.md'
            with patch.dict(os.environ, dict(self.env, GITHUB_EVENT_PATH=str(event), GITHUB_STEP_SUMMARY=str(summary))), \
                 patch.object(a.candidate, 'git', return_value=MAIN.encode()+b'\n'), \
                 patch.object(a, 'fetch_candidate') as fetch, \
                 patch.object(a.branch_ci, 'get', side_effect=self.get), \
                 patch.object(a.stack_ci, 'fetch_rows', return_value=c.rows), \
                 patch.object(a.branch_ci, 'gh', side_effect=lambda path: c.download(int(path.split('/')[-2]))), \
                 patch.object(a.candidate, 'resolve', side_effect=resolve), patch('sys.stdout', new_callable=StringIO) as out:
                # Supply a dynamically injected fetch instead of its real transport.
                real_inspect = a.inspect
                with patch.object(a, 'inspect', side_effect=lambda *args: real_inspect(*args, fetch=fetch)):
                    a.main()
                fetch.assert_called_once()
                evidence = json.loads(out.getvalue())
            found = summary.read_text()
            self.assertIs(evidence['execution_authorized'], False)
            self.assertIs(evidence['release_eligible'], False)
            self.assertEqual(evidence['controller']['custom_sha'], MAIN)
            self.assertIn('No experiment ran', found)

    def test_invalid_inputs_never_fetch(self):
        for extra in ({'pr':'../380'}, {'cif_run':'0'}, {'merge':'main'}, {'execute':'yes'}):
            bad = dict(self.event, inputs=dict(self.event['inputs'], **extra))
            with patch.object(a.candidate, 'git', return_value=MAIN.encode()+b'\n'), \
                 patch.object(a, 'fetch_candidate') as fetch:
                with self.assertRaises(ValueError):
                    a.inspect(self.env, bad, self.get, None, None, fetch=fetch)
                fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
