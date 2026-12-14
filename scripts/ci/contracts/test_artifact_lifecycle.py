"""ACF cross-domain acceptance: mocked APIs, real proof and retry gates."""
from datetime import datetime, timedelta, timezone
import json
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml

from scripts.ci import artifact_cleanup as acf, artifact_history as history, artifact_batch as batch
from scripts.ci.contracts.test_artifact_cleanup import Fixture
from scripts.ci.contracts.test_artifact_history import bundle
from scripts.ci.contracts import test_stable_dryrun_proof as fixtures

BASE, SHA = fixtures.BASE, fixtures.SHA
from scripts.release import stable_dryrun_proof as proof, compat_proof, stable_router, router_retry_policy


class Acceptance(unittest.TestCase):
    def test_historical_proof_still_verifies_after_binary_cleanup(self):
        # Use the actual old multi-attempt receipt and validation fixture.
        fixture = fixtures.StableProof()
        fixture.setUp()
        fixture.check()
        f = Fixture()
        f.rows = []
        now = datetime.now(timezone.utc)
        stamp = lambda t: t.isoformat()
        f.run.update(fixture.run_data, id=123, run_attempt=2,
                     created_at=stamp(now-timedelta(hours=3)),
                     updated_at=stamp(now-timedelta(hours=1)))
        f.event = dict(f.run)
        f.jobs = [dict(id=10,run_id=123,status='completed')]
        archives = {}

        def add(name, filename, raw):
            aid = len(f.rows)+100
            blob = bundle({filename:raw})
            archives[aid] = blob
            f.rows.append(dict(id=aid,name=name,size_in_bytes=len(blob),expired=False,
                digest='sha256:'+hashlib.sha256(blob).hexdigest(),created_at=stamp(now-timedelta(hours=2)),
                expires_at=stamp(now+timedelta(days=10)),
                workflow_run=dict(id=123,head_sha=BASE,head_branch='main',
                    repository_id=acf.REPO_ID,head_repository_id=acf.REPO_ID)))
            return aid

        add('stable-build-lock-123-1','stable-lock.json',fixture.raw)
        add('drf-release-plan-123-attempt-1','drf-release-plan.json',json.dumps(fixture.plan).encode())
        add('drf-release-completion-123-attempt-2','drf-release-completion.json',
            json.dumps(fixture.receipt).encode())
        binary = add('rustdesk-stable-1.5.5-'+SHA+'-standard-windows-x86_64',
                     'packages/example.exe',b'MZ')
        mixed = add('platform-aggregate-123-attempt-2','assets/example.exe',b'MZ')

        def get(path):
            if path=='/actions/runs/123': return f.run
            if path.startswith('/actions/runs/123/jobs?'):
                return dict(total_count=1,jobs=f.jobs)
            if path.startswith('/actions/runs/123/artifacts?'):
                return dict(total_count=len(f.rows),artifacts=list(f.rows))
            if path.startswith('/actions/artifacts/'):
                return next(a for a in f.rows if a['id']==int(path.split('/')[-1]))
            raise AssertionError(path)

        def proof_api(path):
            if '/artifacts?' in path:
                name=path.split('name=',1)[1].split('&',1)[0]
                return dict(artifacts=[a for a in f.rows if a['name']==name])
            if path.endswith('/actions/runs/123'):
                return f.run
            raise AssertionError(path)

        def proof_download(path):
            aid=int(path.split('/')[-2])
            self.assertNotIn(aid,(binary,mixed),'proof must not download client binaries')
            return archives[aid]

        with tempfile.TemporaryDirectory() as tmp, patch.object(proof,'api',side_effect=proof_api), \
                patch.object(proof.evidence,'gh',side_effect=proof_download), \
                patch.object(compat_proof,'api',side_effect=proof_api):
            token='123:2:'+SHA
            compat_proof.verify_record(token,SHA,'1.5.5','d'*40)
            report=acf.clean(123,None,Path(tmp)/'receipt.json',delete=True,
                             get=get,remove=f.delete)
            self.assertEqual(report['result'],'COMPLETE')
            self.assertEqual(f.removed,[binary,mixed])
            self.assertEqual(len(f.rows),3)
            compat_proof.verify_record(token,SHA,'1.5.5','e'*40)

    def test_three_source_evidence_names_are_retained(self):
        cfg=acf.policy()
        for name in ('stable-build-lock-42-1','nightly-discovery-42-attempt-1',
                     'drf-release-plan-42-attempt-1','drf-release-completion-42-attempt-1',
                     'drf-ci-evidence-42-attempt-1','release-attestation-nightly-42-attempt-1',
                     'release-attestation-stable-42-attempt-1'):
            self.assertEqual(acf.classify(name,42,cfg),'KEEP_METADATA')
        self.assertTrue(proof.is_eligible(dict(path=proof.PATH,
            display_title='Stable 1.5.5 / dry-run / android-signing=false')))
        self.assertTrue(proof.is_eligible(dict(path=proof.NIGHTLY,
            display_title='Nightly latest / dry-run / android-signing=false')))
        self.assertTrue(proof.is_eligible(dict(path=proof.NIGHTLY,
            display_title='Nightly latest / draft / android-signing=true')))

    def test_history_cleanup_does_not_download_original_archives(self):
        root = acf.ROOT
        for name in ('artifact_history.py', 'artifact_batch.py'):
            source = (root/'scripts/ci'/name).read_text()
            self.assertNotIn('download_archive', source)
            self.assertNotIn('zipfile', source)
            self.assertNotIn('HOLD_LEGACY_MIXED', source)
        workflow = yaml.safe_load((root/'.github/workflows/artifact-history.yml').read_text())
        self.assertNotIn('migrate', workflow['on']['workflow_dispatch']['inputs'])
        self.assertEqual(workflow['jobs']['prepare']['outputs']['plan_sha256'],
                         '${{ steps.plan.outputs.plan_sha256 }}')

    def test_new_run_router_and_no_job_replay(self):
        now=datetime.now(timezone.utc)
        row=dict(status='completed',conclusion='failure',
                 created_at=(now-timedelta(hours=7)).isoformat())
        self.assertEqual(router_retry_policy.decide([row],now),'RETRY')
        self.assertEqual(router_retry_policy.decide([row]*3,now),'REVIEW')
        self.assertEqual(router_retry_policy.decide([dict(row,status='in_progress')],now),'ACTIVE')
        with patch.object(stable_router.subprocess,'run') as call:
            stable_router.dispatch('1.5.5',proof='123:2:'+SHA)
            args=call.call_args.args[0]
            self.assertEqual(args[:3],['gh','workflow','run'])
            self.assertIn('proof=123:2:'+SHA,args)
        root=acf.ROOT
        for path in ('scripts/ci/brf_recovery.py','scripts/ci/cd_recovery.py',
                     'scripts/validation/retry_outcomes.py'):
            self.assertFalse((root/path).exists())
        source=(root/'scripts/validation/build_reliability.py').read_text()
        self.assertNotIn('/actions/artifacts/',source)
        self.assertNotRegex(source,r'/actions/jobs/[^ \n]+/rerun')
        w=yaml.safe_load((root/'.github/workflows/build-reliability.yml').read_text())
        for job in w['jobs'].values():
            self.assertEqual(job['permissions']['actions'],'read')
        self.assertNotIn('drf-target-recovery',w['jobs'])
        self.assertNotIn('cif-recovery-advice',w['jobs'])

    def test_cleanup_does_not_change_publication_or_signing_authority(self):
        root=acf.ROOT/'.github/workflows'
        for name in ('artifact-cleanup.yml','artifact-history.yml'):
            workflow=yaml.safe_load((root/name).read_text())
            self.assertNotIn('secrets.',json.dumps(workflow))
            for job in workflow['jobs'].values():
                self.assertNotIn('environment',job)
                self.assertNotEqual(job.get('permissions',{}).get('contents'),'write')
        # Publisher does not obtain client bytes from Actions artifacts.
        source=(acf.ROOT/'scripts/release/publish_stable.py').read_text()
        self.assertIn('attestation.read_release',source)
        self.assertNotIn('/actions/artifacts/',source)
        self.assertIn('verify_record(token',source)

    def test_fresh_attempt_guard_and_metadata_only_aggregates(self):
        root=acf.ROOT/'.github/workflows'
        for name in ('tag.yml','nightly.yml','dry-run-manual.yml','build-platform.yml'):
            w=yaml.safe_load((root/name).read_text())
            for job in w['jobs'].values():
                if 'steps' not in job:
                    continue
                steps=job['steps']
                guard=next(i for i,s in enumerate(steps)
                           if s.get('name')=='Require fresh release or DRF run')
                for i,s in enumerate(steps):
                    if 'download-artifact@' in s.get('uses',''):
                        self.assertLess(guard,i)
        for name,prefix in (('tag.yml','platform-aggregate-report-'),
                            ('nightly.yml','nightly-qualification-report-')):
            w=yaml.safe_load((root/name).read_text())
            step=next(s for s in w['jobs']['aggregate']['steps']
                      if s.get('with',{}).get('name','').startswith(prefix))
            for path in step['with']['path'].splitlines():
                self.assertIn(Path(path).name,('aggregate.json','nightly.json','SHA256SUMS'))
