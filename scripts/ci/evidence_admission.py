"""Read-only historical DRF evidence inspection. No cache or release authority.

Observe only completed same-repository main runs via GitHub's Actions API.
Receipt integrity is necessary but does not attest effective compiler identity,
credential configuration, or retained package bytes. Never authorize a skip.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile
from scripts.ci.planner import digest

REPO = 'billradar/rustdesk-custom'
WORKFLOWS = {'.github/workflows/ci.yml': ('push', 'schedule', 'workflow_dispatch'),
             '.github/workflows/dry-run-manual.yml': ('workflow_dispatch',),
             '.github/workflows/tag.yml': ('workflow_dispatch',),
             '.github/workflows/nightly.yml': ('workflow_dispatch',)}
MAX_AGE = timedelta(days=14)
LIMIT = 1024 * 1024


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def hex_value(value, n):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{%d}' % n, value) is not None


def time(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo is not None, 'INVALID_TIMESTAMP')
    return result


def run_identity(run, repo, run_id):
    path = run.get('path', '').split('@')[0]
    require(repo == REPO and run.get('id') == run_id and type(run_id) is int and run_id > 0
            and run.get('repository', {}).get('full_name') == repo
            and run.get('head_repository', {}).get('full_name') == repo
            and run.get('head_branch') == 'main' and path in WORKFLOWS
            and run.get('event') in WORKFLOWS[path]
            and run.get('status') == 'completed' and run.get('conclusion') == 'success'
            and hex_value(run.get('head_sha'), 40) and type(run.get('run_attempt')) is int
            and run['run_attempt'] > 0, 'UNTRUSTED_OR_INCOMPLETE_RUN')
    kind = 'release-completion' if path in ('.github/workflows/tag.yml', '.github/workflows/nightly.yml') else 'ci-evidence'
    return kind, f"drf-{kind}-{run_id}-attempt-{run['run_attempt']}"


def artifact_identity(rows, run, name, now):
    matches = [a for a in rows if a.get('name') == name]
    require(len(matches) == 1, 'MISSING_OR_AMBIGUOUS_CURRENT_ATTEMPT_ARTIFACT')
    a = matches[0]
    origin = a.get('workflow_run', {})
    created = time(a['created_at'])
    require(type(a.get('id')) is int and a['id'] > 0 and a.get('expired') is False
            and type(a.get('size_in_bytes')) is int and 0 < a['size_in_bytes'] <= LIMIT
            and origin.get('id') == run['id'] and origin.get('head_sha') == run['head_sha']
            and origin.get('head_branch') == 'main'
            and time(run['created_at']) <= created <= time(run['updated_at']) <= now
            and now-created <= MAX_AGE and time(a['expires_at']) > now,
            'ARTIFACT_ORIGIN_AGE_OR_SIZE_MISMATCH')
    require(isinstance(a.get('digest'), str) and a['digest'].startswith('sha256:')
            and hex_value(a['digest'][7:], 64), 'MISSING_ARTIFACT_ARCHIVE_DIGEST')
    return a


def archive_receipt(blob, artifact, kind):
    require(len(blob) == artifact['size_in_bytes'] and len(blob) <= LIMIT and hashlib.sha256(blob).hexdigest() == artifact['digest'][7:], 'ARCHIVE_DIGEST_MISMATCH')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.infolist()
        require(len(names) == 1 and names[0].filename == f'drf-{kind}.json'
                and 0 < names[0].file_size <= LIMIT and not names[0].is_dir(), 'UNEXPECTED_ARCHIVE_CONTENTS')
        raw = z.read(names[0])  # In-memory only; never extract or execute artifact files.
    r = json.loads(raw)
    require(isinstance(r, dict), 'INVALID_RECEIPT')
    return r, hashlib.sha256(raw).hexdigest()


def verify_receipt(r, run, kind):
    require(r.get('result') == 'PASS' and r.get('release_eligible') is False
            and r.get('cross_run_reusable') is False and r.get('production_reusable') is False
            and r.get('run_id') == run['id'] and r.get('run_attempt') == run['run_attempt'], 'RECEIPT_RUN_OR_AUTHORITY_MISMATCH')
    if kind == 'ci-evidence':
        i = r.get('identity', {})
        require(r.get('schema') == 'drf-ci-evidence-v1' and i.get('schema') == 'drf-configured-identity-v1'
                and i.get('custom_sha') == run['head_sha'] and i.get('release_eligible') is False
                and i.get('purpose') == 'ci-native' and r.get('identity_digest') == digest(i)
                and isinstance(i.get('targets'), dict) and bool(i['targets'])
                and r.get('target_ids') == sorted(i['targets'])
                and set(r.get('completions', {})) == set(i['targets'])
                and all(isinstance(c, dict) and hex_value(c.get('sha256'), 64)
                        and type(c.get('run_attempt')) is int and 1 <= c['run_attempt'] <= run['run_attempt']
                        for c in r['completions'].values()), 'CI_IDENTITY_OR_SCOPE_MISMATCH')
        return i['upstream_sha'], sorted(i['targets']), r['identity_digest']
    require(r.get('schema') == 'drf-release-completion-v1' and r.get('purpose') == 'ordinary-cd-dry-run-completion'
            and r.get('repository') == REPO and r.get('custom_sha') == run['head_sha']
            and r.get('channel') == ('stable' if run['path'].split('@')[0].endswith('/tag.yml') else 'nightly')
            and r.get('completion_digest') == digest({k:v for k,v in r.items() if k != 'completion_digest'})
            and r.get('toolchain_attested') is False and r.get('producer_attempt_verified') is False,
            'RELEASE_IDENTITY_OR_SCOPE_MISMATCH')
    ids = [t['target_id'] for t in r['targets']]
    require(ids and ids == sorted(set(ids))
            and all(hex_value(t.get('build_info_sha256'),64) and hex_value(t.get('source_manifest_sha256'),64)
                    and isinstance(t.get('packages'),list) and t['packages']
                    and all(hex_value(p.get('sha256'),64) and type(p.get('size')) is int and p['size'] > 0
                            for p in t['packages']) for t in r['targets']), 'INVALID_TARGET_COVERAGE')
    return r['upstream_sha'], ids, r['completion_digest']


def audit(run, rows, download, *, repo, run_id, now):
    result = dict(schema='drf-historical-observation-v1', run_id=run_id, result='NOT_ADMITTED',
                  reuse_authorized=False, release_eligible=False, skip_targets=[])
    try:
        kind, name = run_identity(run, repo, run_id)
        a = artifact_identity(rows, run, name, now)
        r, sha = archive_receipt(download(a['id']), a, kind)
        upstream, targets, identity = verify_receipt(r, run, kind)
        require(hex_value(upstream,40), 'INVALID_UPSTREAM_SHA')
        require(all(isinstance(t,str) and re.fullmatch('[a-z0-9_-]{1,100}', t) for t in targets), 'INVALID_TARGET_ID')
        result.update(result='OBSERVED_METADATA_ONLY', reason='EFFECTIVE_TOOLCHAIN_AND_PRODUCER_ATTESTATION_REQUIRED',
                      artifact_id=a['id'], artifact_digest=a['digest'], receipt_sha256=sha,
                      attempt=run['run_attempt'], custom_sha=run['head_sha'], upstream_sha=upstream,
                      target_ids=targets, evidence_digest=identity)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, zipfile.BadZipFile, subprocess.SubprocessError):
        # Untrusted payloads must not become instructions, logs or Markdown.
        result['reason'] = 'MISSING_UNTRUSTED_OR_INVALID_EVIDENCE'
    return result


def gh(*args):
    return subprocess.check_output(['gh','api',*args], timeout=60)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    repo=os.environ['GITHUB_REPOSITORY']
    event=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['workflow_run']
    run_id=event['id']
    require(repo == REPO and type(run_id) is int and run_id > 0, 'INVALID_EVENT')
    run=json.loads(gh(f'repos/{repo}/actions/runs/{run_id}'))
    rows=[]
    if run.get('run_attempt') == event.get('run_attempt') and run.get('head_sha') == event.get('head_sha'):
        try:
            run_identity(run,repo,run_id)
            comparison=json.loads(gh(f'repos/{repo}/compare/{run["head_sha"]}...main'))
            require(comparison.get('status') in ('ahead','identical'), 'SOURCE_NOT_IN_MAIN_HISTORY')
            for page in range(1,11):
                batch=json.loads(gh(f'repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100&page={page}'))['artifacts']
                rows.extend(batch)
                if len(batch)<100: break
            else: rows=[]  # Bounded enumeration; never accept an incomplete inventory.
        except (ValueError, KeyError, TypeError, subprocess.SubprocessError):
            rows=[]
    result=audit(run, rows, lambda aid:gh(f'repos/{repo}/actions/artifacts/{aid}/zip'),repo=repo,run_id=run_id,now=datetime.now(timezone.utc))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(result['result']+' — no build skip or release authority')


if __name__=='__main__':main()
