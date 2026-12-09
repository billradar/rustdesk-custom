"""Test the diagnostic receipt without network calls or release credentials."""
import unittest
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
