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

    def test_fetch_budget(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        # Leave subprocess polling on real time. Count only BRF backoffs.
        with patch.object(brf_fetch, 'time', monotonic=brf_fetch.time.monotonic) as clock:
            cmd = [sys.executable, '-c', 'import sys; print("Could not resolve host: github.com"); sys.exit(128)']
            self.assertEqual(brf_fetch.run(cmd, 'git', 60), 128)
            self.assertEqual(clock.sleep.call_count, 2)
            cmd[-1] = 'import sys; print("checksum mismatch; connection reset"); sys.exit(1)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 1)
            self.assertEqual(clock.sleep.call_count, 2)
            cmd[-1] = 'import time; time.sleep(10)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 0.1), 124)

    def test_cargo_failure_category_is_a_fixed_label(self):
        from scripts.build import brf_fetch
        cases = (
            ('SSL certificate problem: self-signed certificate; connection reset', 'CERTIFICATE'),
            ('checksum mismatch; connection reset', 'DEPENDENCY_INTEGRITY'),
            ('the lock file /private/Cargo.lock needs to be updated but --locked was passed', 'LOCKFILE'),
            ('failed to parse lock file at /private/Cargo.lock', 'LOCKFILE'),
            ('HTTP/2 403', 'AUTH_OR_PERMISSION'),
            ('failed to get successful HTTP response from secret reply, got 429', 'RATE_LIMIT'),
            ('The requested URL returned error: 404', 'HTTP_NOT_FOUND'),
            ('HTTP/2 503', 'HTTP_SERVER_ERROR'),
            ('Could not resolve host: example.invalid', 'DNS'),
            ('\x1b[31mEmpty reply\x1b[0m from server', 'NETWORK_TRANSPORT'),
            ('failed to select a version for the requirement', 'DEPENDENCY_RESOLUTION'),
            ('revision bdb9aa3d not found', 'DEPENDENCY_RESOLUTION'),
            ('failed to get package from https://example.invalid/429/403', 'UNKNOWN'),
        )
        for diagnostic, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(brf_fetch.cargo_failure_category(diagnostic), expected)

    def test_cargo_terminal_log_never_includes_child_text(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        import sys
        from unittest.mock import patch
        from scripts.build import brf_fetch

        synthetic_private = (
            'https://fixture-user:fixture-token@example.invalid/resource '
            '/private/fixture-user/cache Authorization: Bearer fixture-secret'
        )
        for kind, detail, status, retries, expected in (
            ('cargo', 'Empty reply from server', 101, 0, 'NETWORK_TRANSPORT'),
            ('cargo', 'HTTP/2 429 Too Many Requests', 101, 2, 'RATE_LIMIT'),
            ('cargo', 'unrecognized failure', 101, 0, 'UNKNOWN'),
            ('cargo', 'Empty reply from server', 0, 0, None),
            ('git', 'Empty reply from server', 128, 0, None),
        ):
            with self.subTest(kind=kind, status=status, expected=expected):
                cmd = [sys.executable, '-c',
                       'import sys; print(sys.argv[1]); print(sys.argv[2], file=sys.stderr); sys.exit(int(sys.argv[3]))',
                       synthetic_private, detail, str(status)]
                stdout, stderr = StringIO(), StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr), patch.object(brf_fetch, 'time', monotonic=brf_fetch.time.monotonic) as clock:
                    self.assertEqual(brf_fetch.run(cmd, kind, 60), status)
                self.assertEqual(stdout.getvalue(), '')
                self.assertEqual(clock.sleep.call_count, retries)
                lines = stderr.getvalue().splitlines()
                self.assertEqual(len(lines), retries + 1 + bool(expected))
                for attempt, line in enumerate(lines[:retries + 1]):
                    self.assertRegex(line, rf'^BRF {kind}: status={status} retries={attempt} elapsed=\d+\.\ds$')
                if expected:
                    self.assertEqual(lines[-1], f'BRF cargo fetch diagnostic: {expected}')

    def test_transient_then_success(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td, patch.object(brf_fetch, 'time', monotonic=brf_fetch.time.monotonic) as clock:
            cmd = [sys.executable, '-c',
                   'import pathlib,sys; f=pathlib.Path(sys.argv[1]); old=f.exists(); f.touch(); print("connection reset"); sys.exit(0 if old else 1)',
                   str(Path(td)/'marker')]
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 0)
            clock.sleep.assert_called_once_with(10)


if __name__=='__main__':unittest.main()
