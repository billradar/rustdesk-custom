import unittest
import yaml

from scripts.ci import release_priority as priority
from scripts.ci.planner import ROOT


def jobs(file):
    return yaml.safe_load((ROOT / '.github/workflows' / (file + '.yml')).read_text())['jobs']


class Priority(unittest.TestCase):
    def test_native_queue(self):
        priority.verify(ROOT)

    def test_platform_scope(self):
        from scripts.ci.planner import plan
        from scripts.ci.workflow import canonical_matrix
        for file, platform in [('prepare_windows_x64_flutter.ps1','windows'),
                               ('prepare_windows_arm64_flutter.ps1','windows'),
                               ('android_host.sh','android'), ('macos_intel_runtime.py','macos')]:
            paths = ['scripts/build/' + file]
            def scope(force):
                return plan(canonical_matrix(), paths, event='pull_request', custom_sha='a'*40, force=force)
            self.assertEqual({t['platform'] for t in scope(False)['targets']}, {platform})
            self.assertEqual(len(scope(True)['targets']), 15)

    def test_worker_parity(self):
        stable, nightly = jobs('tag'), jobs('nightly')
        for key in ('windows-build', 'platforms-build', 'android-build', 'prepare', 'release-execution'):
            self.assertEqual(stable[key]['uses'], nightly[key]['uses'])
        def local(steps):
            return [s['uses'].split('/')[-1] for s in steps if s.get('uses', '').startswith('./.github/actions/')]
        wrapper = yaml.safe_load((ROOT / '.github/actions/cd-dependencies/action.yml').read_text())
        shared = local(wrapper['runs']['steps'])
        self.assertEqual(shared, ['worker-sdk', 'worker-pool'])
        for file, key in [('dry-run', 'package'), ('dry-run', 'windows-arm64-fixture'),
                          ('build-stable-windows', 'build'), ('build-stable-windows', 'build-arm64')]:
            chain = local(jobs(file)[key]['steps'])
            self.assertEqual(chain, ['install-llvm'] + (shared if file == 'dry-run' else ['cd-dependencies'])
                             + ['worker-pool-save'])
        for file, expected in [('build-platform', ['cd-dependencies', 'worker-pool-save']),
                               ('build-wayland-target', ['cd-dependencies', 'worker-pool-save']),
                               ('build-validation-linux', ['worker-pool', 'worker-pool-save'])]:
            self.assertEqual(local([s for v in jobs(file).values() for s in v.get('steps', [])]), expected)

    def test_bridge_cache(self):
        keys = set()
        for file, key in [('dry-run', 'macos-arm64-bridge'), ('build-stable-platforms', 'macos-arm64-bridge'),
                          ('build-stable-windows', 'arm64-bridge')]:
            step, = [s for s in jobs(file)[key]['steps'] if s.get('name') == 'Reuse bridge Cargo downloads']
            self.assertEqual(step['with']['path'], '~/.cargo/registry/cache')
            self.assertIn('env.BUILD_CHANNEL', step['with']['key'])
            self.assertTrue(step['continue-on-error'])
            keys.add(step['with']['key'])
        self.assertEqual(len(keys), 1)

    def test_paired_cache_is_manual_and_local(self):
        steps = jobs('dry-run')['package']['steps']
        start = next(s for s in steps if s.get('id') == 'paired-cache')
        for guard in ("github.event_name == 'workflow_dispatch'", "vars.CIF_PAIRED_SCCACHE == 'on'",
                      'matrix.paired', "matrix.platform == 'macos'"):
            self.assertIn(guard, start['if'])
        self.assertEqual(sum('export RUSTC_WRAPPER=' in s.get('run', '') for s in steps), 2)
        for file in ('tag', 'nightly', 'build-platform', 'build-stable-windows'):
            self.assertNotIn('PAIRED_WRAPPER', str(jobs(file)))
        import subprocess
        trial = ROOT / 'scripts/ci/paired_cache.sh'
        self.assertNotEqual(subprocess.run(['bash', str(trial), 'setup'], env={'BUILD_CHANNEL':'stable'}).returncode, 0)
