"""Read-only protected-main BFP candidate controller. Never build or dispatch."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

from scripts.ci import bfp_candidate as candidate, branch_ci, stack_ci

PATH = '.github/workflows/bfp-candidate-admission.yml'
REF = 'refs/heads/main'
OWNER = 'billradar'
OWNER_ID = 56966687


def request(event):
    inputs = event.get('inputs')
    candidate.require(isinstance(inputs, dict) and set(inputs) == candidate.REQUEST_KEYS
                      and all(isinstance(v, str) for v in inputs.values())
                      and re.fullmatch(r'(?:0|[1-9][0-9]{0,18})', inputs['pr'])
                      and re.fullmatch(r'[1-9][0-9]{0,18}', inputs['cif_run']),
                      'invalid exact controller inputs')
    parsed = dict(inputs, pr=int(inputs['pr']), cif_run=int(inputs['cif_run']))
    candidate.request_fields(parsed)
    return parsed


def owner(value):
    return ((value or {}).get('login'), (value or {}).get('id')) == (OWNER, OWNER_ID)


def context(env, event, get, head):
    return _context(env, event, get, head, PATH)


def _context(env, event, get, head, path):
    """Require the real first attempt of the owner-dispatched current main workflow."""
    sha = env.get('GITHUB_SHA')
    rid = env.get('GITHUB_RUN_ID', '')
    candidate.require(env.get('GITHUB_ACTIONS') == 'true' and env.get('RUNNER_ENVIRONMENT') == 'github-hosted'
                      and env.get('GITHUB_REPOSITORY') == candidate.REPO
                      and env.get('GITHUB_REPOSITORY_ID') == str(candidate.REPO_ID)
                      and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
                      and env.get('GITHUB_REF') == REF and env.get('GITHUB_REF_PROTECTED') == 'true'
                      and env.get('GITHUB_WORKFLOW_REF') == f'{candidate.REPO}/{path}@{REF}'
                      and env.get('GITHUB_WORKFLOW_SHA') == sha == head and stack_ci.oid(sha)
                      and env.get('GITHUB_RUN_ATTEMPT') == '1' and re.fullmatch(r'[1-9][0-9]{0,18}', rid)
                      and env.get('GITHUB_ACTOR') == OWNER and env.get('GITHUB_ACTOR_ID') == str(OWNER_ID)
                      and candidate.repo_identity(event.get('repository'))
                      and owner(event.get('sender')) and event.get('ref') in (REF, 'main'),
                      'only a first owner-dispatched run on protected main may inspect candidates')
    root = get('/branches/main')
    repo = get('')
    candidate.require(root.get('name') == 'main' and root.get('protected') is True
                      and root.get('commit', {}).get('sha') == sha
                      and candidate.repo_identity(repo) and repo.get('default_branch') == 'main'
                      and owner(repo.get('owner')), 'protected default branch or repository owner changed')
    w = get('/actions/workflows/' + Path(path).name)
    run = get('/actions/runs/' + rid)
    candidate.require(type(w.get('id')) is int and w['id'] > 0 and w.get('path') == path
                      and w.get('state') == 'active' and run.get('id') == int(rid)
                      and run.get('workflow_id') == w['id'] and run.get('path', '').split('@')[0] == path
                      and all(candidate.repo_identity(run.get(k)) for k in ('repository', 'head_repository'))
                      and owner(run.get('actor')) and run.get('event') == 'workflow_dispatch'
                      and run.get('head_branch') == 'main' and run.get('head_sha') == sha
                      and run.get('run_attempt') == 1 and run.get('status') == 'in_progress',
                      'no matching live canonical controller run')
    return dict(run_id=int(rid), attempt=1, workflow_id=w['id'], custom_sha=sha)


def fetch_candidate(v, get):
    """Fetch only the exact live PR merge ref into FETCH_HEAD; never check it out."""
    n = v['pr']
    if not n:
        return
    pr = get(f'/pulls/{n}')
    candidate.require(pr.get('number') == n and pr.get('state') == 'open' and pr.get('draft') is True
                      and pr.get('mergeable') is True and pr.get('merge_commit_sha') == v['merge']
                      and all(candidate.repo_identity(pr[k]['repo']) and pr[k]['sha'] == v[k]
                              for k in ('head', 'base')), 'candidate PR changed before object fetch')
    # Retain the hosted network transport (including a configured HTTPS proxy),
    # but no Actions, repository or signing credential enters the Git process.
    transport = ('PATH', 'HOME', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY',
                 'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy',
                 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'CURL_CA_BUNDLE')
    clean = {k: os.environ[k] for k in transport if k in os.environ}
    clean.update(GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_ALLOW_PROTOCOL='https')
    shallow = candidate.git('rev-parse', '--is-shallow-repository').strip() == b'true'
    cmd = ['git', '--no-replace-objects', 'fetch', '--no-tags', '--no-recurse-submodules']
    if shallow:
        cmd.append('--unshallow')
    cmd += ['https://github.com/' + candidate.REPO + '.git', f'refs/pull/{n}/merge']
    subprocess.run(cmd, env=clean, timeout=90, check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    candidate.require(candidate.git('rev-parse', 'FETCH_HEAD').decode().strip() == v['merge'],
                      'candidate merge ref changed during object fetch')


def inspect(env, event, get, inventory, download, fetch=fetch_candidate):
    head = candidate.git('rev-parse', 'HEAD').decode().strip()
    established = context(env, event, get, head)
    v = request(event)
    fetch(v, get)
    result = candidate.resolve(v, get, inventory, download)
    candidate.require(context(env, event, get, candidate.git('rev-parse', 'HEAD').decode().strip())
                      == established, 'controller changed during inspection')
    return dict(result, controller=established)


def scoped_api():
    """Only the synchronous read API helpers see the controller token."""
    token = os.environ.pop('CIF_STACK_TOKEN', None)
    os.environ.pop('GH_TOKEN', None)
    os.environ.pop('GITHUB_TOKEN', None)
    candidate.require(bool(token), 'missing read-only controller token')

    def scoped(fn):
        def call(*args):
            os.environ['CIF_STACK_TOKEN'] = token
            try:
                return fn(*args)
            finally:
                os.environ.pop('CIF_STACK_TOKEN', None)
        return call

    return (scoped(branch_ci.get), scoped(stack_ci.fetch_rows),
            scoped(lambda aid: branch_ci.gh(f'repos/{candidate.REPO}/actions/artifacts/{aid}/zip')))


def main():
    env = os.environ
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    result = inspect(env, event, *scoped_api())
    text = json.dumps(result, sort_keys=True, indent=2)
    with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
        out.write('## Compiler-pilot candidate inspection only\n\n'
                  'No experiment ran, and this result cannot authorize execution or release.\n\n'
                  f'```json\n{text}\n```\n')
    print(text)


if __name__ == '__main__':
    main()
