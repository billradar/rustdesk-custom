"""Exact same-run recovery, stale/superseded events and permissions boundaries."""
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
import zipfile
import yaml

from scripts.ci import brf_recovery as b, dryrun_entry, stack_ci
from scripts.ci.planner import ROOT, digest
from scripts.ci.workflow import canonical_matrix, workflow_plan, read, POLICY
from scripts.upstream.patchsets import patch_hash

SHA='a'*40
NOW=datetime(2026,12,12,tzinfo=timezone.utc)
REPO={'full_name':b.REPO}


class Fixture:
    def __init__(self,path=b.DRF,failed_target='android-aarch64-standard'):
        self.path=path;self.run=dict(id=42,run_attempt=1,run_number=12,head_sha=SHA,head_branch='main',
            path=path,event='workflow_dispatch',status='completed',conclusion='failure',repository=REPO,head_repository=REPO,
            display_title='manual native test',created_at='2026-12-11T00:00:00Z')
        if path==b.DRF:
            env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=b.REPO,GITHUB_EVENT_NAME='workflow_dispatch',
                GITHUB_REF='refs/heads/main',GITHUB_WORKFLOW_REF=f'{b.REPO}/{path}@refs/heads/main',GITHUB_SHA=SHA,
                GITHUB_RUN_ID='42',GITHUB_RUN_ATTEMPT='1')
            self.plan=dryrun_entry.make_plan(env,{'inputs':{'source_sha':read(POLICY)['native_source']['sha']}})
        else:
            self.run['event']='push';self.plan=workflow_plan(canonical_matrix(),None,event='push',custom_sha=SHA,run_id=42,attempt=1,
                branch_ci=dict(schema='cif-branch-v1',repository=b.REPO,branch='main',head_sha=SHA,inherit_full=True,pending_paths=[]))
        self.event=copy.deepcopy(self.run);self.jobs=[];self.artifacts=[];self.downloads={};self.posts=[];self.newer=False;self.stale=False
        self.job(b.PLANNER[path]);self.plan_archive()
        entries,_=b.worker_names(path,self.plan['targets'])
        self.failure_name=next(n for n,(tid,_) in entries.items() if tid==failed_target)
        for name,(tid,artifact) in entries.items():
            j=self.job(name,'failure' if name==self.failure_name else 'success')
            if name==self.failure_name:self.failure=j
            else:
                self.artifact(artifact)
                if tid.startswith('macos-aarch64-'):self.artifact(f'v4-formal-mac-arm64-{tid.rsplit("-",1)[1]}-receipt')
        for name in b.AGGREGATES:self.job(b.PREFIX[path]+name,'failure')
        if path==b.CI:self.job('CIF Required Gate','failure')
        for variant,kind in [('standard','common'),('sos','sos')]:self.artifact(f'prepared-{variant}-{self.plan["native_source"]["sha"]}-{patch_hash(kind,"v4")}')
        self.artifact('macos-arm64-formal-bridge-42')

    def job(self,name,conclusion='success',attempt=1):
        j=dict(id=max((r['id'] for r in self.jobs),default=99)+1,name=name,status='completed',conclusion=conclusion,run_id=42,run_attempt=attempt,head_sha=SHA,steps=[])
        self.jobs.append(j);return j

    def artifact(self,name,blob=b'metadata'):
        a=dict(id=max((r['id'] for r in self.artifacts),default=999)+1,name=name,expired=False,expires_at='2026-12-18T00:00:00Z',size_in_bytes=len(blob),
               digest='sha256:'+hashlib.sha256(blob).hexdigest(),workflow_run=dict(id=42,head_sha=SHA,head_branch='main'))
        self.artifacts.append(a);self.downloads[a['id']]=blob;return a

    def plan_archive(self):
        stem='drf-entry-plan' if self.path==b.DRF else 'cif-plan'
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:z.writestr(stem+'.json',json.dumps(self.plan))
        self.artifact(stem+'-42-attempt-1',buf.getvalue())

    def api(self,path):
        uri=urlsplit(path);q=parse_qs(uri.query);route=uri.path
        if route=='/actions/runs/42':return copy.deepcopy(self.run)
        if route=='/git/ref/heads/main':return dict(ref='refs/heads/main',object=dict(sha='b'*40 if self.stale else SHA))
        if route.endswith('/jobs'):return dict(total_count=len(self.jobs),jobs=copy.deepcopy(self.jobs))
        if route.endswith('/artifacts'):return dict(total_count=len(self.artifacts),artifacts=copy.deepcopy(self.artifacts))
        if route.startswith('/actions/workflows/'):
            assert q['created']==['>='+self.run['created_at']]
            rows=[copy.deepcopy(self.run)]
            if self.newer:rows.append(dict(self.run,id=43,run_number=13))
            return dict(total_count=len(rows),workflow_runs=rows)
        raise AssertionError(path)

    @staticmethod
    def transient(job):return [dict(annotation_level='failure',message='Due to capacity constraints')],''

    def execute(self,mode='auto',**kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'report.json'
            params=dict(api=self.api,download=self.downloads.__getitem__,observe=self.transient,post=self.posts.append,observer_sha=SHA,now=NOW);params.update(kwargs)
            r=b.process(self.event,mode,out,**params)
            assert json.loads(out.read_text())==r
            return r


class RecoveryTests(unittest.TestCase):
    def test_one_native_retry_only_and_no_authority(self):
        f=Fixture();r=f.execute()
        self.assertEqual(r['result'],'REQUEST_ACCEPTED');self.assertEqual(f.posts,[f.failure['id']]);self.assertEqual(len(r['successful_targets']),14)
        self.assertEqual(r['failed_targets'][0]['targets'],['android-aarch64-standard'])
        for key in ('release_eligible','build_skip_authorized','cross_run_reusable'):self.assertIs(r[key],False)

    def test_retry_budget_stale_and_duplicate(self):
        for case in ('stale','newer','attempt_changed','exhausted','cancelled','observer'):
            with self.subTest(case=case):
                f=Fixture();extra={}
                if case=='stale':f.stale=True
                if case=='newer':f.newer=True
                if case=='attempt_changed':f.run['run_attempt']=2
                if case=='exhausted':f.event['run_attempt']=f.run['run_attempt']=3
                if case=='cancelled':f.event['conclusion']=f.run['conclusion']='cancelled'
                if case=='observer':extra['observer_sha']='b'*40
                self.assertEqual(f.execute(**extra)['result'],'NOT_ADMITTED');self.assertEqual(f.posts,[])

    def test_second_attempt_preserves_plan_and_successful_targets(self):
        f=Fixture();f.run['run_attempt']=f.event['run_attempt']=2
        f.failure=f.job(f.failure_name,'failure',2)
        r=f.execute();self.assertEqual(r['result'],'REQUEST_ACCEPTED');self.assertEqual(f.posts,[f.failure['id']]);self.assertEqual(len(r['successful_targets']),14)

    def test_disabled_and_cif_advice_no_post(self):
        f=Fixture();self.assertEqual(f.execute(enabled=False)['result'],'DISABLED');self.assertEqual(f.posts,[])
        f=Fixture(b.CI);self.assertEqual(f.execute('auto')['result'],'NOT_ADMITTED')
        self.assertEqual(f.execute('advice')['result'],'ELIGIBLE_ADVICE_ONLY');self.assertEqual(f.posts,[])

    def test_build_failure_and_other_failures_block(self):
        f=Fixture();r=f.execute(observe=lambda _: ([], 'compiler failure; Maven 429; BlobNotFound'))
        self.assertEqual(r['failed_targets'][0]['reason'],'BUILD_OR_UNKNOWN');self.assertIsNone(r['candidate_job_id']);self.assertEqual(f.posts,[])
        f=Fixture();f.job('Unexpected compiler or source step','failure');r=f.execute()
        self.assertIn('NON_TARGET_FAILURE',r['blockers']);self.assertEqual(f.posts,[])
        f=Fixture();f.failure['steps']=[dict(name='Build client',conclusion='failure')]
        self.assertEqual(f.execute()['failed_targets'][0]['reason'],'BUILD_OR_UNKNOWN');self.assertEqual(f.posts,[])

    def test_recovery_requires_retained_inputs_and_no_collision(self):
        for case in ('expired','missing','wrong_origin','digest','plan','collision'):
            f=Fixture()
            if case=='expired':f.artifacts[-1]['expired']=True
            if case=='missing':f.artifacts.pop()
            if case=='wrong_origin':f.artifacts[-1]['workflow_run']['id']=43
            if case=='digest':f.artifacts[0]['digest']='sha256:'+'0'*64
            if case=='plan':f.artifacts[0]['name']='other-plan'
            if case=='collision':f.artifact('v4-fixture-android-aarch64-standard-report')
            self.assertNotEqual(f.execute()['result'],'REQUEST_ACCEPTED',case);self.assertEqual(f.posts,[])

    def test_paired_job_recovery_never_overwrites_variant(self):
        f=Fixture();entries,pairs=b.worker_names(f.path,f.plan['targets']);name,tids=next(iter(pairs.items()))
        f.jobs=[j for j in f.jobs if j['name'] not in [n for n,(t,_) in entries.items() if t in tids]]
        f.job(name,'failure');r=f.execute()
        self.assertIn('PAIRED_JOB_REVIEW',r['blockers']);self.assertEqual(f.posts,[])

    def test_recheck_and_uncertain_post(self):
        f=Fixture();calls=0
        def api(path):
            nonlocal calls
            if path=='/actions/runs/42':
                calls+=1
                if calls==2:f.newer=True
            return f.api(path)
        self.assertEqual(f.execute(api=api)['result'],'NOT_ADMITTED');self.assertEqual(f.posts,[])
        f=Fixture()
        def post(id):
            f.posts.append(id);raise subprocess.TimeoutExpired('gh',90)
        self.assertEqual(f.execute(post=post)['result'],'REQUEST_UNCONFIRMED');self.assertEqual(len(f.posts),1)

    def test_live_pr_stack_advice_and_stale_topology(self):
        f=Fixture(b.CI);parent=dict(number=1,state='open',draft=True,
            head=dict(repo=REPO,ref='feature/parent',sha='b'*40),
            base=dict(repo=REPO,ref='main',sha='c'*40))
        tip=dict(number=2,state='open',draft=True,merge_commit_sha='d'*40,
            head=dict(repo=REPO,ref='feature/tip',sha=SHA),
            base=dict(repo=REPO,ref='feature/parent',sha='b'*40))
        rows=[parent,tip];env=dict(GITHUB_EVENT_NAME='pull_request',GITHUB_REPOSITORY=b.REPO,
            GITHUB_REF='refs/pull/2/merge',GITHUB_HEAD_REF='feature/tip',GITHUB_BASE_REF='feature/parent')
        stack=stack_ci.snapshot(rows,dict(number=2,pull_request=tip),env,lambda a,b:True)
        f.run.update(event='pull_request',head_branch='feature/tip',pull_requests=[copy.deepcopy(tip)])
        f.event=copy.deepcopy(f.run);f.plan=workflow_plan(canonical_matrix(),None,event='pull_request',custom_sha='d'*40,run_id=42,attempt=1,stack=stack)
        f.artifacts.pop(0);f.plan_archive()
        for a in f.artifacts:a['workflow_run']['head_branch']='feature/tip'
        def api(path):
            route=urlsplit(path).path
            if route=='/git/ref/heads/feature/tip':return dict(ref='refs/heads/feature/tip',object=dict(sha=SHA))
            if route=='/pulls/2':return copy.deepcopy(tip)
            if route=='/pulls':return copy.deepcopy(rows)
            if route.startswith('/compare/'):return dict(status='ahead')
            return f.api(path)
        self.assertEqual(f.execute('advice',api=api)['result'],'ELIGIBLE_ADVICE_ONLY')
        child=copy.deepcopy(tip);child.update(number=3);child['head']['ref']='feature/new-tip';child['head']['sha']='e'*40
        child['base']=dict(repo=REPO,ref='feature/tip',sha=SHA);rows.append(child)
        self.assertEqual(f.execute('advice',api=api)['result'],'NOT_ADMITTED')
        rows.pop();tip['state']='closed'
        self.assertEqual(f.execute('advice',api=api)['result'],'NOT_ADMITTED');self.assertEqual(f.posts,[])

    def test_reason_narrow_infrastructure_markers(self):
        f=Fixture();j=f.failure
        self.assertEqual(b.reason(j,[dict(annotation_level='failure',message='The hosted runner lost communication with the server')],''),'RUNNER_COMMUNICATION_LOSS')
        self.assertEqual(b.reason(j,[dict(annotation_level='warning',message='Due to capacity constraints')],''),'BUILD_OR_UNKNOWN')
        j['steps']=[dict(name='Android official host dependencies',conclusion='failure')]
        self.assertEqual(b.reason(j,[],'INFRASTRUCTURE: SDK_INSTALL_RETRY_EXHAUSTED'),'SDK_DOWNLOAD')
        self.assertEqual(b.reason(j,[],'The runner has received a shutdown signal.'),'RUNNER_SHUTDOWN')

    def test_workflow_permissions_and_trusted_checkout(self):
        w=yaml.safe_load((ROOT/'.github/workflows/build-reliability.yml').read_text())
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertFalse(w['concurrency']['cancel-in-progress'])
        advice=w['jobs']['cif-recovery-advice'];auto=w['jobs']['drf-target-recovery']
        self.assertEqual(advice['permissions']['actions'],'read');self.assertEqual(auto['permissions']['actions'],'write')
        for job in (advice,auto):
            self.assertEqual(job['steps'][0]['with'],{'ref':'${{ github.sha }}','persist-credentials':False})
            self.assertIn("workflow_run.conclusion == 'failure'",job['if'])
        self.assertIn("head_branch == 'main'",auto['if']);self.assertIn("workflow_run.event == 'workflow_dispatch'",auto['if'])
        self.assertIn('CIF_BRF_DRF_AUTO_RETRY',auto['env'])





class DagLabels(unittest.TestCase):
    def test_worker_labels_match_recovery(self):
        def jobs(file):
            return yaml.safe_load((ROOT / '.github/workflows' / file).read_text())['jobs']

        native = jobs('dry-run.yml')
        linux = jobs('build-validation-linux.yml')
        ci = jobs('ci.yml')
        self.assertEqual(ci['cif-required-gate']['name'], 'CIF Required Gate')
        targets = Fixture().plan['targets']
        entries, pairs = b.worker_names(b.CI, targets)
        prefix = ci['native'].get('name', 'native') + ' / '
        for target in targets:
            platform, arch = target['platform'], target['arch']
            if platform == 'linux':
                label = native['linux']['name'] + ' / ' + linux['native']['name']
            elif platform == 'windows' and arch == 'aarch64':
                label = native['windows-arm64-fixture']['name']
            else:
                label = native['package']['name']
            for key in ('platform', 'arch', 'variant'):
                label = label.replace('${{ matrix.' + key + ' }}', target[key])
            variant = "${{ matrix.paired && 'Standard + SOS' || matrix.variant }}"
            single = prefix + label.replace(variant, target['variant'])
            self.assertEqual(entries[single][0], target['id'])
            if platform in ('windows', 'macos'):
                self.assertIn(target['id'], pairs[prefix + label.replace(variant, 'Standard + SOS')])


class NetworkRecoveryTests(unittest.TestCase):
    def test_dependency_reasons(self):
        apt = 'Android official host dependencies'
        rust = 'Run dtolnay/rust-toolchain@abc'
        feed = 'Err:1 https://packages.microsoft.com/ubuntu/24.04/prod noble InRelease\n  403 Forbidden'
        dns = "error: could not download file from 'https://static.rust-lang.org/dist/channel-rust-1.81.toml.sha256' to '/tmp/x': dns error: failed to lookup address information"
        for step, log, expected in [
                (apt, feed + '\nE: repository no longer signed', 'APT_REPOSITORY_FAILURE'),
                (apt, 'E: Failed to fetch https://archive.ubuntu.com/x 503 Service Unavailable', 'APT_REPOSITORY_FAILURE'),
                (rust, dns, 'RUST_TOOLCHAIN_DNS'),
                (apt, feed + '\nNO_PUBKEY', None), (apt, feed + '\nErr:2 https://example.org/x', None),
                (apt, feed.replace('noble', 'jammy'), None), (apt, 'exit code 100', None),
                (rust, dns + '\nchecksum mismatch', None), ('Build', dns, None)]:
            f = Fixture()
            f.failure['steps'] = [dict(name=step, conclusion='failure')]
            result = f.execute(observe=lambda _: ([], log))
            self.assertEqual(result['failed_targets'][0]['reason'], expected or 'BUILD_OR_UNKNOWN')
            self.assertEqual(len(f.posts), int(bool(expected)))

    def test_fetch_budget(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        with patch.object(brf_fetch.time, 'sleep') as sleep:
            cmd = [sys.executable, '-c', 'import sys; print("Could not resolve host: github.com"); sys.exit(128)']
            self.assertEqual(brf_fetch.run(cmd, 'git', 60), 128)
            self.assertEqual(sleep.call_count, 2)
            cmd[-1] = 'import sys; print("checksum mismatch; connection reset"); sys.exit(1)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 1)
            self.assertEqual(sleep.call_count, 2)
            cmd[-1] = 'import time; time.sleep(10)'
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 0.1), 124)

    def test_transient_then_success(self):
        from scripts.build import brf_fetch
        import sys
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td, patch.object(brf_fetch.time, 'sleep') as sleep:
            cmd = [sys.executable, '-c',
                   'import pathlib,sys; f=pathlib.Path(sys.argv[1]); old=f.exists(); f.touch(); print("connection reset"); sys.exit(0 if old else 1)',
                   str(Path(td)/'marker')]
            self.assertEqual(brf_fetch.run(cmd, 'cargo', 60), 0)
            sleep.assert_called_once_with(10)


if __name__=='__main__':unittest.main()
