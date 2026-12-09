"""Test the diagnostic receipt without network calls or release credentials."""
import unittest
from scripts.release import nightly, qualification
from unittest.mock import patch

from scripts.upstream import main_route_receipt as route


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_REPOSITORY='billradar/rustdesk-custom',
                        GITHUB_REF='refs/heads/main',
                        GITHUB_WORKFLOW_REF='billradar/rustdesk-custom/.github/workflows/upstream-main-compatibility.yml@refs/heads/main',
                        GITHUB_EVENT_NAME='schedule', COMPATIBILITY_RESULT='success',
                        UPSTREAM_SHA='a'*40, GITHUB_SHA='b'*40, UPSTREAM_BRANCH='master',
                        GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2', BUILD_SIGNATURE='c'*64,
                        UPSTREAM_VERSION='1.5.4', SELECTED_PATCHSET='v4')

    @patch.object(route.patchsets, 'verify', return_value={'revision': 2, 'hashes': {'common': 'd'*64, 'sos': 'e'*64}})
    @patch.object(route.patchsets, 'require_selection', return_value={'selected': 'v4', 'compatibility_test_only': True})
    def test_valid_receipt_is_diagnostic_only(self, select, verify):
        result = route.receipt(self.env)
        select.assert_called_once_with('1.5.4', 'v4', channel='ci', source_sha='a'*40)
        verify.assert_called_once_with('v4')
        self.assertEqual(result['upstream_sha'], 'a'*40)
        self.assertEqual(result['workflow_run_attempt'], '2')
        self.assertEqual(result['compatibility_result'], 'PASS')
        self.assertFalse(result['nightly_build_admitted'])
        self.assertFalse(result['release_eligible'])

    def plan_env(self, **changes):
        return dict(self.env, INTERFACE_REVIEW_RESULT='success',
                    REVIEW_NEEDED='false', **changes)

    def test_failed_compatibility_never_produces_a_plan(self):
        env = self.plan_env()
        env['COMPATIBILITY_RESULT'] = 'failure'
        with patch.object(route.patchsets, 'require_selection') as select:
            result = route.build_plan(env)
        select.assert_not_called()
        self.assertEqual(result['decision'], 'BLOCKED')
        self.assertEqual(result['reason'], 'COMPATIBILITY_NOT_PASSED')
        self.assertNotIn('build_plan', result)

    @patch.object(route.patchsets, 'verify', return_value={'revision': 2, 'hashes': {'common': 'd'*64, 'sos': 'e'*64}})
    @patch.object(route.patchsets, 'require_selection', return_value={'selected': 'v4', 'compatibility_test_only': True})
    def test_unknown_or_failed_interface_never_produces_a_plan(self, select, verify):
        for key, value in [('INTERFACE_REVIEW_RESULT', 'failure'),
                           ('REVIEW_NEEDED', 'true'), ('REVIEW_NEEDED', '')]:
            env = self.plan_env()
            env[key] = value
            with self.subTest(key=key, value=value):
                result = route.build_plan(env)
                self.assertEqual(result['decision'], 'BLOCKED')
                self.assertNotIn('build_plan', result)

    @patch.object(route.patchsets, 'verify', return_value={'revision': 2, 'hashes': {'common': 'd'*64, 'sos': 'e'*64}})
    @patch.object(route.patchsets, 'require_selection', return_value={'selected': 'v4', 'compatibility_test_only': True})
    def test_plan_id_is_deterministic_and_binds_build_inputs(self, select, verify):
        targets = {'selected': [{'id': 'linux-aarch64-standard', 'runner': 'ubuntu-22.04-arm', 'required': True}]}
        with patch.object(nightly, 'require_reviewed_wayland_generation', return_value='UNIFIED'), \\
                patch.object(nightly, 'wayland_policy_hash', return_value=''), \\
                patch.object(qualification, 'plan', return_value=targets):
            original = route.build_plan(self.plan_env())
            repeated = route.build_plan(self.plan_env(GITHUB_RUN_ID='456', GITHUB_RUN_ATTEMPT='3'))
            changed = route.build_plan(self.plan_env(UPSTREAM_SHA='f'*40))
        self.assertEqual(original['decision'], 'DRY_RUN_PLAN_READY')
        self.assertEqual(original['plan_id'], repeated['plan_id'])
        self.assertNotEqual(original['plan_id'], changed['plan_id'])
        self.assertEqual(original['build_plan']['release_mode'], 'dry-run')
        self.assertFalse(original['dispatch_enabled'])
        self.assertFalse(original['nightly_build_admitted'])
        self.assertFalse(original['release_eligible'])

    @patch.object(route.patchsets, 'verify', return_value={'revision': 2, 'hashes': {'common': 'd'*64, 'sos': 'e'*64}})
    @patch.object(route.patchsets, 'require_selection', return_value={'selected': 'v4'})
    def test_build_policy_and_non_main_fail_closed(self, select, verify):
        with patch.object(nightly, 'require_reviewed_wayland_generation', side_effect=ValueError('DRM review required')):
            self.assertEqual(route.build_plan(self.plan_env())['reason'], 'BUILD_POLICY_REVIEW_REQUIRED')
        ref = 'refs/heads/development'
        result = route.build_plan(self.plan_env(GITHUB_REF=ref, GITHUB_WORKFLOW_REF=
            'billradar/rustdesk-custom/.github/workflows/upstream-main-compatibility.yml@' + ref))
        self.assertEqual(result['reason'], 'NON_MAIN_DIAGNOSTIC_ONLY')
        self.assertNotIn('build_plan', result)

    def test_invalid_context(self):
        for key, value in [('GITHUB_REPOSITORY', 'fork/repo'),
                           ('GITHUB_WORKFLOW_REF', 'untrusted'),
                           ('GITHUB_EVENT_NAME', 'pull_request'),
                           ('COMPATIBILITY_RESULT', 'failure'),
                           ('UPSTREAM_SHA', 'master'),
                           ('GITHUB_SHA', 'main'),
                           ('UPSTREAM_BRANCH', ''),
                           ('GITHUB_RUN_ID', '0'),
                           ('GITHUB_RUN_ATTEMPT', ''),
                           ('BUILD_SIGNATURE', 'unknown')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                route.receipt(dict(self.env, **{key: value}))

    @patch.object(route.patchsets, 'require_selection', side_effect=ValueError('retired patchset'))
    def test_patch_profile_error_propagates(self, select):
        with self.assertRaisesRegex(ValueError, 'retired patchset'):
            route.receipt(self.env)


if __name__ == '__main__':
    unittest.main()
