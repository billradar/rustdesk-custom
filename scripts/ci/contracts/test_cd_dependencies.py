import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from scripts.build import cd_dependencies as cd, macos_intel_runtime as intel
from scripts.ci import bfp_pool
from scripts.validation import build_reliability as recovery


class ReleaseDependencies(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_REPOSITORY='billradar/rustdesk-custom',
                        BUILD_CHANNEL='stable', BUILD_CONFIGURATION='PRODUCTION',
                        GITHUB_REF='refs/heads/main', GITHUB_EVENT_NAME='workflow_dispatch',
                        GITHUB_WORKFLOW_REF='billradar/rustdesk-custom/.github/workflows/tag.yml@refs/heads/main',
                        GITHUB_SHA='a'*40, RUNNER_ENVIRONMENT='github-hosted',
                        RUNNER_OS='macOS', RUNNER_ARCH='X64', PLATFORM='macos',
                        PLATFORM_ARCH='x86_64', UPSTREAM_EXPECTED_SHA=intel.SOURCE,
                        BFP_VCPKG='b'*40)

    def test_release_pool_outputs(self):
        for channel, workflow in [('stable', 'tag'), ('nightly', 'nightly')]:
            with TemporaryDirectory() as d, patch.object(bfp_pool, 'ROOT', Path(d)):
                tree = Path(d)/'.work/prepared-input/source'
                tree.mkdir(parents=True)
                for name in ['Cargo.lock', 'vcpkg.json']:
                    (tree/name).touch()
                env = dict(self.env, BUILD_CHANNEL=channel, GITHUB_OUTPUT=d+'/output', GITHUB_ENV=d+'/env',
                           GITHUB_WORKFLOW_REF=self.env['GITHUB_WORKFLOW_REF'].replace('tag.yml', workflow+'.yml'))
                with patch.dict(os.environ, env, clear=True):
                    cd.main('pool')
                out = (Path(d)/'output').read_text()
                self.assertIn('vcpkg_key=bfp-cd-'+channel+'-', out)
                self.assertIn('cargo_key=bfp-cd-'+channel+'-', out)
                self.assertNotIn('bfp-ci-', out)
                self.assertTrue(intel.applies(env, 'x86_64'))
                self.assertFalse(intel.applies(env, 'aarch64'))
                self.assertFalse(intel.applies(dict(env, UPSTREAM_EXPECTED_SHA='a'*40), 'x86_64'))

    def test_worker_exclusions(self):
        for key, value in dict(GITHUB_REF='refs/heads/pr', BUILD_CHANNEL='ci', GH_TOKEN='test',
                               RUNNER_ENVIRONMENT='self-hosted', BUILD_CONFIGURATION='CI_TEST',
                               GITHUB_EVENT_NAME='pull_request').items():
            with patch.dict(os.environ, dict(self.env, **{key:value}), clear=True):
                with self.assertRaises(ValueError):
                    cd.main('pool')

    def test_worker_wiring(self):
        for name, count in [('build-platform',1), ('build-stable-windows',2), ('build-wayland-target',1),
                            ('tag',0), ('nightly',0), ('publish-stable',0)]:
            wf = yaml.safe_load((bfp_pool.ROOT/'.github/workflows'/(name+'.yml')).read_text())
            found = 0
            for job in wf['jobs'].values():
                steps = job.get('steps', [])
                ids = [s.get('id') for s in steps]
                if 'cd-deps' not in ids:
                    continue
                found += 1
                self.assertLess(ids.index('profile'), ids.index('cd-deps'))
                self.assertEqual(steps[ids.index('cd-deps')]['uses'], './.github/actions/cd-dependencies')
                for step in steps:
                    if step.get('uses','').startswith('subosito/flutter-action@'):
                        self.assertIn("steps.cd-deps.outputs.sdk != 'success'",step['if'])
            self.assertEqual(found,count)

    def test_shared_brf(self):
        job = dict(name='platforms / macos-x86_64-sos', id=1, conclusion='failure', steps=[])
        ann = dict(annotation_level='failure',message='The hosted runner lost communication with the server')
        reason = recovery.classify(job,[ann],'')
        self.assertEqual(reason,'RUNNER_COMMUNICATION_LOSS')
        self.assertTrue(recovery.report_job(job, reason)['infrastructure_failure'])
        self.assertTrue(recovery.report_job(dict(job,name='aggregate'),reason)['infrastructure_failure'])
        self.assertEqual(recovery.classify(job,[dict(ann,annotation_level='warning')],''),'BUILD_OR_UNKNOWN')
