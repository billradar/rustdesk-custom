"""Request-boundary contracts only; no native or production authorization."""
import copy
import unittest
from unittest.mock import patch

from scripts.build import stable_dryrun_admission as admission


class StableDryRunAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=admission.REPO,
                        GITHUB_REF='refs/heads/main', GITHUB_EVENT_NAME='workflow_dispatch',
                        GITHUB_WORKFLOW_REF=admission.REPO+'/.github/workflows/tag.yml@refs/heads/main',
                        GITHUB_SHA='a'*40, GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='1')
        self.event = {'inputs': dict(upstream_ref='1.5.5', release_mode='dry-run',
                                    formal_source_sha='', force_retry='false')}
        self.discovery = dict(channel='stable', upstream_sha=admission.SOURCE,
                              version='1.5.5', upstream_ref='1.5.5', upstream_tag='1.5.5')
        self.tag = dict(ref='refs/tags/1.5.5', object=dict(type='commit', sha=admission.SOURCE))
        self.release = dict(id=473646319, tag_name='1.5.5', draft=False, prerelease=False)
        self.record = dict(official_release=self.release.copy(), patchset='v4', patch_revision=2,
                           patch_hashes={'common':'a'*64, 'sos':'b'*64},
                           common_signature='c'*64, platform_signatures={'linux':'d'*64})
        mocked = patch.object(admission.review, 'read', return_value=self.record)
        self.review = mocked.start()
        self.addCleanup(mocked.stop)

    def verify(self, **overrides):
        args = dict(env=self.env, event=self.event, discovery=self.discovery,
                    official_tag=self.tag, official_release=self.release)
        args.update(overrides)
        return admission.verify_request(**args)

    def test_exact_request_never_authorizes_build(self):
        result = self.verify()
        self.assertEqual(result['result'], 'REQUEST_VERIFIED_NO_BUILD_AUTHORITY')
        self.assertEqual(result['upstream_sha'], admission.SOURCE)
        self.assertEqual((result['custom_sha'], result['run_id'], result['run_attempt']), ('a'*40, 42, 1))
        for key in ('stable_allowed', 'release_eligible', 'production_signing', 'cross_run_reusable'):
            self.assertIs(result[key], False)

    def test_reject_dispatch_drift(self):
        for key, value in [('upstream_ref',''), ('upstream_ref','v1.5.5'),
                           ('release_mode','draft'), ('formal_source_sha',admission.SOURCE),
                           ('force_retry','true'), ('force_retry',0), ('router','auto')]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.verify(event={'inputs': dict(self.event['inputs'], **{key:value})})
        self.review.assert_not_called()

    def test_reject_context_drift(self):
        for key, value in [('GITHUB_ACTIONS','false'), ('GITHUB_REPOSITORY','fork/repo'),
                           ('GITHUB_REF','refs/heads/development'), ('GITHUB_EVENT_NAME','push'),
                           ('GITHUB_WORKFLOW_REF','other'), ('GITHUB_SHA','0'*40),
                           ('GITHUB_RUN_ID','0'), ('GITHUB_RUN_ATTEMPT','0'),
                           ('RELEASE_MODE','draft'), ('BUILD_CHANNEL','nightly'),
                           ('FORMAL_VALIDATION','true'), ('INCLUDE_WAYLAND','true')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(env=dict(self.env, **{key:value}))
        self.review.assert_not_called()

    def test_reject_resolver_or_official_identity_drift(self):
        for key, value in [('channel','nightly'), ('upstream_sha','b'*40), ('version','1.5.4'),
                           ('upstream_ref','latest'), ('upstream_tag','v1.5.5')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(discovery=dict(self.discovery, **{key:value}))
        for key, value in [('sha','b'*40), ('type','tag')]:
            tag = copy.deepcopy(self.tag); tag['object'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(official_tag=tag)
        for key, value in [('id',1), ('tag_name','1.5.4'), ('draft',True), ('prerelease',True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(official_release=dict(self.release, **{key:value}))

    def test_review_failure_is_not_ignored(self):
        self.review.side_effect = ValueError('patch content drift')
        with self.assertRaisesRegex(ValueError, 'patch content drift'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
