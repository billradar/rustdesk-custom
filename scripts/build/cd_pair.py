"""Optional same-run Standard/SOS builds. Share verified tools, never clients."""
import json
import os
from pathlib import Path
import shutil
import sys

from scripts.build.cd_dependencies import namespace
from scripts.ci import bfp_desktop, bfp_pool, bfp_sdk

ROOT = bfp_pool.ROOT
WORK = ROOT / '.work'
FIRST = WORK / 'prepared-input'
SECOND = WORK / 'pair-sos'


def schedule(rows, enabled):
    if not enabled:
        return rows
    result = []
    for row in rows:
        peers = [r for r in rows if (r['platform'], r['arch']) == (row['platform'], row['arch'])]
        if (row['platform'] in ('linux', 'macos') and len(peers) == 2
                and {r['variant'] for r in peers} == {'standard', 'sos'}
                and len({r['runner'] for r in peers}) == 1):
            if row['variant'] == 'standard':
                result.append(dict(row, paired=True))
        else:
            result.append(row)
    return result


def identity(tree):
    files = ['Cargo.lock', 'vcpkg.json', 'vcpkg-configuration.json']
    for folder in ('.github/workflows', '.github/patches'):
        files.extend(sorted(p.relative_to(tree).as_posix() for p in (tree/folder).rglob('*') if p.is_file()))
    return bfp_pool.hash_inputs(tree, files)


def pair(mode):
    from scripts.source.prepared_source import unpack, verify_tree
    env = os.environ
    prefix = namespace()
    platform, arch = env['PLATFORM'], env['PLATFORM_ARCH']
    if (platform not in ('windows', 'macos', 'linux') or env.get('CD_PAIR') != 'true'
            or bfp_pool.HOSTS[platform, arch] != (env['RUNNER_OS'], env['RUNNER_ARCH'])
            or env.get('CARGO_TARGET_DIR') or env.get('BUILD_FLAVOR')
            or env.get('VARIANT') != 'standard'):
        raise ValueError('untrusted release pair')
    for path in (WORK, FIRST, SECOND, ROOT/'artifacts'):
        if path.resolve() != path or path.is_symlink():
            raise ValueError('unsafe release workspace')
    sha, patch = env['UPSTREAM_EXPECTED_SHA'], env['PATCHSET']
    tree = SECOND / 'source'
    if mode == 'first':
        if platform != 'linux' and env.get('SDK_RESULT') != 'success':
            raise ValueError('pair requires verified Flutter archive; disable CD_BFP_PAIR')
        unpack(WORK/'sos-bundle', SECOND, 'sos', sha, patch)
        if identity(FIRST/'source') != identity(tree):
            raise ValueError('dependency recipes differ; use independent workers')
        (WORK/'pair-recipe.sha256').write_text(identity(tree), encoding='ascii')
        pub = WORK/'standard-pub'
    elif mode == 'second':
        verify_tree(tree, 'sos', sha, patch, env['GITHUB_SHA'], env['GITHUB_RUN_ID'])
        if identity(tree) != (WORK/'pair-recipe.sha256').read_text(encoding='ascii'):
            raise ValueError('paired recipe changed during compilation')
        expected = {'windows':Path('C:/vcpkg'), 'macos':WORK/'vcpkg',
                    'linux':Path('/opt/artifacts/vcpkg')}[platform]
        bfp_desktop.remove_native_dependencies(Path(env['VCPKG_ROOT']), expected, env['BFP_VCPKG'])
        # Standard was uploaded independently. Never include its files in the SOS upload.
        (ROOT/'artifacts').rename(WORK/'standard-artifacts')
        shutil.rmtree(FIRST)
        SECOND.rename(FIRST)
        if platform != 'linux':
            bfp_sdk.execute(dict(env, VARIANT='sos', BFP_DESKTOP_PAIR='true'),
                            bfp_sdk.worker(env), 'reset', prefix)
        pub = WORK/'sos-pub'
    else:
        raise ValueError('unexpected pair phase')
    pub.mkdir()
    bfp_desktop.write_env(env, 'PUB_CACHE', pub)


if __name__ == '__main__':
    if sys.argv[1:] == ['image']:
        from scripts.ci.bfp_linux import local_image
        namespace()
        env = os.environ
        arch = env['PLATFORM_ARCH']
        if (env.get('PLATFORM') != 'linux' or env.get('CD_PAIR') != 'true'
                or env.get('BUILD_FLAVOR') or bfp_pool.HOSTS['linux', arch] != (env['RUNNER_OS'],env['RUNNER_ARCH'])):
            raise ValueError('unexpected Linux pair')
        plan = dict(custom_sha=env['GITHUB_SHA'], upstream_sha=env['UPSTREAM_EXPECTED_SHA'],
                    arch=arch, run_id=int(env['GITHUB_RUN_ID']), run_attempt=int(env['GITHUB_RUN_ATTEMPT']),
                    mode='paired')
        local_image(WORK/'linux-recipe', plan, env['VARIANT'])
    elif sys.argv[1:] == ['matrix']:
        selected = json.loads((WORK/'target-plan.json').read_text())['selected']
        rows = [r for r in selected if r['platform'] not in ('android','windows')]
        print(json.dumps({'include':schedule(rows, os.environ['CD_PAIR']=='true')}, separators=(',', ':')))
    else:
        pair(*sys.argv[1:])
