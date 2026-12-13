"""Regression: retired historical Nightly profiles must not start new builds."""
import base64
import unittest
from unittest.mock import patch

from scripts.release import nightly


class RetiredNightlyProfileTest(unittest.TestCase):
    def setUp(self):
        self.sha = 'a' * 40
        self.run = {
            'status': 'completed', 'conclusion': 'success',
            'head_branch': 'master', 'event': 'schedule',
            'path': '.github/workflows/flutter-nightly.yml',
            'head_repository': {'full_name': 'rustdesk/rustdesk'},
            'head_sha': self.sha, 'id': 123,
            'html_url': 'https://github.com/rustdesk/rustdesk/actions/runs/123',
        }

    def api(self, path):
        if path == 'repos/rustdesk/rustdesk':
            return {'default_branch': 'master'}
        if path.endswith('/commits/master'):
            return {'sha':self.sha}
        if '/contents/Cargo.toml?' in path:
            cargo = '[package]\nname = "rustdesk"\nversion = "1.5.1"\n'
            return {'content': base64.b64encode(cargo.encode()).decode()}
        raise AssertionError(path)

    @patch.object(nightly, 'api')
    def test_head_tries_active_family_without_reviving_archive(self, mock_api):
        mock_api.side_effect = self.api
        for router in (True,False):
            data=nightly.discover(allow_retired_skip=router)
            self.assertEqual(data['upstream_sha'], self.sha)
            self.assertEqual(data['patchset'],'v4')
            self.assertTrue(data['fallback'])
            self.assertFalse(data['stable_allowed'])

    def test_future_head_versions(self):
        for version in ('1.5.6','1.6.0-beta.1','2.0.0-rc.1+build.4'):
            profile=nightly.profile_for_version(version,'nightly',source_sha=self.sha)
            self.assertEqual(profile['selected'],'v4')
            self.assertTrue(profile['fallback'])
            with self.assertRaises(ValueError):
                nightly.profile_for_version(version,'stable',source_sha=self.sha)
