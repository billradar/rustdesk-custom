"""Both channels must actually invoke the reviewed shared execution paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts.build import worker, worker_dependencies
from scripts.ci.release_dryrun import planned_targets, RECIPE_FILES
from scripts.ci.planner import ROOT


class Workers(unittest.TestCase):
    @patch.object(worker, 'windows_bash', return_value='C:/Program Files/Git/bin/bash.exe')
    def test_all_release_targets_match_fixture_compilers(self, shell):
        rows = planned_targets('stable', False)
        self.assertEqual(len(rows), 15)
        for row in rows:
            platform, arch, variant = row['platform'], row['arch'], row['variant']
            env = dict(PLATFORM=platform, PLATFORM_ARCH=arch, VARIANT=variant,
                       WINDOWS_ARCH=arch, UPSTREAM_EXPECTED_SHA='b'*40)
            ci = worker.commands(dict(env, BUILD_CHANNEL='ci', FORMAL_VALIDATION='true',
                                 BUILD_CONFIGURATION='CI_PACKAGE_TEST' if platform=='linux' else 'TEST ONLY'))
            for channel in ('stable','nightly'):
                release = worker.commands(dict(env, BUILD_CHANNEL=channel,BUILD_CONFIGURATION='PRODUCTION'))
                self.assertEqual(release, ci[:1])
            self.assertEqual(len(ci), 2 if platform=='windows' else 1)
            if platform=='windows':
                self.assertEqual(ci[0],[shell.return_value,f'scripts/build/{variant}.sh','b'*40])
                self.assertIn('scripts.build.',ci[1][2])

    def test_git_bash_with_wsl_first_and_nonstandard_git_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            wsl = root/'System32/bash.exe'
            wsl.parent.mkdir()
            wsl.touch()
            git = root/'Program Files/Git'
            for filename in ('cmd/git.exe','bin/bash.exe','usr/bin/cygpath.exe','clangarm64/bin/git.exe'):
                path = git/filename
                path.parent.mkdir(parents=True,exist_ok=True)
                path.touch()
            for directory in ('cmd','clangarm64/bin'):
                with patch.object(worker.shutil, 'which', return_value=str(git/directory/'git.exe')) as which:
                    self.assertEqual(worker.windows_bash({}),str(git/'bin/bash.exe'))
                    which.assert_called_once_with('git.exe')
            with patch.object(worker.shutil, 'which', return_value=None):
                self.assertEqual(worker.windows_bash({'ProgramFiles':str(git.parent)}),str(git/'bin/bash.exe'))
                (git/'usr/bin/cygpath.exe').unlink()
                with self.assertRaisesRegex(RuntimeError,'refusing WSL'):
                    worker.windows_bash({'ProgramFiles':str(git.parent)})

    def test_reject_mixed_authority(self):
        env = dict(PLATFORM='macos', PLATFORM_ARCH='x86_64', VARIANT='sos', BUILD_CHANNEL='ci',
                   BUILD_CONFIGURATION='TEST ONLY',FORMAL_VALIDATION='true')
        for change in (dict(GH_TOKEN='test'),dict(BUILD_CONFIGURATION='PRODUCTION'),
                       dict(BUILD_CHANNEL='nightly'),dict(PLATFORM='android'),
                       dict(PLATFORM='other'),dict(FORMAL_VALIDATION='false')):
            with self.assertRaises(ValueError):
                worker.commands(dict(env, **change))

    def test_cache_entry_does_not_cross_channels(self):
        with (patch.dict(os.environ, BUILD_CHANNEL='ci'),
              patch.object(worker_dependencies.bfp_pool,'ci_pool') as ci,
              patch.object(worker_dependencies.cd_dependencies,'main') as cd):
            worker_dependencies.run('pool')
            ci.assert_called_once()
            cd.assert_not_called()
            for channel in ('stable','nightly'):
                os.environ['BUILD_CHANNEL']=channel
                worker_dependencies.run('pool')
            self.assertEqual(cd.call_count,2)
            with self.assertRaises(ValueError):
                worker_dependencies.run('reset')

    def test_common_driver_and_dependency_actions(self):
        for file, count in [('dry-run',4),('build-validation-linux',1),('build-stable-windows',4),
                            ('build-platform',2),('build-wayland-target',1)]:
            text = (ROOT/'.github/workflows'/(file+'.yml')).read_text()
            self.assertEqual(text.count('python3 scripts/platform/run_platform.py'),count)
        for name in ('worker-sdk','worker-pool'):
            path = '.github/actions/'+name+'/action.yml'
            self.assertIn(path, RECIPE_FILES)
            action=yaml.safe_load((ROOT/path).read_text())
            self.assertNotIn('secrets.',str(action))
            for step in action['runs']['steps']:
                if 'run' in step:
                    self.assertIn('scripts.build.worker_dependencies',step['run'])
                else:
                    self.assertRegex(step['uses'], r'^actions/cache(?:/restore|/save)?@[a-f0-9]{40}$')

    def test_diagnostics_preserve_exit_status_and_redact(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'scripts/build').mkdir(parents=True)
            (root/'scripts/build/macos.sh').write_text('echo "√ 构建 TOOLCHAIN: $RUSTDESK_PASSWORD"\nexit 17\n',encoding="utf-8")
            env=dict(PYTHONPATH=str(ROOT), PATH=os.environ['PATH'], PLATFORM='macos', PLATFORM_ARCH='x86_64',
                     VARIANT='standard', BUILD_CHANNEL='stable', BUILD_CONFIGURATION='PRODUCTION',
                     GITHUB_JOB='fixture', GITHUB_RUN_ID='1', PATCHSET='v4', UPSTREAM_EXPECTED_SHA='b'*40,
                     PYTHONIOENCODING='cp1252', RUSTDESK_PASSWORD='fixture-redaction-marker')
            result=subprocess.run([sys.executable,str(ROOT/'scripts/platform/run_platform.py')],
                                  cwd=root,env=env,capture_output=True,encoding='utf-8')
            self.assertEqual(result.returncode,17,result.stderr)
            self.assertIn('√ 构建 TOOLCHAIN: [REDACTED]',result.stdout)
            report=(root/'.work/target-diagnostic/diagnostic.json').read_text()
            self.assertNotIn(env['RUSTDESK_PASSWORD'],report+result.stdout+result.stderr)
            self.assertEqual(json.loads(report)['failure_category'],'TOOLCHAIN')
