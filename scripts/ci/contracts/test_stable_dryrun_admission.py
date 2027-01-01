"""Request-boundary contracts only; no native or production authorization."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.build import stable_dryrun_admission as admission


class StableDryRunAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=admission.REPO,
                        GITHUB_REF_PROTECTED='true',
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
        unprotected = self.env.copy()
        del unprotected['GITHUB_REF_PROTECTED']
        with self.assertRaises(ValueError):
            self.verify(env=unprotected)
        for key, value in [('GITHUB_ACTIONS','false'), ('GITHUB_REPOSITORY','fork/repo'),
                           ('GITHUB_REF_PROTECTED','false'),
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


class CheckoutBoundaryTests(unittest.TestCase):
    def test_live_patchset_cannot_borrow_stable_approval(self):
        from scripts.upstream.patchset_version import current
        meta = current('v4')
        review = admission.review
        if meta['revision'] == 2:
            self.assertEqual(meta['hashes'], review.PATCH_HASHES)
            self.assertEqual(review.source(review.SOURCE), review.SOURCE)
        else:
            with self.assertRaisesRegex(ValueError, 'patch content drift'):
                review.source(review.SOURCE)


class StableDryRunIntegrationTests(unittest.TestCase):
    """Real repository metadata, no GitHub API, package builds or credentials."""
    def setUp(self):
        from scripts.build import stable_recipe_review as review
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        from scripts.ci.contracts.stable_fixture import use_stable_snapshot
        use_stable_snapshot(self, self.root)
        self.event={'inputs': {'upstream_ref':'1.5.5','release_mode':'dry-run',
                              'formal_source_sha':'','force_retry':'false'}}
        event_path=self.root/'event.json'
        event_path.write_text(json.dumps(self.event))
        self.env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=admission.REPO,
                      GITHUB_REF_PROTECTED='true',
                      GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='workflow_dispatch',
                      GITHUB_WORKFLOW_REF=admission.REPO+'/.github/workflows/tag.yml@refs/heads/main',
                      GITHUB_SHA='a'*40,GITHUB_RUN_ID='42',GITHUB_RUN_ATTEMPT='1',
                      GITHUB_EVENT_PATH=str(event_path),INCLUDE_WAYLAND='false',
                      ANDROID_PRODUCTION_SIGNING_ENABLED='false',
                      DRF_EXPECTED_UPSTREAM_SHA=admission.SOURCE,DRF_EXPECTED_VERSION='1.5.5',
                      DRF_EXPECTED_PATCHSET='v4')
        ctx=patch.dict(os.environ,self.env,clear=True)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.review=review

    def test_changed_snapshot_rejected_before_admission(self):
        path = next((self.root / 'patchsets/v4/common').glob('*.patch'))
        path.write_bytes(path.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'Patchset integrity mismatch'):
            self.discovery()

    def discovery(self):
        return dict(channel='stable',upstream_sha=admission.SOURCE,version='1.5.5',
                    upstream_tag='1.5.5',upstream_ref='1.5.5',
                    dry_run_admission=admission.lock_marker())

    def test_profile_is_dispatch_bound_not_maintained(self):
        from scripts.upstream import patchsets
        def select():
            return patchsets.require_selection('1.5.5','v4',channel='stable',
                                               source_sha=admission.SOURCE)
        self.assertFalse(select()['stable_allowed'])
        self.assertTrue(select()['compatibility_test_only'])
        for env in ({'GITHUB_REF_PROTECTED':'false'}, {'GITHUB_REF':'refs/heads/development'}, {'GITHUB_EVENT_NAME':'push'},
                    {'GITHUB_WORKFLOW_REF':'untrusted'}, {'RELEASE_MODE':'draft'}):
            with self.subTest(env=env),patch.dict(os.environ,env),self.assertRaises(ValueError):
                select()

    def test_exact_lock_plan_execution_and_retry(self):
        from scripts.release import stable_lock, channel
        from scripts.ci import release_dryrun as plan, release_execution as execution
        data=self.discovery()
        lock=stable_lock.plan(data,'v4')
        lock_path=self.root/'lock.json'
        raw=json.dumps(lock,sort_keys=True).encode()
        lock_path.write_bytes(raw)
        os.environ.update(STABLE_LOCK_SHA256=hashlib.sha256(raw).hexdigest(),
                          EXPECTED_BUILD_IDENTITY=lock['build_identity'])
        self.assertEqual(stable_lock.read(lock_path,os.environ['STABLE_LOCK_SHA256'],
                                        lock['build_identity']),lock)
        self.assertFalse(channel.release_preflight(dict(lock),dry_run=True)['draft_needed'])
        with self.assertRaises(ValueError):
            channel.release_preflight(dict(lock),dry_run=False)
        p=plan.make_plan('stable',lock_path,self.event)
        self.assertEqual(len(p['targets']),15)
        self.assertEqual(p['source']['dry_run_admission'],lock['dry_run_admission'])
        self.assertFalse(p['release_eligible'])
        receipt=self.root/'plan.json'
        receipt.write_text(json.dumps(p))
        names=plan.artifact_names('stable',42,1)
        os.environ.update(DRF_PLAN_ARTIFACT=names[0],DRF_RESOLVED_ARTIFACT=names[1],
                          DRF_PLAN_DIGEST=p['plan_digest'],GITHUB_RUN_ATTEMPT='2')
        self.assertEqual(execution.verify('stable','dry-run',self.event,receipt,lock_path),
                         'SAME_RUN_PLAN_VERIFIED_NO_BUILD_AUTHORITY')
        with self.assertRaises(ValueError):
            execution.request('stable','draft',{'inputs':dict(self.event['inputs'],release_mode='draft')})
        with patch.dict(os.environ,GITHUB_SHA='b'*40),self.assertRaises(ValueError):
            stable_lock.read(lock_path,os.environ['STABLE_LOCK_SHA256'],lock['build_identity'])
        data.pop('dry_run_admission')
        with self.assertRaises(ValueError):
            stable_lock.plan(data,'v4')

    def test_adapter_and_drm_boundaries(self):
        from scripts.platform import unified_drm
        profile=dict(upstream_version='1.5.5',signature=self.review.COMMON,
                     candidate_source_sha=admission.SOURCE)
        candidate=dict(source_sha=admission.SOURCE,signature=self.review.COMMON)
        self.assertFalse(admission.common(candidate,profile)['stable_allowed'])
        with self.assertRaises(ValueError):
            admission.common(candidate,dict(profile,signature='d'*64))
        for name,arches in self.review.RUNNERS.items():
            for arch,runner in arches.items():
                p=dict(candidate_source_sha=admission.SOURCE,platform=name,architecture=arch,
                       signature=self.review.PLATFORMS[name],runner=runner,official_disabled=False)
                self.assertTrue(admission.platform(p,name,arch)['stable_dry_run_admitted'])
                with self.assertRaises(ValueError):
                    admission.platform(dict(p,runner='other'),name,arch)
        self.assertTrue(unified_drm.enabled(admission.SOURCE))
        self.assertEqual(unified_drm.recipe_signature(admission.SOURCE),self.review.PLATFORMS['linux'])
        with patch.dict(os.environ,RELEASE_MODE='draft'):
            self.assertFalse(unified_drm.enabled(admission.SOURCE))
            with self.assertRaises(ValueError):
                admission.common(candidate,profile)


if __name__ == '__main__':
    unittest.main()
