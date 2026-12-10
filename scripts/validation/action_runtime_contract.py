"""Check vendored LLVM provenance and exercise its Node.js 24 entry point."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / '.github/actions/install-llvm'


class RuntimeContract(unittest.TestCase):
    def test_vendor_integrity_and_runtime_only_change(self):
        record = json.loads((ACTION / 'upstream.json').read_text())
        for name, digest in record['files_sha256'].items():
            data = (ACTION / name).read_bytes()
            if name == 'action.yml':
                self.assertEqual(yaml.safe_load(data)['runs']['using'], 'node24')
                data = data.replace(b'using: "node24"', b'using: "node20"')
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)

    def test_workflows_use_migrated_actions(self):
        for path in (ROOT / '.github/workflows').glob('*.yml'):
            text = path.read_text()
            self.assertNotIn('setup-msbuild@6fb022', text, path)
            self.assertNotIn('flutter-action@2783a3f', text, path)
            self.assertNotIn('KyleMayes/install-llvm-action@', text, path)

    def test_windows_flutter_requires_zip_preflight(self):
        workflows = ROOT / '.github/workflows'
        cases = (
            ('build-validation.yml', 'package', "matrix.platform == 'windows'"),
            ('build-validation.yml', 'windows-arm64-fixture', None),
            ('build-stable-windows.yml', 'build', None),
            ('build-stable-windows.yml', 'build-arm64', None),
            ('build.yml', 'build', None),
            ('action-runtime.yml', 'windows-arm64-flutter', None),
            ('action-runtime.yml', 'windows-tools', None),
        )
        for filename, job, condition in cases:
            with self.subTest(workflow=filename, job=job):
                steps = yaml.safe_load((workflows / filename).read_text())['jobs'][job]['steps']
                probes = [i for i, step in enumerate(steps)
                          if step.get('run') == 'bash scripts/build/ensure_windows_unzip.sh']
                self.assertEqual(len(probes), 1)
                self.assertEqual(steps[probes[0]].get('if'), condition)
                if job != 'windows-tools':
                    installs = [i for i, step in enumerate(steps)
                                if step.get('uses', '').startswith('subosito/flutter-action@')]
                    self.assertEqual(len(installs), 1)
                    self.assertLess(probes[0], installs[0])

    def test_arm64_sdk_setup_uses_real_root_and_shared_smoke_recipe(self):
        workflow=yaml.safe_load((ROOT/'.github/workflows/build-stable-windows.yml').read_text())
        setup=next(s for s in workflow['jobs']['build-arm64']['steps']
                   if s.get('name')=='Install and verify native ARM64 Dart and engine')
        self.assertIn('prepare_windows_arm64_flutter.ps1',setup['run'])
        self.assertIn('$env:FLUTTER_ROOT',setup['run'])
        self.assertNotIn('CACHE-PATH',setup['run'])
        smoke=yaml.safe_load((ROOT/'.github/workflows/action-runtime.yml').read_text())
        job=smoke['jobs']['windows-arm64-flutter']
        self.assertEqual(job['runs-on'],'windows-11-arm')
        self.assertTrue(any('prepare_windows_arm64_flutter.ps1' in s.get('run','') for s in job['steps']))
        script=(ROOT/'scripts/build/prepare_windows_arm64_flutter.ps1').read_text()
        self.assertLess(script.index('Test-Path'),script.index('Remove-Item'))
        self.assertIn("'windows_arm64'",script)
        self.assertIn('ENGINE_LIBRARY_SHA256',script)

    def test_node24_cached_entrypoint_and_required_input(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node.js not available')
        version = subprocess.check_output([node, '--version'], text=True)
        if int(version.lstrip('v').split('.')[0]) < 24:
            self.skipTest('Node.js 24 or later required')
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            env = {key: os.environ[key] for key in ('PATH', 'SystemRoot', 'TEMP', 'TMP') if key in os.environ}
            for key in ('GITHUB_ENV', 'GITHUB_PATH', 'GITHUB_OUTPUT'):
                path = folder / key
                path.touch()
                env[key] = str(path)
            env.update({'INPUT_VERSION': '15.0.6', 'INPUT_CACHED': 'true', 'INPUT_DIRECTORY': str(folder / 'llvm')})
            result = subprocess.run([node, str(ACTION / 'dist/main.js')], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn('LLVM_PATH', Path(env['GITHUB_ENV']).read_text())
            self.assertIn('bin', Path(env['GITHUB_PATH']).read_text())
            del env['INPUT_VERSION']
            result = subprocess.run([node, str(ACTION / 'dist/main.js')], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('must be provided', result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
