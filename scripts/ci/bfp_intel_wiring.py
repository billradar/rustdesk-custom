"""Owner-only Intel source preflight wiring. Never a client build or release gate."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
import platform
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.ci import bfp_admission_only as admission, bfp_candidate as candidate
from scripts.ci import bfp_intel_bridge as bridge, bfp_intel_source_stage as worker
from scripts.ci import bfp_intel_identity as identity, stack_ci

require = candidate.require
TEMPLATES = Path(__file__).resolve().parents[2] / 'docs/audits/bfp-intel'
WORKER = (TEMPLATES / 'executor.yml.in').read_bytes()
TOKEN = b'__REVIEWED_WORKER_COMMIT__'
URL = 'https://github.com/' + identity.REPO + '.git'
SDK = 'https://storage.googleapis.com/flutter_infra_release/releases/stable/macos/flutter_macos_3.22.3-stable.zip'


def controller(sha):
    """For offline review only: a string, tag, or substituted worker cannot be pinned."""
    require(stack_ci.oid(sha) and candidate.git('cat-file', '-t', sha) == b'commit\n'
            and candidate.git('ls-tree', '-z', sha, '--', worker.EXECUTOR).startswith(b'100644 blob ')
            and candidate.git_file(sha, worker.EXECUTOR) == WORKER, 'missing reviewed worker object')
    return _static(sha)


def _static(sha):
    require(stack_ci.oid(sha), 'invalid pin')
    template = (TEMPLATES / 'controller.yml.in').read_bytes()
    require(template.count(TOKEN) == 1, 'ambiguous executor pin')
    return template.replace(TOKEN, sha.encode())


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def decode(raw):
    require(isinstance(raw, str) and 0 < len(raw) < 4096, 'invalid preflight record length')
    data = json.loads(raw)
    require(isinstance(data, dict) and canonical(data) == raw, 'noncanonical preflight record')
    return data


def receipt(ticket, source_digest):
    require(candidate.sha256(source_digest), 'invalid prepared source digest')
    proof = (json.dumps(bridge.proof(ticket), sort_keys=True) + '\n').encode()
    return dict(schema=worker.PREFLIGHT_SCOPE,
                ticket_sha256=hashlib.sha256(canonical(ticket).encode()).hexdigest(),
                bridge_proof_sha256=hashlib.sha256(proof).hexdigest(),
                source_manifest_sha256=source_digest, cleaned=True,
                benchmark=False, release_eligible=False, cross_run_reusable=False)


def control(mode, env, event, api):
    require(mode in ('admit', 'recheck') and env.get('GITHUB_JOB') == mode
            and env.get('RUNNER_OS') == 'Linux', 'expected isolated controller')
    trial = worker.trust(env, event, *api)
    ticket = worker.source_identity(trial, 'standard')
    require(candidate.git_file(ticket['controller_sha'], worker.CALLER) == _static(ticket['executor_sha']),
            'unexpected static caller')
    if mode == 'admit':
        return ticket
    require(env['BFP_TICKET'] == canonical(ticket), 'admission moved')
    actual = decode(env['BFP_RECEIPT'])
    expected = receipt(ticket, actual.get('source_manifest_sha256'))
    require(canonical(expected) == env['BFP_RECEIPT'], 'stale or unexpected preflight receipt')
    return expected


def public_env():
    return dict(PATH=os.environ['PATH'], GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1',
                GIT_CONFIG_GLOBAL='/dev/null', GIT_ALLOW_PROTOCOL='https')


def public_get(path):
    # Anonymous live freshness checks only; authenticated artifact reads stay in Linux jobs.
    require(path == '' or path.startswith(('/branches/', '/actions/', '/pulls/', '/pulls?')),
            'unexpected public endpoint')
    url = 'https://api.github.com/repos/' + identity.REPO + path
    raw = subprocess.check_output(['curl', '--disable', '--fail', '--silent', '--globoff',
                                   '--proto', '=https', '--max-time', '25', '--max-filesize',
                                   '16777216', url], env=public_env(), timeout=30)
    require(0 < len(raw) <= 16777216, 'public API response out of bounds')
    return json.loads(raw)


def live(env, event, ticket, get, inventory, now):
    """No bearer token, callbacks to a credentialed process, or candidate imports."""
    root = candidate.git('rev-parse', 'HEAD').decode().strip()
    controller_run = admission._context(env, event, get, root, worker.CALLER)
    inputs = dict(event['inputs'])
    require(inputs.pop('profile', None) == ticket['profile'] == 'off'
            and ticket['variant'] == 'standard', 'source preflight only')
    request = admission.request(dict(event, inputs=inputs))
    lock = worker.approved_lock(root, request)
    worker.verify_pin(get, controller_run, lock)
    require(ticket['executor_sha'] == lock['executor_sha'], 'stale worker')
    admission.fetch_candidate(request, get)
    merge = request['merge']
    require(worker.reviewed_tree(root, merge) == lock['tree_sha256'], 'unreviewed merge tree')
    tree = candidate.git('rev-parse', merge + '^{tree}').decode().strip()
    trial = dict(controller=controller_run, candidate_tree=tree, executor_sha=lock['executor_sha'],
                 profile='off', bridge_manifest_sha256=lock['bridge_manifest_sha256'],
                 candidate=dict(request, drf_evidence_digest=ticket['proof_digest']))
    require(worker.source_identity(trial, 'standard') == ticket, 'ticket does not match protected inputs')
    current, branch, stack = candidate.topology(request, get, inventory, candidate.related, candidate.parents)
    candidate.latest_run(request, branch, stack, get, now())
    require(current == root, 'protected main changed')
    return trial


def clone_at(dest, sha, tree=None):
    require(stack_ci.oid(sha), 'invalid detached checkout')
    dest.mkdir(mode=0o700)
    for args in (['init', '-q'], ['fetch', '-q', '--no-tags', '--no-recurse-submodules', '--depth=1', URL, sha],
                 ['checkout', '-q', '--detach', sha]):
        subprocess.run(['git', '--no-replace-objects', *args], cwd=dest, check=True, env=public_env(),
                       timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    worker.checkout(dest, sha, tree)


def source(repo, clean, trial, ticket, refresh):
    (repo/'.work').mkdir(mode=0o700)
    clean['VCPKG_ROOT'] = str(repo/'.work/vcpkg')
    with worker.local_stage(repo, clean) as work:
        archive = work/'bfp-runtime/sdk.zip'
        subprocess.run(['curl', '--disable', '--fail', '--silent', '--proto', '=https',
                        '--max-filesize', '2147483647', '--max-time', '600', '--output', str(archive), SDK],
                       check=True, timeout=610, env=public_env())
        clean['BFP_BRIDGE_FLUTTER_ARCHIVE'] = str(archive)
        require(refresh() == trial, 'freshness changed before preparation')
        worker.prepare_source(repo, clean, timeout=2400)
        _, source_digest = worker.fresh(repo, clean, trial)
        result = receipt(ticket, source_digest)
        require(bridge.verify(work/'bfp-input/bridge', ticket) == result['bridge_proof_sha256'],
                'bridge proof mismatch')
    return result


def prepare(env, event):
    ticket = identity.shape(decode(env['BFP_TICKET']))
    require(not any(env.get(k) for k in ('CIF_STACK_TOKEN', 'GITHUB_TOKEN', 'GH_TOKEN')),
            'no reader credentials on worker')
    require(platform.system() == 'Darwin' and platform.machine() == 'x86_64', 'not native Intel macOS')

    def refresh():
        return live(env, event, ticket, public_get, lambda: stack_ci.fetch_rows(public_get),
                    lambda: datetime.now(timezone.utc))
    root = Path.cwd().resolve()
    worker.checkout(root, ticket['controller_sha'])
    trial = refresh()
    clean = worker.host(env, trial)
    clean[identity.ENV] = canonical(ticket)
    require(identity.from_env(clean) == ticket, 'host mismatch')
    (root/'.work').mkdir(mode=0o700)
    with TemporaryDirectory(dir=root/'.work') as tmp:
        executor, repo = Path(tmp)/'executor', Path(tmp)/'candidate'
        clone_at(executor, ticket['executor_sha'])
        require((executor/worker.EXECUTOR).read_bytes() == WORKER
                and (root/worker.CALLER).read_bytes() == controller_from(executor, ticket['executor_sha']),
                'static caller or worker drift')
        clone_at(repo, ticket['custom_sha'], ticket['tree'])
        result = source(repo, clean, trial, ticket, refresh)
    require(not Path(tmp).exists(), 'checkout cleanup failed')
    return result


def controller_from(executor, sha):
    # The worker commit need not be an ancestor of the caller.
    prior = Path.cwd()
    try:
        os.chdir(executor)
        return controller(sha)
    finally:
        os.chdir(prior)


def main(args):
    if args == ['worker']:
        sys.stdout.buffer.write(WORKER)
        return
    if len(args) == 2 and args[0] == 'controller':
        sys.stdout.buffer.write(controller(args[1]))
        return
    require(len(args) == 1 and args[0] in ('admit', 'preflight', 'recheck'), 'unknown wiring mode')
    mode = args[0]
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes())
    if mode == 'preflight':
        name, data = 'receipt', prepare(os.environ, event)
    else:
        name = 'ticket'
        data = control(mode, os.environ, event, admission.scoped_api())
        if mode == 'recheck':
            print('Intel source preflight only: ' + canonical(data))
            return
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as stream:
        print(name + '=' + canonical(data), file=stream)


if __name__ == '__main__':
    main(sys.argv[1:])
