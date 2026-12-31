"""Compatibility only. Never reuse a dry-run package in a production job."""
import hashlib
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.release import compat_proof, stable_router
from scripts.release import stable_dryrun_proof as proof

BASE = '8fb61b8c9ffe2754f16a4126e0b0373897c541fd'
SHA = proof.admission.SOURCE
TOKEN = '123:2:'+SHA


class StableProof(unittest.TestCase):
    def setUp(self):
        self.run_data = dict(id=123, run_attempt=2, path=proof.PATH, head_sha=BASE,
                             display_title='Stable 1.5.5 / dry-run / android-signing=true')
        # Historical receipts describe the reviewed producer, not the checkout.
        record = json.loads(proof.admission.review.RECORD.read_text(encoding='utf-8'))
        hashes = record['patch_hashes']
        marker = proof.admission.marker_fields(dict(custom_sha=BASE, run_id=123))
        identity = proof.build_identity(SHA, 'v4', hashes['common'], hashes['sos'],
                                        wayland_included=False, android_signing_enabled=True)
        lock = dict(schema=proof.SCHEMA, workflow_run='123', channel='stable', version='1.5.5',
                    upstream_tag='1.5.5', upstream_ref='1.5.5', upstream_sha=SHA, patchset='v4',
                    custom_repository_sha=BASE, common_patch_hash=hashes['common'],
                    sos_patch_hash=hashes['sos'], android_signing_enabled=True,
                    wayland_included=False, wayland_policy_sha256='', build_identity=identity,
                    dry_run_admission=marker)
        self.raw = json.dumps(lock).encode()
        shared = dict(run_id=123, custom_sha=BASE, repository=proof.REPO, channel='stable',
                      patchset='v4', patch_revision=record['patch_revision'], patch_hashes=hashes,
                      upstream_version='1.5.5', upstream_sha=SHA, recipe_digest=proof.recipe_digest(SHA),
                      production_reusable=False, cross_run_reusable=False, release_eligible=False)
        targets = proof.planned_targets('stable', False)
        self.plan = dict(shared, schema='drf-release-plan-v1', result='PLAN_READY', targets=targets,
                         purpose='ordinary-cd-dry-run-preflight', separate_wayland=False, run_attempt=1,
                         resolved_identity_sha256=hashlib.sha256(self.raw).hexdigest(),
                         source=dict(kind='stable-lock', ref='1.5.5', build_identity=identity,
                                     dry_run_admission=marker))
        self.receipt = dict(shared, schema='drf-release-completion-v1', result='PASS',
                            purpose='ordinary-cd-dry-run-completion', planning_attempt=1,
                            run_attempt=2, toolchain_attested=False, producer_attempt_verified=False,
                            qualification_digest='b'*64, qualification_checksums_sha256='c'*64,
                            dry_run_admission=marker,
                            targets=[dict(target_id=t['id'], build_info_sha256='1'*64,
                                          source_manifest_sha256='2'*64,
                                          packages=[dict(size=7, sha256='3'*64)]) for t in targets])

    def check(self):
        # Re-hash mutations to exercise semantic checks, not just digest mismatch.
        self.plan.pop('plan_digest', None)
        self.plan['plan_digest'] = self.receipt['plan_digest'] = proof.digest(self.plan)
        self.receipt.pop('completion_digest', None)
        self.receipt['completion_digest'] = proof.digest(self.receipt)
        proof.validate(self.run_data, self.receipt, self.plan, self.raw, SHA, '1.5.5')

    def test_retry_retains_earlier_plan(self):
        self.check()
        self.receipt['planning_attempt'] = 3
        with self.assertRaises(ValueError):
            self.check()

    def test_no_partial_coverage(self):
        self.receipt['targets'].pop()
        with self.assertRaises(ValueError):
            self.check()

    def test_formal_and_signing(self):
        with self.assertRaises(ValueError):
            self.run_data['display_title'] = self.run_data['display_title'].replace('true', 'false')
            self.check()
        self.run_data['display_title'] += ' / formal-v4-test-only'
        with self.assertRaises(ValueError):
            self.check()

    def test_native_routes(self):
        for path in (proof.PATH, proof.NIGHTLY, proof.MANUAL):
            run = dict(self.run_data, path=path, head_branch='development')
            identity = proof.native_identity(run, SHA, 1)
            ids = sorted(identity['targets'])
            receipt = dict(self.receipt, schema='drf-ci-evidence-v1', identity=identity,
                           identity_digest=proof.digest(identity), target_ids=ids,
                           completions={i: dict(run_attempt=2, sha256='a'*64) for i in ids})
            proof.validate_native(run, receipt, SHA, '1.5.5')
            with self.assertRaises(ValueError):
                proof.validate_native(run, receipt, '0'*40, '1.5.5')
            identity['recipe_digest'] = 'd'*64
            receipt['identity_digest'] = proof.digest(identity)
            proof.validate_native(run, receipt, SHA, '1.5.5')
            identity['recipe_digest'] = 'invalid'
            receipt['identity_digest'] = proof.digest(identity)
            with self.assertRaises(ValueError):
                proof.validate_native(run, receipt, SHA, '1.5.5')

    def test_nightly(self):
        self.run_data['path'] = proof.NIGHTLY
        self.raw = json.dumps(dict(channel='nightly', upstream_repository='rustdesk/rustdesk',
                                   upstream_sha=SHA, upstream_ref=SHA, upstream_version='1.5.5',
                                   patchset='v4')).encode()
        self.plan.update(resolved_identity_sha256=hashlib.sha256(self.raw).hexdigest(),
                         source=dict(kind='upstream-head'))
        for r in (self.plan, self.receipt):
            r['channel'] = 'nightly'
            r['recipe_digest'] = proof.recipe_digest(None)
        self.check()

    def test_rerun_race(self):
        self.check()
        run = dict(self.run_data, head_branch='main', repository=dict(full_name=proof.REPO),
                   head_repository=dict(full_name=proof.REPO), event='workflow_dispatch',
                   status='completed', conclusion='success')
        responses = [json.dumps(self.receipt), json.dumps(self.plan), self.raw]
        with patch.object(proof, 'read', side_effect=responses), patch.object(
                proof, 'api', return_value=dict(run, artifacts=[], run_attempt=3)):
            with self.assertRaisesRegex(ValueError, 'RUN_CHANGED'):
                proof.verify(run, SHA, '1.5.5', BASE)

    def test_recipe_drift_is_producer_local(self):
        self.plan['recipe_digest'] = self.receipt['recipe_digest'] = 'd'*64
        self.check()
        self.receipt['recipe_digest'] = 'e'*64
        with self.assertRaises(ValueError):
            self.check()

    def test_historical_main_ignores_custom_revision(self):
        run = dict(self.run_data, head_branch='main')
        with patch.object(proof, 'api') as api:
            proof.trusted_branch(run, 'd'*40)
            api.assert_not_called()
        with self.assertRaises(ValueError):
            proof.trusted_branch(run, 'invalid')

    def test_unmerged_branch_still_requires_trust(self):
        run = dict(self.run_data, head_branch='development')
        with patch.object(proof, 'api', side_effect=[
                dict(status='diverged'), dict(sha=BASE, tree=dict(sha='a'*40)),
                dict(sha='d'*40, tree=dict(sha='b'*40))]):
            with self.assertRaisesRegex(ValueError, 'UNTRUSTED_BRANCH_PRODUCER'):
                proof.trusted_branch(run, 'd'*40)
        with patch.object(proof, 'api', return_value=dict(status='ahead',
                merge_base_commit=dict(sha=BASE))):
            proof.trusted_branch(run, 'd'*40)

    def test_patch_drift_is_producer_local(self):
        # The historical patch need not match today's patchset. All historical
        # lock/plan/receipt fields still must agree with one another.
        hashes = dict(common='4'*64, sos='5'*64)
        lock = json.loads(self.raw)
        lock.update(common_patch_hash=hashes['common'], sos_patch_hash=hashes['sos'],
                    build_identity=proof.build_identity(SHA, 'v4', hashes['common'], hashes['sos'],
                        wayland_included=False, android_signing_enabled=True))
        marker = dict(lock['dry_run_admission'], patch_hashes=hashes, patch_revision=99)
        lock['dry_run_admission'] = marker
        self.raw = json.dumps(lock).encode()
        for r in (self.plan, self.receipt):
            r.update(patch_hashes=hashes, patch_revision=99)
        self.plan['source'].update(build_identity=lock['build_identity'], dry_run_admission=marker)
        self.plan['resolved_identity_sha256'] = hashlib.sha256(self.raw).hexdigest()
        self.receipt['dry_run_admission'] = marker
        self.check()
        self.receipt['patch_hashes'] = dict(common='6'*64, sos='5'*64)
        with self.assertRaises(ValueError):
            self.check()

    def test_dispatch_rechecks_record(self):
        draft = dict(path=proof.PATH, head_sha=BASE,
                     display_title='Stable 1.5.5 / draft / android-signing=true')
        with patch.dict(os.environ, GITHUB_WORKFLOW_REF=proof.REPO+'/'+proof.PATH+'@refs/heads/main',
                        GITHUB_RUN_ID='456'), patch.object(compat_proof, 'api', side_effect=[self.run_data, draft]), \
                patch.object(proof, 'verify') as validate:
            compat_proof.verify_record(TOKEN, SHA, '1.5.5', BASE)
            validate.assert_called_once_with(self.run_data, SHA, '1.5.5', BASE)

    def test_discovery_skips_non_dry_and_incompatible(self):
        rows = [dict(self.run_data, id=125, display_title='Stable 1.5.5 / draft / android-signing=true'),
                dict(self.run_data, id=124), self.run_data]
        with patch.dict(os.environ, GITHUB_SHA=BASE), patch.object(
                proof, 'api', return_value=dict(workflow_runs=rows)), patch.object(
                proof, 'verify', side_effect=[ValueError('wrong source'), None]) as checked:
            self.assertEqual(proof.find(dict(upstream_sha=SHA, version='1.5.5')), TOKEN)
            self.assertEqual([c.args[0]['id'] for c in checked.call_args_list], [124, 123])

    def test_synced_branch(self):
        run = dict(self.run_data, head_branch='development', head_sha='a'*40)
        with patch.object(proof, 'api', side_effect=[
                dict(status='diverged'), dict(sha='a'*40, tree=dict(sha='f'*40)),
                dict(sha='b'*40, tree=dict(sha='f'*40))]):
            proof.trusted_branch(run, 'b'*40)

    def test_router_prefers_stable_then_falls_back(self):
        data = dict(upstream_tag='1.5.5', upstream_sha=SHA, version='1.5.5',
                    patchset='v4', official_release_id=473646319)
        for result in (TOKEN, None):
            with patch.object(stable_router, 'verify_context'), patch.object(stable_router, 'discovery', return_value=data), \
                    patch.object(stable_router, 'workflow_runs', return_value=[]), patch.object(stable_router, 'decide', return_value='RETRY'), \
                    patch.object(stable_router, 'dispatch') as start, patch.object(proof, 'find', return_value=result), \
                    patch.object(compat_proof, 'find_or_probe', return_value=None) as probe:
                stable_router.route()
                self.assertEqual(start.called, bool(result))
                self.assertEqual(probe.called, not result)


    def test_pre_lock_failure_is_not_a_build(self):
        row = dict(id=123, run_attempt=1, path=proof.PATH, head_branch='main',
                   event='workflow_dispatch', status='completed', conclusion='failure',
                   head_sha=BASE, repository=dict(full_name=proof.REPO),
                   head_repository=dict(full_name=proof.REPO))
        jobs = [dict(run_id=123, run_attempt=1, head_sha=BASE, status='completed',
                     name='01 · Source', conclusion='failure', steps=[
                         dict(name='Run python3 scripts/release/channel.py resolve --channel stable',
                              number=6, conclusion='failure'),
                         dict(name='Automatically freeze Stable build identity',
                              number=9, conclusion='skipped')]),
                dict(run_id=123, run_attempt=1, head_sha=BASE, status='completed',
                     name='03 · Prepare', conclusion='skipped')]
        with patch.object(stable_router, 'api', return_value=dict(total_count=2, jobs=jobs)):
            self.assertTrue(stable_router.failed_before_lock(row))
            jobs[1]['conclusion'] = 'success'
            self.assertFalse(stable_router.failed_before_lock(row))
            jobs[1]['conclusion'] = 'skipped'
            jobs[0]['steps'][1]['conclusion'] = 'success'
            self.assertFalse(stable_router.failed_before_lock(row))


    def test_manual_draft_discovers_proof_without_user_input(self):
        data = dict(upstream_tag='1.5.5', upstream_sha=SHA, version='1.5.5',
                    official_release_id=473646319)
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / 'event.json'
            event.write_text(json.dumps(dict(inputs=dict(release_mode='draft',
                                                         upstream_ref='', proof=''))))
            env = dict(GITHUB_REPOSITORY=proof.REPO, GITHUB_SHA=BASE,
                       GITHUB_REF='refs/heads/main', GITHUB_EVENT_NAME='workflow_dispatch',
                       GITHUB_WORKFLOW_REF=proof.REPO+'/'+proof.PATH+'@refs/heads/main',
                       GITHUB_EVENT_PATH=str(event), FORCE_RETRY='false')
            with patch.dict(os.environ, env, clear=True), patch.object(
                    stable_router, 'choose_stable', return_value=data) as choose, patch.object(
                    proof, 'find', return_value=TOKEN) as find, patch.object(
                    stable_router, 'dispatch') as dispatch:
                stable_router.manual_admission()
                choose.assert_called_once_with('')
                find.assert_called_once_with(data)
                dispatch.assert_called_once_with('1.5.5', force_retry=False, proof=TOKEN)
            with patch.dict(os.environ, env, clear=True), patch.object(
                    stable_router, 'choose_stable', return_value=data), patch.object(
                    proof, 'find', return_value=None), patch.object(
                    stable_router, 'dispatch') as dispatch:
                with self.assertRaisesRegex(ValueError, 'No successful verified'):
                    stable_router.manual_admission()
                dispatch.assert_not_called()
            env['GITHUB_REF'] = 'refs/heads/development'
            with patch.dict(os.environ, env, clear=True), patch.object(
                    stable_router, 'dispatch') as dispatch:
                with self.assertRaises(ValueError):
                    stable_router.manual_admission()
                dispatch.assert_not_called()

    def test_admission_only_not_counted_as_build(self):
        row = dict(head_branch='main', event='workflow_dispatch',
                   display_title='Stable latest / draft / android-signing=true / admission-only',
                   status='completed', conclusion='success')
        with patch.object(stable_router, 'api', return_value=dict(workflow_runs=[row])), patch.object(
                stable_router, 'recorded_identity') as read:
            self.assertEqual(stable_router.workflow_runs('1.5.5', 'a'*64), [])
            read.assert_not_called()

    def test_manual_admission_workflow_is_isolated(self):
        import yaml
        workflow = yaml.safe_load((proof.ROOT / proof.PATH).read_text())
        job = workflow['jobs']['manual-admission']
        self.assertEqual(job['permissions'], dict(contents='read', actions='write'))
        self.assertIn("github.ref == 'refs/heads/main'", job['if'])
        self.assertIn("inputs.proof == ''", job['if'])
        self.assertIn("inputs.proof != ''", workflow['jobs']['resolve']['if'])
        self.assertIn(' / admission-only', workflow['run-name'])
        self.assertNotIn('secrets.', str(job))


    def test_nightly_draft_is_eligible_but_stable_draft_is_not(self):
        draft = dict(self.run_data, path=proof.NIGHTLY,
                     display_title='Nightly latest / draft / android-signing=false')
        self.assertTrue(proof.is_eligible(draft))
        self.assertFalse(proof.is_eligible(dict(draft, path=proof.PATH)))
        self.assertFalse(proof.is_eligible(dict(draft, display_title=draft['display_title']+' / admission-only')))

    def test_nightly_draft_same_source_not_same_custom_revision(self):
        from scripts.release import attestation
        run = dict(self.run_data, path=proof.NIGHTLY, head_branch='main',
                   display_title='Nightly latest / draft / android-signing=false')
        assets = [dict(os=t['platform'], arch=t['arch'], variant=t['variant'],
                       flavor='ordinary') for t in proof.planned_targets('stable', False)]
        value = dict(channel='nightly', upstream_sha=SHA, upstream_version='1.5.5',
                     build_run=str(run['id']), custom_repository_sha=BASE,
                     android_signing_enabled=False, android_production_signed=False,
                     assets=assets)
        with patch.object(attestation, 'validate', side_effect=lambda v: v):
            self.assertEqual(proof.validate_nightly_draft(run, value, SHA, '1.5.5'), value)
            with self.assertRaisesRegex(ValueError, 'SOURCE_OR_RUN_MISMATCH'):
                proof.validate_nightly_draft(run, value, '0'*40, '1.5.5')
            with self.assertRaisesRegex(ValueError, 'SOURCE_OR_RUN_MISMATCH'):
                proof.validate_nightly_draft(dict(run, head_sha='e'*40), value, SHA, '1.5.5')
            assets.pop()
            with self.assertRaisesRegex(ValueError, 'INCOMPLETE_NIGHTLY_DRAFT_MATRIX'):
                proof.validate_nightly_draft(run, value, SHA, '1.5.5')

    def test_nightly_draft_discovered_and_rechecked(self):
        run = dict(self.run_data, path=proof.NIGHTLY, head_branch='main',
                   display_title='Nightly latest / draft / android-signing=false',
                   event='workflow_dispatch', status='completed', conclusion='success',
                   repository=dict(full_name=proof.REPO), head_repository=dict(full_name=proof.REPO))
        with patch.dict(os.environ, GITHUB_SHA='d'*40), patch.object(
                proof, 'api', return_value=dict(workflow_runs=[run])), patch.object(
                proof, 'verify') as verify:
            self.assertEqual(proof.find(dict(upstream_sha=SHA, version='1.5.5')), TOKEN)
            verify.assert_called_once_with(run, SHA, '1.5.5', 'd'*40)
        with patch.object(compat_proof, 'api', return_value=run), patch.object(
                proof, 'verify') as verify:
            compat_proof.verify_record(TOKEN, SHA, '1.5.5', 'd'*40)
            verify.assert_called_once_with(run, SHA, '1.5.5', 'd'*40)

    def test_proof_legacy_field_and_conflicting_selectors(self):
        self.assertEqual(compat_proof.recorded_proof(dict(proof=TOKEN)), TOKEN)
        self.assertEqual(compat_proof.recorded_proof(dict(nightly_proof=TOKEN)), TOKEN)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            compat_proof.recorded_proof(dict(proof=TOKEN, nightly_proof='different'))
