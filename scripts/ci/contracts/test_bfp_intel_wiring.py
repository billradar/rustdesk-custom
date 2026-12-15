"""Offline, disposable controls: no workflow registration, dispatch or SDK download."""
from contextlib import contextmanager
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from scripts.ci import bfp_intel_wiring as w
from scripts.ci.contracts import test_bfp_admission_only as fixtures

worker, candidate = w.worker, w.candidate
WORKER_PIN = '45866d784d07d6a6a3450a4c226afd7e2e45a9cb'


class StaticReview(unittest.TestCase):
    def test_pin_requires_a_real_commit_and_exact_blob(self):
        with TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            def git(*args):
                return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
            git('init', '-q')
            path = repo/worker.EXECUTOR
            path.parent.mkdir(parents=True)
            def revision(payload):
                path.write_bytes(payload)
                git('add', worker.EXECUTOR)
                git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-qm', 'disposable fixture')
                return git('rev-parse', 'HEAD')
            sha = revision(w.WORKER)
            original = Path.cwd()
            blob = git('rev-parse', 'HEAD:' + worker.EXECUTOR)
            other = revision(w.WORKER + b'\n')
            self.assertEqual(w.controller_from(repo, sha), w._static(sha))
            for pin in ('HEAD', 'refs/heads/main', sha[:12], blob, other):
                with self.assertRaises(ValueError):
                    w.controller_from(repo, pin)
                self.assertEqual(Path.cwd(), original)

    def test_only_pinned_source_preflight_workflow_and_capabilities(self):
        caller_path = Path(worker.CALLER)
        self.assertFalse(caller_path.is_symlink())
        self.assertEqual(caller_path.read_bytes(), w._static(WORKER_PIN))
        executor = Path(worker.EXECUTOR)
        self.assertFalse(executor.is_symlink())
        self.assertEqual(executor.read_bytes(), w.WORKER)
        self.assertEqual(executor.stat().st_mode & 0o777, 0o644)
        for path in Path('.github/workflows').glob('*.y*ml'):
            if path in (executor, caller_path):
                continue
            self.assertNotIn(worker.EXECUTOR.encode(), path.read_bytes())
        caller = yaml.safe_load(caller_path.read_bytes())
        callee = yaml.safe_load(w.WORKER)
        self.assertEqual(set(caller['on']), {'workflow_dispatch'})
        inputs = caller['on']['workflow_dispatch']['inputs']
        self.assertEqual(set(inputs), candidate.REQUEST_KEYS | {'profile'})
        self.assertEqual(inputs['profile']['options'], ['off'])
        self.assertEqual(set(callee['on']), {'workflow_call'})
        self.assertEqual(set(callee['on']['workflow_call']['inputs']), {'ticket'})
        self.assertEqual(caller['permissions'], {})
        self.assertEqual(callee['permissions'], {})
        jobs = caller['jobs']
        self.assertEqual(set(jobs), {'admit', 'prepare', 'recheck'})
        self.assertEqual(jobs['prepare']['permissions'], {})
        self.assertEqual(jobs['prepare']['uses'], f'{candidate.REPO}/{worker.EXECUTOR}@{WORKER_PIN}')
        self.assertIn("github.actor_id == '56966687'", jobs['admit']['if'])
        self.assertIn("github.ref_protected", jobs['admit']['if'])
        self.assertIn("github.run_attempt == '1'", jobs['admit']['if'])
        self.assertEqual(jobs['recheck']['if'], "${{ !cancelled() && needs.admit.result == 'success' }}")
        self.assertEqual(set(jobs['prepare']), {'permissions', 'uses', 'needs', 'with'})
        self.assertEqual(jobs['prepare']['needs'], 'admit')
        self.assertEqual(jobs['recheck']['needs'], ['admit', 'prepare'])
        self.assertEqual(caller['concurrency']['queue'], 'max')
        self.assertEqual(jobs['admit']['concurrency']['queue'], 'max')
        self.assertIn('rustdesk-production-v1', jobs['admit']['concurrency']['group'])
        for k in ('admit', 'recheck'):
            job = jobs[k]
            self.assertEqual(set(job['permissions'].values()), {'read'})
            self.assertEqual(job['runs-on'], 'ubuntu-22.04')
            self.assertIn('GITHUB_REF_PROTECTED', job['steps'][0]['run'])
            checkout, = (s for s in job['steps'] if s.get('uses', '').startswith('actions/checkout@'))
            self.assertIs(checkout['with']['persist-credentials'], False)
            self.assertIn('python3 -BS', job['steps'][-1]['run'])
            self.assertIn('CIF_STACK_TOKEN', job['steps'][-1]['env'])
        self.assertEqual(set(callee['jobs']), {'intel'})
        intel = callee['jobs']['intel']
        self.assertEqual(intel['runs-on'], worker.INTEL)
        for forbidden in (b'secrets', b'github.token', b'CIF_STACK_TOKEN', b'upload-artifact',
                          b'download-artifact', b'actions/cache', b'actions/checkout', b'workflow_dispatch:'):
            self.assertNotIn(forbidden, w.WORKER)
        for job in (intel, jobs['admit'], jobs['recheck']):
            for step in job['steps']:
                if 'uses' in step:
                    self.assertRegex(step['uses'], r'@[a-f0-9]{40}$')
                if 'run' in step:
                    self.assertNotIn('${{', step['run'])
                    subprocess.run(['bash', '-n'], input=step['run'], text=True, check=True)
        self.assertIn('exec python3 -B -m scripts.ci.bfp_intel_wiring preflight', intel['steps'][-1]['run'])
        self.assertIn('--component rustfmt', w.WORKER.decode())
        self.assertIn('c00d01b7c43504708c8922d643d1cbaefa62ca8876baa4d2c2cf4c3be43707a9', w.WORKER.decode())


class Preflight(unittest.TestCase):
    def setUp(self):
        source_patch = patch.object(fixtures.fixtures, 'SOURCE', w.identity.SOURCE)
        source_patch.start()
        self.addCleanup(source_patch.stop)
        q = fixtures.Controller('test_deny_wrong_ref_actor_repository_workflow_attempt_and_stale_main')
        q.setUp()
        self.q, self.cif = q, q.cif
        q.env.update(GITHUB_WORKFLOW_REF=f'{candidate.REPO}/{worker.CALLER}@{w.admission.REF}',
                     GITHUB_JOB='intel', RUNNER_OS='macOS', RUNNER_ARCH='X64', EXPECTED_RUNNER=worker.INTEL,
                     PLATFORM='macos', PLATFORM_ARCH='x86_64', VARIANT='standard',
                     BUILD_CHANNEL='ci', BUILD_CONFIGURATION='TEST ONLY', PATCHSET='v4',
                     UPSTREAM_EXPECTED_SHA=q.cif.request['source'], UPSTREAM_VERSION=w.identity.VERSION,
                     ARTIFACT_IDENTITY=w.identity.VERSION, FORMAL_VALIDATION='true',
                     GITHUB_REPOSITORY_OWNER_ID=w.identity.OWNER_ID)
        del q.env['CIF_STACK_TOKEN']
        q.event['inputs']['profile'] = 'off'
        self.lock = dict(tree_sha256='7'*64, executor_sha=WORKER_PIN, source=q.cif.request['source'],
                         recipe_digest=q.cif.recipe, bridge_manifest_sha256='5'*64,
                         scope=worker.PREFLIGHT_SCOPE)
        q.run.update(path=worker.CALLER, referenced_workflows=[
            dict(path=f'{candidate.REPO}/{worker.EXECUTOR}@{WORKER_PIN}', sha=WORKER_PIN)])
        self.ticket = None
        self.env = q.env
        with self.fixture():
            self.ticket = self.control('admit')
        self.env['BFP_TICKET'] = w.canonical(self.ticket)

    def get(self, path):
        if path == '/actions/workflows/bfp-intel-controller.yml':
            return dict(id=fixtures.WID, state='active', path=worker.CALLER)
        return self.q.get(path)

    @contextmanager
    def fixture(self):
        cif = self.cif
        def read(commit, path):
            if path == worker.LOCK:
                return w.canonical(self.lock).encode()
            if path == worker.CALLER:
                return w._static(WORKER_PIN)
            return cif.file(commit, path)
        resolve = candidate.resolve
        with patch.object(candidate, 'git', return_value=fixtures.MAIN.encode()), \
                patch.object(candidate, 'git_file', side_effect=read), \
                patch.object(w.admission, 'fetch_candidate'), \
                patch.object(worker, 'reviewed_tree', return_value='7'*64), \
                patch.object(candidate, 'related', side_effect=cif.ancestor), \
                patch.object(candidate, 'parents', side_effect=cif.parents), \
                patch.object(candidate, 'resolve', side_effect=lambda req, get, inventory, download:
                    resolve(req, get, inventory, download, ancestor=cif.ancestor, read_parents=cif.parents,
                            read_file=cif.file, clock=lambda: fixtures.fixtures.NOW)):
            yield

    def control(self, mode, **kwargs):
        env = dict(self.env, GITHUB_JOB=mode, RUNNER_OS='Linux', **kwargs)
        return w.control(mode, env, self.q.event, (self.get, lambda: self.cif.rows, self.cif.download))

    def live(self, ticket):
        return w.live(self.env, self.q.event, ticket, self.get, lambda: self.cif.rows,
                      lambda: fixtures.fixtures.NOW)

    def test_closed_grant_cannot_enable_client(self):
        with self.fixture():
            self.assertEqual(self.control('admit'), self.ticket)
            with patch.dict(self.q.event['inputs'], profile='balanced'), self.assertRaises(ValueError):
                self.control('admit')
            for name in ('scope', 'source', 'recipe_digest', 'tree_sha256', 'executor_sha'):
                with patch.dict(self.lock, {name: 'bad'}), self.assertRaises(ValueError):
                    self.control('admit')
            with patch.dict(self.lock, {}, clear=True), self.assertRaises(ValueError):
                self.control('admit')
            with patch.object(candidate, 'git_file', return_value=b'{"scope":"old","scope":"new"}'), \
                    self.assertRaisesRegex(ValueError, 'duplicate lock'):
                worker.approved_lock(fixtures.MAIN, self.cif.request)

    def test_worker_live_refresh_rejects_moved_edge_gate_and_ticket(self):
        with self.fixture():
            self.assertEqual(worker.source_identity(self.live(self.ticket), 'standard'), self.ticket)
            for k in ('executor_sha', 'tree', 'head', 'controller_sha', 'base', 'custom_sha'):
                with self.assertRaises(ValueError):
                    self.live(dict(self.ticket, **{k:'9'*40}))
            with patch.dict(self.cif.rows[-1], draft=False), self.assertRaises(ValueError):
                self.live(self.ticket)
            with patch.dict(self.cif.run, conclusion='failure'), self.assertRaises(ValueError):
                self.live(self.ticket)
            with patch.dict(self.q.run, referenced_workflows=[]), self.assertRaises(ValueError):
                self.live(self.ticket)

    def test_recheck_fresh_proof_no_added_metadata(self):
        actual = w.receipt(self.ticket, '6'*64)
        with self.fixture():
            self.assertEqual(self.control('recheck', BFP_RECEIPT=w.canonical(actual)), actual)
            for mutation in ({'benchmark':True}, {'release_eligible':True}, {'cleaned':1},
                             {'ticket_sha256':'7'*64}, {'bridge_proof_sha256':'8'*64},
                             {'source_manifest_sha256':'not-a-digest'}, {'extra':'raw output'}):
                with self.assertRaises(ValueError):
                    self.control('recheck', BFP_RECEIPT=w.canonical(dict(actual, **mutation)))
            with patch.dict(self.cif.jobs['jobs'][0], conclusion='failure'), self.assertRaises(ValueError):
                self.control('recheck', BFP_RECEIPT=w.canonical(actual))

    def test_no_reader_or_noncanonical_transfer(self):
        for val in ('{}\n', '{"x":1,"x":1}', '[]', 'a'*4096):
            with self.assertRaises(ValueError):
                w.decode(val)
        for key in ('GH_TOKEN', 'CIF_STACK_TOKEN', 'GITHUB_TOKEN'):
            with self.assertRaisesRegex(ValueError, 'reader credentials'):
                w.prepare(dict(self.env, **{key:'fixture'}), self.q.event)
        with patch.dict(os.environ, GH_TOKEN='private', CIF_STACK_TOKEN='private'), \
             patch.object(w.subprocess, 'check_output', return_value=b'{}') as run:
            self.assertEqual(w.public_get('/branches/main'), {})
            self.assertNotIn('private', str(run.call_args))

    def test_source_only_owned_cleanup_before_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with self.fixture():
                trial = self.live(self.ticket)
            clean = worker.host(self.env, trial)
            clean[w.identity.ENV] = w.canonical(self.ticket)
            self.assertEqual(w.identity.from_env(clean), self.ticket)
            record = w.receipt(self.ticket, '6'*64)
            with patch.object(w.subprocess, 'run'), patch.object(worker, 'prepare_source') as stage, \
                 patch.object(worker, 'fresh', return_value=(None, '6'*64)), \
                 patch.object(w.bridge, 'verify', return_value=record['bridge_proof_sha256']) as verify:
                self.assertEqual(w.source(root, clean, trial, self.ticket, lambda: trial), record)
                stage.assert_called_once_with(root, clean, timeout=2400)
                self.assertFalse((root/'.work').exists())
                verify.return_value = '0'*64
                with self.assertRaisesRegex(ValueError, 'bridge proof'):
                    w.source(root, clean, trial, self.ticket, lambda: trial)
                self.assertFalse((root/'.work').exists())


    def test_missing_lock_fails_before_candidate_fetch(self):
        with patch.object(candidate, 'git', return_value=fixtures.MAIN.encode()), \
                patch.object(candidate, 'git_file', side_effect=ValueError('no lock')), \
                patch.object(w.admission, 'fetch_candidate') as fetch:
            with self.assertRaisesRegex(ValueError, 'no lock'):
                self.control('admit')
            fetch.assert_not_called()

    def test_registered_controller_entry_only_writes_bound_ticket_then_rechecks(self):
        with TemporaryDirectory() as temp:
            path = Path(temp).resolve()
            event_path, output_path = path/'event.json', path/'output'
            event_path.write_text(json.dumps(self.q.event))
            env = dict(self.env, GITHUB_EVENT_PATH=str(event_path), GITHUB_OUTPUT=str(output_path),
                       GITHUB_JOB='admit', RUNNER_OS='Linux')
            api = (self.get, lambda: self.cif.rows, self.cif.download)
            with patch.dict(os.environ, env, clear=True), self.fixture(), \
                    patch.object(w.admission, 'scoped_api', return_value=api):
                w.main(['admit'])
                self.assertEqual(output_path.read_text(), 'ticket='+w.canonical(self.ticket)+'\n')
                os.environ.update(GITHUB_JOB='recheck', BFP_RECEIPT=w.canonical(w.receipt(self.ticket, '6'*64)))
                with patch('sys.stdout', new_callable=StringIO) as out:
                    w.main(['recheck'])
                self.assertIn('Intel source preflight only:', out.getvalue())
                self.assertIn('"benchmark":false', out.getvalue())
                self.assertEqual(output_path.read_text(), 'ticket='+w.canonical(self.ticket)+'\n')

    def test_no_client_build_api_or_dispatch_from_source_stage(self):
        self.assertFalse(hasattr(worker, 'execute'))
        self.assertFalse(hasattr(worker, 'BUILD'))
        for command in ('run_platform.py', 'native_completion', 'gh workflow', 'cargo build'):
            self.assertNotIn(command, worker.PREPARE)


if __name__ == '__main__':
    unittest.main()
