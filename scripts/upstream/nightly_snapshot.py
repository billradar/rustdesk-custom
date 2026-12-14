"""Read only v4 data from development. Never check out branch code or hooks."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from scripts.upstream.patchset_version import current, ROOT

REPO = 'billradar/rustdesk-custom'
URL = f'https://github.com/{REPO}.git'
PREFIX = 'patchsets/v4'
FILE = re.compile(r'(?:CHANGELOG\.md|patchset\.json|(?:common|sos)/[0-9]{4}-[a-zA-Z0-9_-]+\.patch)')


def git(directory, *args):
    return subprocess.check_output(['git', *args], cwd=directory, timeout=120,
                                   env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def check_sha(value):
    if not re.fullmatch('[a-f0-9]{40}', value):
        raise ValueError('Full patch commit required')
    return value


def export(repo, sha, root):
    """Materialize only allowlisted regular blobs, independent of git filters."""
    check_sha(sha)
    if git(repo, 'rev-parse', sha+'^{commit}').decode().strip() != sha:
        raise ValueError('Expected immutable commit')
    entries = git(repo, 'ls-tree', '-rz', sha, '--', PREFIX).split(b'\0')
    names = set()
    total = 0
    for row in filter(None, entries):
        header, name = row.decode('ascii').split('\t', 1)
        mode, kind, oid = header.split()
        rel = name.removeprefix(PREFIX+'/')
        if (mode != '100644' or kind != 'blob' or not FILE.fullmatch(rel)
                or rel.lower() in names or len(names) >= 256):
            raise ValueError('Unsafe patch entry')
        names.add(rel.lower())
        total += int(git(repo, 'cat-file', '-s', oid))
        if total > 32*1024*1024:
            raise ValueError('Patch snapshot too large')
        path = root/PREFIX/rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(git(repo, 'cat-file', 'blob', oid))
    data = current('v4', root)
    if data['id'] != 'v4':
        raise ValueError('Wrong patchset')
    return data


def install(repo, sha, root):
    with tempfile.TemporaryDirectory(dir=root) as directory:
        temp = Path(directory)
        data = export(repo, sha, temp)
        dest = root/PREFIX
        if dest.is_symlink() or dest.parent.is_symlink():
            raise ValueError('Unsafe destination')
        dest.rename(temp/'original')
        try:
            (temp/PREFIX).rename(dest)
        except OSError:
            (temp/'original').rename(dest)
            raise
        return data


def main(*, baseline=None):
    env = os.environ
    if (env['GITHUB_REPOSITORY'] != REPO or env['GITHUB_REF'] != 'refs/heads/main'
            or env['GITHUB_WORKFLOW_REF'] not in {
                f'{REPO}/.github/workflows/{name}.yml@refs/heads/main'
                for name in ('nightly', 'upstream-main-compatibility')}):
        raise ValueError('Only the main Nightly pipeline or its router may install patches')
    with tempfile.TemporaryDirectory() as directory:
        git(directory, 'init', '--bare', '--quiet')
        pin = env.get('PATCH_PIN', '')
        ref = 'refs/heads/development' if pin == 'resolve' else check_sha(pin)
        git(directory, 'fetch', '--quiet', '--depth=1', '--no-tags', URL, ref)
        sha = check_sha(git(directory, 'rev-parse', 'FETCH_HEAD').decode().strip())
        if pin != 'resolve' and sha != pin:
            raise ValueError('Snapshot mismatch')
        if baseline is not None:
            with tempfile.TemporaryDirectory() as scratch:
                candidate = export(directory, sha, Path(scratch))
                if baseline == candidate:
                    return False
        data = install(directory, sha, ROOT)
    env['NIGHTLY_PATCH_SHA'] = sha
    if baseline is not None:
        return True
    with open(env['GITHUB_OUTPUT'], 'a') as output:
        print('sha='+sha, file=output)
    with open(env['GITHUB_ENV'], 'a') as output:
        print('NIGHTLY_PATCH_SHA='+sha, file=output)
    with open(env['GITHUB_STEP_SUMMARY'], 'a') as output:
        print('### Nightly patch snapshot', sha, 'v4.'+str(data['revision']),
              json.dumps(data['hashes'], sort_keys=True), sep='\n\n', file=output)


if __name__ == '__main__':
    main()
