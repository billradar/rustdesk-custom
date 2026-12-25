#!/usr/bin/env python3
"""Redacted diagnostics and explicit failure categories, never ignore build failures."""
import json,os,subprocess,sys
from pathlib import Path
from scripts.build.worker import commands, windows_helper
from scripts.signing.production_config import NAMES,scan_bytes
# Redirected Windows stdout may default to CP1252, even for UTF-8 Flutter logs.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8')
platform=os.environ['PLATFORM'];arch=os.environ['PLATFORM_ARCH'];variant=os.environ['VARIANT']
values=sorted([os.environ[n] for n in NAMES if os.environ.get(n)],key=len,reverse=True)
def redact(text):
    for value in values:text=text.replace(value,'[REDACTED]')
    scan_bytes(text.encode());return text
from scripts.build.bfp_admission import guard as guard_bfp_admission
guard_bfp_admission(os.environ)
steps=commands(os.environ)
from scripts.build.bfp_resources import report as report_resources
resources=report_resources()
from scripts.ci.bfp_trial import configure as configure_trial
configure_trial(os.environ)
from scripts.build.bfp_parallelism import apply as apply_parallelism
apply_parallelism(resources, os.environ)
if platform=='windows':
    windows_helper(os.environ)
from scripts.build.bfp_build_metrics import Metrics, cargo_timings
from scripts.build.bfp_rustc_observe import capture as capture_rustc
metrics=Metrics(resources, os.environ)
lines=[]
with cargo_timings(os.environ), capture_rustc(os.environ) as rustc_observation:
 for command in steps:
     p=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                        text=True,encoding='utf-8',errors='replace')
     try:
         for line in p.stdout:
             line=redact(line)
             metrics.line(line)
             print(line,end='',flush=True)
             lines.append(line)
             lines=lines[-100:]
     except BaseException:
         p.terminate()
         p.wait()
         raise
     code=p.wait()
     if code:
         break
reason=''.join(lines)
categories=['PATCH_COMPAT','BUILD_COMPAT','TOOLCHAIN','DEPENDENCY','PLATFORM_API','ARCH','PACKAGE','SIGNING','PROVENANCE','INFRASTRUCTURE']
category=next((c for c in categories if c+':' in reason),'UNKNOWN')
report={'target':platform+'-'+arch+'-'+variant,'result':'PASS' if code==0 else 'FAIL','exit_code':code,'failure_category':None if code==0 else category,'workflow_run':os.environ['GITHUB_RUN_ID'],'job':os.environ['GITHUB_JOB'],'upstream_sha':os.environ['UPSTREAM_EXPECTED_SHA'],'patchset':os.environ['PATCHSET'],'diagnostic_tail':lines if code else []}
out=Path('.work/target-diagnostic');out.mkdir(parents=True,exist_ok=True);(out/'diagnostic.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
try:
    metrics.finish(code, os.environ, rustc_observation=rustc_observation)
except (OSError, ValueError, TypeError, OverflowError):
    print('BFP optional measurements unavailable', flush=True)
sys.exit(code)
