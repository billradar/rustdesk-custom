"""Comparison requires exact, successful, independently verified observations."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import yaml

from scripts.ci import bfp_linux as pilot, bfp_metrics as m
from scripts.ci.planner import ROOT
import test_bfp_linux as fixtures
from test_bfp_linux import context, IMAGE_ID


class ComparisonTests(unittest.TestCase):
    def fixture(self, root, mode, rid):
        env,event=context(mode=mode);env['GITHUB_RUN_ID']=str(rid)
        p=pilot.plan(env,event);root.mkdir()
        fixtures.BFPTests().populate(root,p)
        result=pilot.summarize(p,root)
        (root/'pilot-result.json').write_text(json.dumps(result))
        jobs=dict(paired_job_seconds=130 if mode=='fresh' else 120,all_job_seconds=160 if mode=='fresh' else 150,execution_span_seconds=140 if mode=='fresh' else 130)
        return result,jobs,'sha256:'+'a'*64

    def test_compare_inclusive_times_and_no_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);f=self.fixture(d/'f','fresh',42);p=self.fixture(d/'p','paired',43)
            r=m.compare(f,p)
            self.assertEqual(r['metrics']['inclusive_variant_build_seconds']['fresh_seconds'],120)
            self.assertEqual(r['metrics']['paired_job_seconds']['saved_seconds'],10)
            self.assertEqual(r['samples_per_mode'],1)
            self.assertIsNone(r['billed_minutes'])
            for key in ('release_eligible','rollout_authorized','cross_run_reusable','build_skip_authorized'):self.assertIs(r[key],False)
            with self.assertRaises(ValueError):m.compare(p,f)
            for field in ('custom_sha','upstream_sha','runner','arch'):
                bad=copy.deepcopy(p);bad[0]['plan'][field]='other'
                with self.assertRaisesRegex(ValueError,'drift'):m.compare(f,bad)
            for field in ('dependency_inventory_sha256','build_recipe_sha256'):
                bad=copy.deepcopy(p);bad[0]['images'][1][field]='0'*64
                with self.assertRaisesRegex(ValueError,'drift'):m.compare(f,bad)
            bad=copy.deepcopy(p);bad[0]['environments'][0]['image_version']=None
            with self.assertRaisesRegex(ValueError,'missing host'):m.compare(f,bad)
            bad=copy.deepcopy(p);bad[0]['plan']['run_id']=42
            with self.assertRaisesRegex(ValueError,'distinct'):m.compare(f,bad)

    def test_actual_package_fingerprint_is_order_independent(self):
        with patch('subprocess.check_output',side_effect=[b'foo\t1\nbar\t2\n',b'bar\t2\nfoo\t1\n',b'foo\t2\nbar\t2\n']) as cmd:
            a=pilot.package_inventory(IMAGE_ID);b=pilot.package_inventory(IMAGE_ID);c=pilot.package_inventory(IMAGE_ID)
            self.assertEqual(a,b);self.assertNotEqual(a,c)
            self.assertIn('none',cmd.call_args.args[0]);self.assertIn('dpkg-query',cmd.call_args.args[0])
        with patch('subprocess.check_output',return_value=b'bad row\n'),self.assertRaises(ValueError):pilot.package_inventory(IMAGE_ID)

    def test_job_metrics_count_parallel_time_separately(self):
        def job(id,name,start,end,conclusion='success'):
            return dict(id=id,name=name,started_at=f'2026-12-10T00:00:{start:02}Z',completed_at=f'2026-12-10T00:00:{end:02}Z',status='completed',conclusion=conclusion)
        rows=[job(1,'prepare',0,20),job(2,'paired',10,40),job(3,'skipped',0,0,'skipped')]
        self.assertEqual(m.job_metrics(rows),dict(paired_job_seconds=30,all_job_seconds=50,execution_span_seconds=40))
        with self.assertRaises(ValueError):m.job_metrics(rows+[job(4,'other',0,20,'failure')])
        with self.assertRaises(ValueError):m.job_metrics(rows+[job(4,'paired',0,20)])

    def test_archive_and_run_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);receipt,_,_=self.fixture(d/'src','fresh',42);p=receipt['plan'];dest=d/'dest';dest.mkdir()
            b=io.BytesIO()
            with zipfile.ZipFile(b,'w') as z:
                for name in m.FILES:z.write(d/'src'/name,name)
            blob=b.getvalue();run=dict(id=42,event='workflow_dispatch',path='.github/workflows/'+pilot.WORKFLOW,repository={'full_name':pilot.REPO},head_repository={'full_name':pilot.REPO},status='completed',conclusion='success',run_attempt=p['run_attempt'],head_sha=p['custom_sha'])
            artifact=dict(name=f"bfp-linux-pilot-42-attempt-{p['run_attempt']}",id=99,expired=False,workflow_run=dict(id=42,head_sha=p['custom_sha']),size_in_bytes=len(blob),digest='sha256:'+hashlib.sha256(blob).hexdigest())
            job=dict(id=1,name='paired',status='completed',conclusion='success',started_at='2026-12-10T00:00:00Z',completed_at='2026-12-10T00:02:00Z')
            def api(path):
                if '/artifacts?' in path:return dict(total_count=1,artifacts=[artifact])
                if '/jobs?' in path:return dict(total_count=1,jobs=[job])
                return run
            self.assertEqual(m.load(42,dest,api=api,download=lambda _:blob)[0],receipt)
            artifact['digest']='sha256:'+'0'*64
            with self.assertRaisesRegex(ValueError,'digest'):m.load(42,dest,api=api,download=lambda _:blob)
            run['conclusion']='cancelled'
            with self.assertRaisesRegex(ValueError,'successful'):m.load(42,dest,api=api,download=lambda _:blob)

    def test_workflow_metadata_only(self):
        w=yaml.safe_load((ROOT/'.github/workflows/bfp-linux-compare.yml').read_text())
        self.assertEqual(set(w['on']),{'workflow_dispatch'})
        self.assertEqual(w['permissions'],{'contents':'read','actions':'read'})
        self.assertEqual(w['jobs']['compare']['steps'][-1]['with']['path'],'.work/bfp-comparison.json')
