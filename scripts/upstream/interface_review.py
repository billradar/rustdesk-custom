#!/usr/bin/env python3
"""Record unknown interfaces and propose report-only PRs; never approve profiles."""
import argparse
import base64
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from scripts.build import build_adapter
from scripts.platform import platform_adapter
from scripts.upstream.patchsets import patchset_for_version, patch_hash, profile_for_version
from scripts.validation.compatibility import contracts

ROOT=Path(__file__).resolve().parents[2]
REPOSITORY='billradar/rustdesk-custom'
SCHEMA='upstream-interface-review-v1'


def output(key,value):
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:f.write(key+'='+value+'\n')


def collect(source, upstream_sha, out, channel='ci'):
    if channel not in ('ci','nightly'):raise ValueError('Unsupported interface review channel')
    if not re.fullmatch('[0-9a-f]{40}',upstream_sha):raise ValueError('Exact upstream SHA required')
    actual=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    if actual!=upstream_sha:raise ValueError('Source identity mismatch')
    if subprocess.check_output(['git','-C',str(source),'status','--porcelain','--ignore-submodules=none'],text=True).strip():
        raise ValueError('Source review requires clean upstream')
    known=json.loads((ROOT/'metadata/build/adapter-profiles.json').read_text())['profiles']
    try:
        profile,critical=build_adapter.inspect(source)
        inspection_error=None
    except Exception as e:
        profile=None;critical=None;inspection_error=str(e)

    # The bridge adapter and native platform adapters are independent review
    # surfaces. A known Windows/bridge profile must never hide an unknown
    # Linux, macOS, or Android build interface.
    platform_known=json.loads((ROOT/'metadata/platform/adapter-profiles.json').read_text())
    platform_interfaces={}
    platform_unknown=[]
    for platform,architectures in {
        'linux':['x86_64','aarch64'],
        'macos':['x86_64','aarch64'],
        'android':['aarch64','armv7','x86_64'],
    }.items():
        for arch in architectures:
            key=platform+'/'+arch
            try:
                observed,_=platform_adapter.inspect(source,platform,arch)
                platform_interfaces[key]=observed
                if observed['signature'] not in platform_known['approved'].get(platform,[]):
                    platform_unknown.append(key+': '+observed['signature'])
            except Exception as e:
                platform_interfaces[key]={'platform':platform,'architecture':arch,'inspection_error':str(e)}
                platform_unknown.append(key+': inspection failed: '+str(e))

    build_known=bool(profile and any(p['signature']==profile['signature'] for p in known))
    if build_known and not platform_unknown:
        output('review_needed','false');return None
    # A reviewed CI family can avoid repeating static interface reports on
    # every compatible HEAD. This does not grant native or release admission.
    if channel == 'ci' and profile and profile.get('upstream_version'):
        from scripts.build.ci_recipe_family import match
        try:
            family = match(source, profile, upstream_sha, ROOT)
        except ValueError as exc:
            print('CI interface family not reusable: ' + str(exc))
            family = None
        if family is not None:
            print('Reviewed CI interface family matched: ' + family['id'] +
                  '; native worker and release admission remain separate')
            output('review_needed','false')
            return None
    base=known[-1]
    # Public diagnostics only; the read job never loads production configuration.
    packet={'schema':SCHEMA,'approval':'REQUIRED / NOT APPROVED','upstream_repository':'rustdesk/rustdesk',
        'channel':channel,
        'upstream_sha':upstream_sha,'custom_repository_sha':os.environ['GITHUB_SHA'],
        'workflow_run':os.environ['GITHUB_RUN_ID'],'observed_profile':profile,
        'inspection_error':inspection_error,'critical':critical,'compared_profile':base.get('id','latest-reviewed-profile'),
        'platform_interfaces':platform_interfaces,'platform_unknown':platform_unknown,
        'review_identity':build_adapter.digest({'upstream_sha':upstream_sha,'observed_profile':profile,
                                                'platform_interfaces':platform_interfaces}),
        'checks':{'interface':'UNKNOWN / BLOCKED','patches':{},'rust_compile':'NOT RUN',
                  'bridge':'NOT RUN','flutter_analyze':'NOT RUN','runtime':'NOT TESTED'}}
    old=json.dumps(base.get('critical',{}),indent=2,sort_keys=True).splitlines()
    compared={k:critical[k] for k in base.get('critical',{}) if critical and k in critical} if critical else None
    new=json.dumps(compared,indent=2,sort_keys=True).splitlines()
    packet['upstream_compare_url']='https://github.com/rustdesk/rustdesk/compare/'+base['reviewed_upstream_sha']+'...'+upstream_sha
    packet['critical_diff']='\n'.join(difflib.unified_diff(old,new,fromfile=base['id'],tofile=upstream_sha,lineterm=''))
    if profile:
        try:
            patchset=patchset_for_version(profile['upstream_version'],channel)
        except (ValueError, KeyError) as e:
            packet['patchset_error']=str(e)
            patchset=None
    else:
        patchset=None
    if patchset:
        packet['patch_profile']=profile_for_version(profile['upstream_version'],channel)
        packet['patchset']=patchset
        packet['patch_hashes']={k:patch_hash(k,patchset) for k in ['common','sos']}
        for variant in ['standard','sos']:
            with tempfile.TemporaryDirectory() as tmp:
                tree=Path(tmp)/'source';shutil.copytree(source,tree,symlinks=True)
                p=subprocess.run(['bash',str(ROOT/'scripts/source/apply_patches.sh'),str(tree),variant],
                    env=dict(os.environ,PATCHSET=patchset,BUILD_CHANNEL=channel),capture_output=True,text=True)
                result={'patch_apply':'PASS' if p.returncode==0 else 'FAIL','api_structure':'NOT RUN'}
                if p.returncode:
                    # Only file/hunk diagnostics, never an environment dump.
                    result['diagnostic']=(p.stdout+p.stderr)[-6000:]
                else:
                    try:contracts(tree,variant,patchset);result['api_structure']='PASS'
                    except Exception as e:result.update(api_structure='FAIL',diagnostic=str(e))
                packet['checks']['patches'][variant]=result
    # Preserve the digest's key spelling in the artifact. JSON otherwise turns
    # YAML boolean keys into lowercase "true"/"false", while digest() uses
    # "True"/"False". Normalize the report with the same collision checks before
    # writing it so the reader verifies exactly the identity collected here.
    packet=build_adapter._digest_value(packet)
    out.mkdir(parents=True,exist_ok=True)
    (out/'proposal.json').write_text(json.dumps(packet,indent=2)+'\n')
    output('review_needed','true')
    print('Unknown interface recorded; approval remains REQUIRED')
    return packet


def request(path, method='GET', data=None, missing=False):
    req=urllib.request.Request('https://api.github.com/repos/'+REPOSITORY+'/'+path,
        headers={'Accept':'application/vnd.github+json','Authorization':'Bearer '+os.environ['GH_TOKEN'],
                 'User-Agent':'rustdesk-custom-interface-review'},method=method,
        data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(req,timeout=60) as r:return json.load(r)
    except urllib.error.HTTPError as e:
        if missing and e.code==404:return None
        raise


def validate_report(p):
    """Validate report contents without claiming they belong to the current run."""
    if not isinstance(p,dict):raise ValueError('Invalid review report')
    if p.get('schema')!=SCHEMA or p.get('approval')!='REQUIRED / NOT APPROVED' or p.get('upstream_repository')!='rustdesk/rustdesk':
        raise ValueError('Invalid/unapproved review packet')
    if p.get('channel','ci') not in ('ci','nightly'):raise ValueError('Invalid report channel')
    for key in ['upstream_sha','custom_repository_sha']:
        if not re.fullmatch('[0-9a-f]{40}',str(p.get(key,''))):raise ValueError('Invalid packet identity')
    if not re.fullmatch('[1-9][0-9]*',str(p.get('workflow_run',''))):raise ValueError('Invalid report run')
    if not isinstance(p.get('checks'),dict):raise ValueError('Missing report checks')
    if p['checks'].get('interface')!='UNKNOWN / BLOCKED':raise ValueError('Review must not claim approval')
    if p['checks'].get('rust_compile')!='NOT RUN' or p['checks'].get('bridge')!='NOT RUN' or p['checks'].get('flutter_analyze')!='NOT RUN' or p['checks'].get('runtime')!='NOT TESTED':
        raise ValueError('Review must not invent compilation/runtime validation')
    if p.get('observed_profile') is not None:
        if (not isinstance(p['observed_profile'],dict) or not isinstance(p.get('critical'),dict)
                or not re.fullmatch('[0-9a-f]{64}',str(p['observed_profile'].get('signature','')))
                or build_adapter.digest(p['critical'])!=p['observed_profile']['signature']):
            raise ValueError('Observed interface signature mismatch')
    if 'platform_interfaces' in p:
        if not isinstance(p['platform_interfaces'],dict) or not isinstance(p.get('platform_unknown'),list):
            raise ValueError('Invalid native platform review data')
        expected=build_adapter.digest({'upstream_sha':p['upstream_sha'],
            'observed_profile':p.get('observed_profile'),
            'platform_interfaces':p['platform_interfaces']})
        if p.get('review_identity')!=expected:
            raise ValueError('Native platform review identity mismatch')
        for key,item in p['platform_interfaces'].items():
            if not isinstance(key,str) or not isinstance(item,dict):
                raise ValueError('Invalid native platform observation')
            if 'inspection_error' not in item and not re.fullmatch('[0-9a-f]{64}',str(item.get('signature',''))):
                raise ValueError('Invalid native platform signature')


def validate_packet(p):
    validate_report(p)
    if p['custom_repository_sha']!=os.environ['GITHUB_SHA'] or str(p['workflow_run'])!=os.environ['GITHUB_RUN_ID']:
        raise ValueError('Review packet is not from this exact run/commit')


def report_identity(packet):
    if packet.get('review_identity'):
        return packet['review_identity']
    return packet['observed_profile']['signature'] if packet.get('observed_profile') else packet['upstream_sha']


def recover_report(current, head, signature):
    """Read an immutable, report-only branch; never rewrite its historical data."""
    if not re.fullmatch('[0-9a-f]{40}',head):raise ValueError('Invalid review branch head')
    compare=request('compare/'+current+'...'+head)
    files=compare.get('files',[])
    if (len(files)!=1 or files[0].get('status')!='added'
            or not re.fullmatch(r'docs/upstream-interface-reviews/[0-9a-f]{40}\.json',files[0].get('filename',''))):
        raise ValueError('Existing review branch has unexpected changes; refusing reuse')
    path=files[0]['filename']
    tree_sha=request('git/commits/'+head)['tree']['sha']
    tree=request('git/trees/'+tree_sha+'?recursive=1')
    entries=[entry for entry in tree.get('tree',[]) if entry.get('path')==path]
    if (tree.get('truncated',True) or len(entries)!=1 or entries[0].get('mode')!='100644'
            or entries[0].get('type')!='blob' or entries[0].get('sha')!=files[0].get('sha')):
        raise ValueError('Existing review report is not a verified regular JSON file')
    blob=request('git/blobs/'+entries[0]['sha'])
    if (blob.get('encoding')!='base64' or not isinstance(blob.get('size'),int)
            or not 0<blob['size']<=1024*1024 or len(blob.get('content',''))>2*1024*1024):
        raise ValueError('Existing review report is oversized or invalid')
    raw=base64.b64decode(''.join(blob['content'].split()),validate=True)
    if len(raw)!=blob['size']:raise ValueError('Existing review report size mismatch')
    report=json.loads(raw)
    validate_report(report)
    if path!='docs/upstream-interface-reviews/'+report['upstream_sha']+'.json' or report_identity(report)!=signature:
        raise ValueError('Existing review report has a different source or interface identity')
    run=request('actions/runs/'+str(report['workflow_run']))
    trusted_discovery=((run.get('path')=='.github/workflows/nightly.yml'
                        and run.get('event')=='workflow_dispatch' and report.get('channel')=='nightly')
                       or (run.get('path')=='.github/workflows/upstream-main-compatibility.yml'
                           and run.get('event') in ('schedule','workflow_dispatch')
                           and report.get('channel','ci')=='ci'))
    if (run.get('head_sha')!=report['custom_repository_sha'] or run.get('head_branch')!='main'
            or not trusted_discovery
            or run.get('repository',{}).get('full_name')!=REPOSITORY):
        raise ValueError('Existing review report is not from the trusted discovery workflow')
    return report


def publish(packet):
    # Only Main Route may open report-only drafts; retain historical Nightly report recovery.
    if (os.environ.get('GITHUB_REPOSITORY')!=REPOSITORY or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') not in ('schedule','workflow_dispatch')
            or os.environ.get('GITHUB_WORKFLOW_REF')!=REPOSITORY+'/.github/workflows/upstream-main-compatibility.yml@refs/heads/main'):
        raise ValueError('Review PR writes require protected Main Route context')
    validate_packet(packet)
    if packet.get('channel')!='ci':raise ValueError('Only Main Route CI discovery may propose interface reviews')
    signature=report_identity(packet)
    if not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}',signature):raise ValueError('Invalid review identity')
    branch='automation/upstream-interface-'+signature
    owner=REPOSITORY.split('/')[0]
    existing=request('pulls?state=all&head='+owner+':'+branch+'&base=main')
    if existing:
        print('Review already recorded: '+existing[0]['html_url']);return existing[0]['html_url']
    # The only proposed change is a non-executable report, never adapter-profiles.json.
    path='docs/upstream-interface-reviews/'+packet['upstream_sha']+'.json'
    current=request('git/ref/heads/main')['object']['sha']
    if current!=os.environ['GITHUB_SHA']:raise ValueError('Main advanced; retry on its current trusted revision')
    ref=request('git/ref/heads/'+branch,missing=True)
    report=packet
    if ref:
        # Recover a PR-creation failure without resetting/replacing the branch.
        head=ref['object']['sha']
        report=recover_report(current,head,signature)
    else:
        parent=request('git/commits/'+current)
        tree=request('git/trees','POST',{'base_tree':parent['tree']['sha'],'tree':[{'path':path,'mode':'100644','type':'blob','content':json.dumps(packet,indent=2)+'\n'}]})
        commit=request('git/commits','POST',{'message':'docs: record unknown upstream interface '+packet['upstream_sha'][:12],
            'tree':tree['sha'],'parents':[current]})
        request('git/refs','POST',{'ref':'refs/heads/'+branch,'sha':commit['sha']})
        head=commit['sha']
    if (request('git/ref/heads/main')['object']['sha']!=current
            or request('git/ref/heads/'+branch)['object']['sha']!=head):
        raise ValueError('Review refs changed during validation; retry without overwriting them')
    body=('Unknown upstream interface detected at `'+report['upstream_sha']+'`.\n\n'
        'This report records the observed signature, reviewed-baseline diff and independent Standard/SOS patch/application structure checks. '
        'It does not modify the approved profile list, select a new patch generation, authorize publication, or claim successful compilation/runtime testing. '
        'A maintainer must inspect the changes and explicitly approve the interface before the normal gate can pass.\n\n'
        'Stored report discovery run: https://github.com/'+REPOSITORY+'/actions/runs/'+str(report['workflow_run']))
    if report is not packet:
        body+=('\n\nRecovered the existing report without changing its branch or contents. '
            'Current discovery at `'+packet['upstream_sha']+'` has the same review identity; '
            'the stored checks apply only to the historical report source, not the current discovery.\n\n'
            'Current discovery run: https://github.com/'+REPOSITORY+'/actions/runs/'+os.environ['GITHUB_RUN_ID'])
    pr=request('pulls','POST',{'title':'Review unknown upstream build interface '+signature[:12],
        'head':branch,'base':'main','body':body,'draft':True})
    print('Created review draft: '+pr['html_url']);return pr['html_url']


if __name__=='__main__':
    a=argparse.ArgumentParser();sub=a.add_subparsers(dest='mode',required=True)
    p=sub.add_parser('collect');p.add_argument('--source',type=Path,required=True);p.add_argument('--sha',required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--channel',choices=('ci','nightly'),default='ci')
    p=sub.add_parser('publish');p.add_argument('--packet',type=Path,required=True)
    args=a.parse_args()
    if args.mode=='collect':collect(args.source,args.sha,args.out,args.channel)
    else:publish(json.loads(args.packet.read_text()))
