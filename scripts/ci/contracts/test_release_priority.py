import unittest
from unittest.mock import patch
import yaml

from scripts.ci import release_priority as priority
from scripts.ci.planner import ROOT


def jobs(file):
    return yaml.safe_load((ROOT / '.github/workflows' / (file + '.yml')).read_text())['jobs']


class Priority(unittest.TestCase):
    def test_scope(self):
        repo = 'owner/repo'
        for file in ('tag', 'nightly', 'publish-stable'):
            run = dict(id=9, head_branch='main', event='workflow_dispatch', status='in_progress',
                       path=f'.github/workflows/{file}.yml', head_repository=dict(full_name=repo),
                       display_title='Stable 1.5.5 / draft / wayland=false / android-signing=true')
            self.assertTrue(priority.blocks(run, repo, 2))
            self.assertFalse(priority.blocks(run, repo, 9))
            for change in (dict(head_repository=None), dict(head_branch='test'), dict(status='completed'),
                           dict(status='pending'), dict(event='push')):
                self.assertFalse(priority.blocks(dict(run, **change), repo, 2))
            if file != 'publish-stable':
                run['display_title'] = 'Nightly / draft / dry-run / wayland=true / android-signing=false'
                self.assertFalse(priority.blocks(run, repo, 2))

    def test_wait(self):
        with patch.object(priority, 'active', side_effect=[[4], [], [9]]), patch.object(priority.time, 'sleep') as sleep:
            priority.wait('owner/repo', 3)
            sleep.assert_called_once()
            with self.assertRaises(TimeoutError):
                priority.wait('owner/repo', 3, 0)

    def test_wiring(self):
        for file, key in [('ci', 'classify'), ('dry-run', 'matrix-plan'), ('tag', 'resolve'), ('nightly', 'resolve')]:
            step = jobs(file)[key]['steps'][1]
            self.assertEqual(step['run'], 'python3 -m scripts.ci.release_priority')
            self.assertEqual("inputs.release_mode == 'dry-run'" in step['if'], key == 'resolve')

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
            self.assertEqual(chain, ['install-llvm'] + (shared if file == 'dry-run' else ['cd-dependencies']))
        for file, expected in [('build-platform', ['cd-dependencies']), ('build-wayland-target', ['cd-dependencies']),
                               ('build-validation-linux', ['worker-pool'])]:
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
