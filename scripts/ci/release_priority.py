"""Read-only admission before expensive fan-out. Never cancel another run."""
import json
import os
import re
import subprocess
import time


def blocks(run, repo, current):
    if (run.get('id') == current or run.get('head_branch') != 'main'
            or run.get('event') != 'workflow_dispatch' or run.get('status') != 'in_progress'
            or (run.get('head_repository') or {}).get('full_name') != repo):
        return False
    path = run.get('path', '').split('@')[0]
    if path == '.github/workflows/publish-stable.yml':
        return True
    return (path in {'.github/workflows/tag.yml', '.github/workflows/nightly.yml'}
            and bool(re.search(r' / draft / wayland=(true|false) / android-signing=(true|false)$',
                               run.get('display_title', ''))))


def active(repo, current):
    ids = []
    for page in range(1, 11):
        path = (f'repos/{repo}/actions/runs?branch=main&event=workflow_dispatch'
                f'&status=in_progress&per_page=100&page={page}')
        data = subprocess.run(['gh', 'api', path], check=True, capture_output=True,
                              text=True, timeout=20)
        rows = json.loads(data.stdout)['workflow_runs']
        ids.extend(row['id'] for row in rows if blocks(row, repo, current))
        if len(rows) < 100:
            return ids
    raise RuntimeError('Incomplete release inventory')


def wait(repo, current, limit=14400):
    deadline = time.monotonic() + limit
    errors = 0
    while True:
        try:
            ids = active(repo, current)
        except (subprocess.SubprocessError, KeyError, ValueError, OSError):
            errors += 1
            if errors >= 3:
                raise
            print('Release inventory unavailable. Retrying.', flush=True)
        else:
            errors = 0
            if not ids:
                return
            print('Waiting for release runs', ids, flush=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Release admission timed out before fan-out')
        time.sleep(min(90, remaining))


if __name__ == '__main__':
    wait(os.environ['GITHUB_REPOSITORY'], int(os.environ['GITHUB_RUN_ID']))
