"""Offline ACF safety contracts; mock all GitHub reads and deletes."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import yaml

from scripts.ci import artifact_cleanup as acf


class Fixture:
    def __init__(self):
        repo = dict(full_name=acf.REPO, id=acf.REPO_ID)
        self.run = dict(id=42, name='Stable 1.5.5 / draft / android-signing=true',
                        workflow_id=372148585,
                        path='.github/workflows/tag.yml', event='workflow_dispatch',
                        status='completed', conclusion='success', run_attempt=1,
                        head_branch='main', head_sha='a'*40,
                        updated_at='2026-12-13T12:00:00Z',
                        display_title='Stable 1.5.5 / dry-run / android-signing=false',
                        repository=repo, head_repository=repo)
        self.event = copy.deepcopy(self.run)
        self.jobs = [dict(id=10, run_id=42, status='completed')]
        self.rows = []
        self.removed = []
        self.add('rustdesk-stable-1.5.5-'+'b'*40+'-standard-windows-x86_64')
        self.add('prepared-sos-'+'b'*40+'-'+'c'*64)
        self.add('stable-build-lock-42-1')
        self.add('drf-release-completion-42-attempt-1')
        self.add('release-attestation-nightly-42-attempt-1')
        self.add('platform-aggregate-report-42-attempt-1')
        self.add('platform-aggregate-42-attempt-1')
        self.add('unknown-future-artifact')

    def add(self, name):
        self.rows.append(dict(id=len(self.rows)+100, name=name, size_in_bytes=100,
                              expired=False, digest='sha256:'+'d'*64,
                              workflow_run=dict(id=42, head_sha='a'*40, head_branch='main',
                                                repository_id=acf.REPO_ID,
                                                head_repository_id=acf.REPO_ID)))

    def get(self, path):
        if path == '/actions/runs/42':
            return copy.deepcopy(self.run)
        if path.startswith('/actions/runs/42/jobs?'):
            return dict(total_count=len(self.jobs), jobs=copy.deepcopy(self.jobs))
        if path.startswith('/actions/runs/42/artifacts?'):
            return dict(total_count=len(self.rows), artifacts=copy.deepcopy(self.rows))
        if path.startswith('/actions/artifacts/'):
            return copy.deepcopy(next(a for a in self.rows if a['id'] == int(path.split('/')[-1])))
        raise AssertionError(path)

    def delete(self, aid):
        self.removed.append(aid)
        self.rows = [a for a in self.rows if a['id'] != aid]

    def run_cleanup(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'receipt.json'
            options = dict(delete=True, get=self.get, remove=self.delete)
            options.update(kwargs)
            try:
                return acf.clean(42, self.event, out, **options)
            finally:
                assert out.exists()


class CleanupTests(unittest.TestCase):
    def test_preview_and_delete_preserve_all_proof_metadata(self):
        f = Fixture()
        preview = f.run_cleanup(delete=False)
        self.assertEqual(preview['result'], 'PREVIEW')
        self.assertEqual(preview['candidate_bytes'], 300)
        self.assertEqual(f.removed, [])
        report = f.run_cleanup()
        self.assertEqual(report['result'], 'COMPLETE_WITH_HOLDS')
        self.assertEqual(report['deleted_bytes'], 300)
        self.assertEqual(f.removed, [100, 101, 106])
        self.assertEqual(len(f.rows), 5)
        f.run_cleanup()
        self.assertEqual(f.removed, [100, 101, 106])

    def test_dynamic_run_name_and_verified_workflow_id(self):
        f = Fixture()
        f.run['display_title'] = f.event['display_title'] = f.run['name']
        self.assertEqual(f.run_cleanup(delete=False)['result'], 'PREVIEW')
        for path, workflow_id, title in (
            ('.github/workflows/tag.yml', 372148585,
             'Stable 1.5.5 / draft / android-signing=true'),
            ('.github/workflows/nightly.yml', 372148583,
             'Nightly latest / dry-run / android-signing=false'),
            ('.github/workflows/dry-run-manual.yml', 450766350,
             'DRF native validation'),
        ):
            run = dict(f.run, path=path, workflow_id=workflow_id,
                       name=title, display_title=title)
            acf.run_identity(run, 42, acf.policy())
            for bad in (None, True, str(workflow_id), 1):
                with self.assertRaisesRegex(ValueError, 'UNTRUSTED_OR_ACTIVE_RUN'):
                    acf.run_identity(dict(run, workflow_id=bad), 42, acf.policy())
        f = Fixture()
        f.event['workflow_id'] = 372148583
        with self.assertRaises(ValueError):
            f.run_cleanup()
        self.assertEqual(f.removed, [])

    def test_failure_and_cancelled_are_terminal(self):
        for conclusion in ('failure', 'cancelled', 'timed_out'):
            f = Fixture()
            f.run['conclusion'] = f.event['conclusion'] = conclusion
            f.run_cleanup()
            self.assertEqual(f.removed, [100, 101])

    def test_foreign_active_stale_or_wrong_workflow_never_deletes(self):
        for case in ('repo', 'job', 'attempt', 'path', 'release', 'origin', 'duplicate'):
            with self.subTest(case=case):
                f = Fixture()
                if case == 'repo':
                    f.run['repository']['id'] = 3
                elif case == 'job':
                    f.jobs[0]['status'] = 'in_progress'
                elif case == 'attempt':
                    f.run['run_attempt'] = 2
                elif case == 'path':
                    f.run['path'] = '.github/workflows/ci.yml'
                elif case == 'release':
                    f.run['display_title'] = 'Stable 1.5.5 / release / android-signing=true'
                elif case == 'origin':
                    f.rows[-1]['workflow_run']['id'] = 999
                else:
                    f.rows[-1]['name'] = f.rows[0]['name']
                with self.assertRaises(ValueError):
                    f.run_cleanup()
                self.assertEqual(f.removed, [])

    def test_rechecks_before_each_delete(self):
        f = Fixture()
        def changed(aid):
            f.delete(aid)
            f.run['run_attempt'] = 2
            f.run['status'] = 'in_progress'
        with self.assertRaises(ValueError):
            f.run_cleanup(remove=changed)
        self.assertEqual(f.removed, [100])

    def test_exact_classification_not_broad_prefix(self):
        cfg = acf.policy()
        sha = 'a'*40
        for name in ('windows-helper-42-'+sha, 'macos-arm64-formal-bridge-42',
                     'test-bridge-42-'+sha,
                     'android-build-input-nightly-1.5.5-'+sha+'-standard-android-armv7',
                     'rustdesk-wayland-1.5.5-'+sha+'-sos-aarch64'):
            self.assertEqual(acf.classify(name, 42, cfg), 'DELETE_TRANSIENT')
        for name in ('windows-helper-43', 'rustdesk-proof-'+sha, 'rustdesk-stable-1.5.5-'+sha+'-notes'):
            self.assertEqual(acf.classify(name, 42, cfg), 'HOLD_UNKNOWN')
        self.assertEqual(acf.classify('nightly-qualification-42-attempt-1',42,cfg),'HOLD_UNKNOWN')
        self.assertEqual(acf.classify('nightly-qualification-report-42-attempt-1',42,cfg),'KEEP_METADATA')

    def test_brf_reports_are_explicitly_retained(self):
        cfg=acf.policy()
        for name in ('build-reliability-42-1-77','brf-cif-recovery-42-attempt-1-77',
                     'brf-drf-recovery-42-attempt-1-77','drf-historical-observation-42-1-77',
                     'ci-dashboard-42-1-77','acf-history-plan-77-attempt-1'):
            self.assertEqual(acf.classify(name,42,cfg),'KEEP_METADATA')

    def test_workflow_is_privileged_only_for_cleanup_and_checks_out_trusted_code(self):
        w = yaml.safe_load((acf.ROOT/'.github/workflows/artifact-cleanup.yml').read_text())
        self.assertEqual(w['on']['workflow_run']['types'], ['completed'])
        self.assertEqual(set(w['on']['workflow_run']['workflows']), set(acf.policy()['workflows'].values()))
        self.assertFalse(w['on']['workflow_dispatch']['inputs']['delete']['default'])
        self.assertFalse(w['concurrency']['cancel-in-progress'])
        self.assertEqual(w['permissions'], {'contents':'read','actions':'read'})
        j = w['jobs']['cleanup']
        self.assertEqual(j['permissions'], {'contents':'read','actions':'write'})
        self.assertIn("github.ref == 'refs/heads/main'", j['if'])
        self.assertEqual(j['steps'][0]['with']['ref'], '\x24{{ github.sha }}')
        self.assertFalse(j['steps'][0]['with']['persist-credentials'])
        self.assertNotIn('secrets.', json.dumps(w))


if __name__ == '__main__':
    unittest.main()
