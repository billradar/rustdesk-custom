"""Read-only BRF diagnosis, worker labels and bounded dependency fetch contracts."""
from pathlib import Path
import tempfile
import unittest
import yaml
from scripts.ci.brf_reason import reason
from scripts.ci.worker_labels import CI, worker_names
from scripts.ci.planner import ROOT, enabled_targets
from scripts.ci.workflow import canonical_matrix

class ReadOnlyObserver(unittest.TestCase):
    def test_retired_modules_and_no_actions_mutation(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/build-reliability.yml').read_text())
        self.assertEqual(workflow['permissions'], {'contents': 'read', 'actions': 'read'})
        self.assertEqual(set(workflow['jobs']), {'observe', 'ci-dashboard', 'drf-observe'})
        for job in workflow['jobs'].values():
            self.assertEqual(job['permissions']['actions'], 'read')
            self.assertFalse(job['steps'][0]['with']['persist-credentials'])
        for name in ('scripts/ci/brf_recovery.py','scripts/ci/cd_recovery.py',
                     'scripts/validation/retry_outcomes.py'):
            self.assertFalse((ROOT / name).exists())

class DagLabels(unittest.TestCase):
    def test_worker_labels_match_observer(self):
        def jobs(file):
            return yaml.safe_load((ROOT / '.github/workflows' / file).read_text())['jobs']

        native = jobs('dry-run.yml')
        linux = jobs('build-validation-linux.yml')
        ci = jobs('ci.yml')
        self.assertEqual(ci['cif-required-gate']['name'], 'CIF Required Gate')
        targets = list(enabled_targets(canonical_matrix()))
        entries, pairs = worker_names(CI, targets)
        prefix = ci['native'].get('name', 'native') + ' / '
        for target in targets:
            platform, arch = target['platform'], target['arch']
            if platform == 'linux':
                label = native['linux']['name'] + ' / ' + linux['native']['name']
            elif platform == 'windows' and arch == 'aarch64':
                label = native['windows-arm64-fixture']['name']
            else:
                label = native['package']['name']
            for key in ('platform', 'arch', 'variant'):
                label = label.replace('${{ matrix.' + key + ' }}', target[key])
            variant = "${{ matrix.paired && 'Standard + SOS' || matrix.variant }}"
            single = prefix + label.replace(variant, target['variant'])
            self.assertEqual(entries[single][0], target['id'])
            if platform in ('windows', 'macos'):
                self.assertIn(target['id'], pairs[prefix + label.replace(variant, 'Standard + SOS')])


class NetworkDiagnosisTests(unittest.TestCase):
    def test_dependency_reasons(self):
        apt = 'Android official host dependencies'
        rust = 'Run dtolnay/rust-toolchain@abc'
        feed = 'Err:1 https://packages.microsoft.com/ubuntu/24.04/prod noble InRelease\n  403 Forbidden'
        dns = "error: could not download file from 'https://static.rust-lang.org/dist/channel-rust-1.81.toml.sha256' to '/tmp/x': dns error: failed to lookup address information"
        for step, log, expected in [
                (apt, feed + '\nE: repository no longer signed', 'APT_REPOSITORY_FAILURE'),
                (apt, 'E: Failed to fetch https://archive.ubuntu.com/x 503 Service Unavailable', 'APT_REPOSITORY_FAILURE'),
                (rust, dns, 'RUST_TOOLCHAIN_DNS'),
                (apt, feed + '\nNO_PUBKEY', 'BUILD_OR_UNKNOWN'),
                (apt, feed + '\nErr:2 https://example.org/x', 'BUILD_OR_UNKNOWN'),
                (apt, feed.replace('noble', 'jammy'), 'BUILD_OR_UNKNOWN'),
                (apt, 'exit code 100', 'BUILD_OR_UNKNOWN'),
                (rust, dns + '\nchecksum mismatch', 'BUILD_OR_UNKNOWN'),
                ('Build', dns, 'BUILD_OR_UNKNOWN')]:
            job = dict(name='native / android', conclusion='failure',
                       steps=[dict(name=step, conclusion='failure')])
            self.assertEqual(reason(job, [], log), expected)

    def test_runner_and_sdk_evidence(self):
        job = dict(name='native / android', conclusion='failure', steps=[])
        self.assertEqual(reason(job,[dict(annotation_level='failure',message='Due to capacity constraints')],''),'RUNNER_CAPACITY')
        self.assertEqual(reason(job,[dict(annotation_level='failure',message='The hosted runner lost communication with the server')],''),'RUNNER_COMMUNICATION_LOSS')
        self.assertEqual(reason(job,[dict(annotation_level='warning',message='Due to capacity constraints')],''),'BUILD_OR_UNKNOWN')
        self.assertEqual(reason(job,[],'The runner has received a shutdown signal.'),'RUNNER_SHUTDOWN')
        job['steps'] = [dict(name='Android official host dependencies',conclusion='failure')]
        self.assertEqual(reason(job,[],'INFRASTRUCTURE: SDK_INSTALL_RETRY_EXHAUSTED'),'SDK_DOWNLOAD')


    def test_lost_runner_retains_only_explicit_unfinished_step(self):
        from scripts.validation.build_reliability import classify, report_job
        from scripts.validation.summary import insights, recovery_card

        sdk = dict(number=14, name='Run ./.github/actions/worker-sdk',
                   status='in_progress', started_at='2026-12-15T01:42:42Z')
        pending = dict(number=33, name='Compile fixture', status='pending')
        job = dict(id=234, name='native / macos · x86_64 · sos', conclusion='failure',
                   steps=[dict(number=13, name='Platform preflight', status='completed',
                               conclusion='success'), sdk, pending])
        annotations = [dict(annotation_level='failure',
                            message='The hosted runner lost communication with the server')]
        result = classify(job, annotations, '')  # Individual job log may be unavailable.
        record = report_job(job, result)
        self.assertEqual(record['reason'], 'RUNNER_COMMUNICATION_LOSS')
        self.assertIsNone(record['failed_step'])
        self.assertEqual(record['unfinished_step'], sdk['name'])
        self.assertEqual(record['unfinished_step_number'], 14)
        report = dict(jobs=[record], observation_only=True, recovery='MANUAL_REVIEW')
        for rendered in (recovery_card(report, 0), insights(dict(id=123), [job], report, [], 'local/test'),
                         insights(dict(id=123), [job], None, [], 'local/test')):
            self.assertIn('In progress at last update', rendered)
            self.assertIn('worker&#45;sdk', rendered)
            self.assertNotIn('Compile fixture', rendered)

    def test_unfinished_step_requires_unique_started_unconcluded_step(self):
        from scripts.validation.build_reliability import report_job
        step = dict(number=1, name='SDK', status='in_progress', started_at='2026-12-15T01:42:42Z')
        failed = dict(number=3, name='Compile', status='completed', conclusion='failure')
        for steps in ([], [dict(step, status='pending')], [dict(step, started_at=None)],
                      [dict(step, completed_at='2026-12-15T01:43:00Z')],
                      [dict(step, conclusion='failure')], [step, dict(step, number=2)]):
            job = dict(id=1, name='native', conclusion='failure', steps=[*steps, failed])
            result = report_job(job, 'BUILD_OR_UNKNOWN')
            self.assertIsNone(result['unfinished_step'])
            self.assertEqual(result['failed_step'], 'SDK' if steps and steps[0].get('conclusion') == 'failure' else 'Compile')
        for conclusion in ('success', None):
            result = report_job(dict(id=1, name='native', conclusion=conclusion, steps=[step]), 'PASS')
            self.assertIsNone(result['unfinished_step'])

    def test_fetch_budget(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        with patch.object(brf_fetch.time, 'sleep') as sleep:
            cmd = [sys.executable, '-c', 'import sys; print("Could not resolve host: github.com"); sys.exit(128)']
            self.assertEqual(brf_fetch.run(cmd, 'git', 60), 128)
            self.assertEqual(sleep.call_count, 2)
            cmd[-1] = 'import sys; print("checksum mismatch; connection reset"); sys.exit(1)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 1)
            self.assertEqual(sleep.call_count, 2)
            cmd[-1] = 'import time; time.sleep(10)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 0.1), 124)

    def test_transient_then_success(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td, patch.object(brf_fetch.time, 'sleep') as sleep:
            cmd = [sys.executable, '-c',
                   'import pathlib,sys; f=pathlib.Path(sys.argv[1]); old=f.exists(); f.touch(); print("connection reset"); sys.exit(0 if old else 1)',
                   str(Path(td)/'marker')]
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 0)
            sleep.assert_called_once_with(10)


if __name__=='__main__':unittest.main()
