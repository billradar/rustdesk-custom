"""Fail-closed Linux CI entrypoint and shared Stable build-core contracts."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/build/linux.sh'


class LinuxCoreContracts(unittest.TestCase):
    def invoke(self, **changes):
        with tempfile.TemporaryDirectory() as td:
            # The probe is a synthetic worker, not the calling hosted job. In
            # particular, a main-push formal worker must not lend its context
            # to a test that intentionally exercises a forbidden legacy push.
            env = {key: os.environ[key] for key in
                   ('PATH', 'HOME', 'SYSTEMROOT', 'TMPDIR', 'LANG', 'LC_ALL')
                   if key in os.environ}
            env.update({
                'PYTHONPATH': str(ROOT),
                'PLATFORM_ARCH': 'x86_64',
                'VARIANT': 'standard',
                'PREPARED_SOURCE_DIR': str(Path(td) / 'source'),
                'BUILD_CONFIGURATION': 'CI_TEST',
                'BUILD_CHANNEL': 'ci',
                'PATCHSET': 'v4',
                'UPSTREAM_EXPECTED_SHA': '51f94394ce61e1f3d26229565c326b2862cbdd1f',
                'GITHUB_ACTIONS': 'true',
                'GITHUB_EVENT_NAME': 'pull_request',
                'GITHUB_RUN_ID': '123',
                'GITHUB_REPOSITORY': 'billradar/rustdesk-custom',
                'GITHUB_WORKFLOW_REF': '',
                'FORMAL_VALIDATION': 'false',
            })
            env.update(changes)
            return subprocess.run(['bash', str(SCRIPT)], cwd=ROOT, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True)

    def test_shell_syntax(self):
        subprocess.run(['bash', '-n', str(SCRIPT)], check=True)

    def test_ci_requires_candidate_event_channel_variant_and_no_wayland(self):
        invalid = (
            {'BUILD_CHANNEL': 'nightly'}, {'BUILD_CHANNEL': 'stable'},
            {'PATCHSET': 'v3'}, {'GITHUB_ACTIONS': 'false'},
            {'GITHUB_EVENT_NAME': 'push'},
            {'BUILD_FLAVOR': 'unattended-wayland'},
            {'VARIANT': 'unexpected'},
        )
        for values in invalid:
            with self.subTest(values=values):
                result = self.invoke(**values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('CI Linux probe context forbidden', result.stdout)

    def test_inherited_formal_context_does_not_authorize_legacy_push(self):
        with patch.dict(os.environ, {
            'FORMAL_VALIDATION': 'true',
            'GITHUB_REPOSITORY': 'billradar/rustdesk-custom',
            'GITHUB_WORKFLOW_REF': 'billradar/rustdesk-custom/.github/workflows/ci.yml@refs/heads/main',
            'GITHUB_EVENT_NAME': 'push',
        }):
            for mode in ('CI_TEST', 'CI_PACKAGE_TEST'):
                with self.subTest(mode=mode):
                    result = self.invoke(BUILD_CONFIGURATION=mode, GITHUB_EVENT_NAME='push')
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('CI Linux probe context forbidden', result.stdout)

    def test_formal_main_push_and_schedule_require_isolated_source(self):
        for event in ('push', 'schedule'):
            context = dict(BUILD_CONFIGURATION='CI_PACKAGE_TEST',
                           PLATFORM='linux', FORMAL_VALIDATION='true',
                           GITHUB_EVENT_NAME=event,
                           GITHUB_WORKFLOW_REF='billradar/rustdesk-custom/.github/workflows/ci.yml@refs/heads/main',
                           UPSTREAM_EXPECTED_SHA='c8fcee54fa301850cbe22190e0c2dc38ba4f67bf')
            with self.subTest(event=event):
                result = self.invoke(**context)
                self.assertNotEqual(result.returncode, 0)
                # Entry is permitted; an arbitrary source still fails closed.
                self.assertIn('CI source must be the isolated staging tree', result.stdout)
                for invalid in ({'FORMAL_VALIDATION': 'false'},
                                {'GITHUB_WORKFLOW_REF': 'billradar/rustdesk-custom/.github/workflows/ci.yml@refs/heads/development'},
                                {'GITHUB_WORKFLOW_REF': 'billradar/rustdesk-custom/.github/workflows/tag.yml@refs/heads/main'}):
                    denied = self.invoke(**dict(context, **invalid))
                    self.assertNotEqual(denied.returncode, 0)
                    self.assertIn('CI Linux probe context forbidden', denied.stdout)

    def test_unsupported_mode_rejected(self):
        result = self.invoke(BUILD_CONFIGURATION='UNREVIEWED')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('invalid Linux build configuration', result.stdout)

    def test_staging_source_must_be_local_isolated_tree(self):
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CI source must be the isolated staging tree', result.stdout)

    def test_production_denies_ci_channel(self):
        result = self.invoke(BUILD_CONFIGURATION='PRODUCTION', BUILD_CHANNEL='ci')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CI-only source cannot enter production Linux build', result.stdout)

    def test_arm_vcpkg_cmake(self):
        import json
        block = SCRIPT.read_text().split('# Limit the tool override', 1)[1].split('\n', 1)[1].split('\n)\n', 1)[0] + '\n)'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / '.work').mkdir()
            (root / 'vcpkg').write_text('#!/bin/bash\necho "$PATH"\n')
            (root / 'vcpkg').chmod(0o755)
            # Stub only pip. Check the path seen by the host install and after it.
            harness = """
set -eu
python3() {
  if [[ "$1" != -m ]]; then command python3 "$@"; return; fi
  [[ "$*" == *--require-hashes* && "$*" == *--only-binary=:all:* ]]
  mkdir -p "$tools/pkg/cmake/data/bin"
  ln -s /bin/true "$tools/pkg/cmake/data/bin/cmake"
}
"""
            for arch, version, override in [('aarch64', '', True), ('x86_64', '', False),
                                            ('aarch64', '4.3.0', False)]:
                profile = dict(vcpkg='9e593bb18ea69cc5095e012465dcd675a822ed0d', cmake=version)
                (root / '.work/platform-profile.json').write_text(json.dumps(profile))
                for variant in ('standard', 'sos'):
                    env = dict(os.environ, PLATFORM_ARCH=arch, VARIANT=variant,
                               VCPKG_ROOT=td, triplet='test', source=td)
                    out = subprocess.check_output(['bash', '-c', harness + block + '\necho "$PATH"'],
                                                  cwd=td, env=env, text=True)
                    during, after = out.splitlines()[-2:]
                    self.assertEqual('/pkg/cmake/data/bin:' in during, override)
                    self.assertEqual(after, env['PATH'])

    def test_single_shared_profile_vcpkg_and_production_package_path(self):
        code = SCRIPT.read_text()
        self.assertEqual(code.count('scripts/platform/platform_adapter.py "$source"'), 1)
        self.assertEqual(code.count('"$VCPKG_ROOT/vcpkg" install'), 1)
        self.assertIn('python3 scripts/signing/production_config.py inputs', code)
        self.assertIn('python3 scripts/platform/platform_package.py create', code)
        self.assertIn('cargo check --locked --lib --features hwcodec,flutter,unix-file-copy-paste', code)
        self.assertIn('test -s "$source/src/bridge_generated.rs"', code)
        self.assertIn('test -f "$VCPKG_ROOT/installed/$triplet/lib/libavcodec.a"', code)

    def test_ci_package_mode_retains_all_nonrelease_restrictions(self):
        result = self.invoke(BUILD_CONFIGURATION='CI_PACKAGE_TEST')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CI source must be the isolated staging tree', result.stdout)
        for invalid in (
            {'BUILD_CHANNEL': 'stable'},
            {'BUILD_CHANNEL': 'nightly'},
            {'PATCHSET': 'v3'},
            {'GITHUB_EVENT_NAME': 'push'},
            {'BUILD_FLAVOR': 'unattended-wayland'},
            {'VARIANT': 'unreviewed'},
        ):
            with self.subTest(invalid=invalid):
                outcome = self.invoke(BUILD_CONFIGURATION='CI_PACKAGE_TEST', **invalid)
                self.assertNotEqual(outcome.returncode, 0)
                self.assertIn('CI Linux probe context forbidden', outcome.stdout)

    def test_package_smoke_isolated_from_production_qualification(self):
        source = SCRIPT.read_text()
        self.assertIn('python3 -m scripts.build.linux_ci_package', source)
        self.assertIn('if [[ "$configuration" == CI_PACKAGE_TEST ]]', source)
        self.assertIn('scripts/platform/platform_package.py create', source)
        self.assertIn('FICTIONAL', (ROOT / 'scripts/build/linux_ci_package.py').read_text())


if __name__ == '__main__':
    unittest.main()
