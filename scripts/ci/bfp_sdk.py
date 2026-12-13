"""Optional CI-only Flutter archive pool, using the official release manifest.

Cache compressed, checksum-verified distributions, never an unpacked or patched
SDK. The official version comes from the existing reviewed platform profile.
On an unavailable cache/manifest/install, the workflow uses its original action.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen

from scripts.ci.native_scope import active_context
from scripts.ci.workflow import write_output

ORIGIN = 'https://storage.googleapis.com/flutter_infra_release/releases/'
MAX_MANIFEST = 16 * 1024 * 1024
MAX_ARCHIVE = 4 * 1024**3
HEX = re.compile(r'[0-9a-f]{64}')
OS = {'Windows': 'windows', 'macOS': 'macos', 'Linux': 'linux'}


def require(ok, message):
    if not ok:
        raise ValueError('BFP_SDK: ' + message)


def select(manifest, version, host, sdk_arch):
    require(host in OS and sdk_arch in ('x64', 'arm64')
            and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version), 'exact official SDK required')
    require(manifest.get('base_url', '').rstrip('/') == ORIGIN.rstrip('/'), 'unexpected official manifest origin')
    releases = manifest.get('releases')
    require(isinstance(releases, list), 'invalid official release inventory')
    matches = [r for r in releases if r.get('channel') == 'stable' and r.get('version', '').removeprefix('v') == version
               and r.get('dart_sdk_arch', 'x64') == sdk_arch]
    require(len(matches) == 1, 'missing or ambiguous official SDK release')
    row = matches[0]; archive = row.get('archive', ''); sha = row.get('sha256', '')
    # Fixed official origin and canonical relative paths; no redirected URL from
    # the manifest or the cache is used as an executable command.
    path = PurePosixPath(archive)
    require(re.fullmatch(r'[A-Za-z0-9_./-]+', archive) and str(path) == archive
            and len(path.parts) == 3 and path.parts[:2] == ('stable', OS[host])
            and path.name.startswith('flutter_') and path.name.endswith(('.zip', '.tar.xz', '.tar.gz'))
            and HEX.fullmatch(sha), 'invalid official SDK archive identity')
    return dict(schema='bfp-flutter-archive-v1', version=version, host=host, sdk_arch=sdk_arch,
                archive=archive, sha256=sha)


def read_manifest(host):
    with urlopen(ORIGIN+'releases_'+OS[host]+'.json', timeout=45) as response:
        data = response.read(MAX_MANIFEST+1)
    require(0<len(data)<=MAX_MANIFEST, 'invalid manifest size')
    return json.loads(data)


def file_sha(path):
    if not path.is_file() or path.is_symlink() or not 0<path.stat().st_size<=MAX_ARCHIVE:
        return None
    h=hashlib.sha256()
    with path.open('rb') as stream:
        while chunk:=stream.read(1024*1024):h.update(chunk)
    return h.hexdigest()


def ensure_archive(identity, archive, *, opener=urlopen):
    if file_sha(archive)==identity['sha256']:
        return True
    # A corrupt cache is never extracted. Use an atomic verified replacement.
    require(not archive.is_symlink(), 'unsafe archive path')
    temp=archive.with_suffix(archive.suffix+'.part')
    require(not temp.exists() and not temp.is_symlink(), 'stale download temporary file')
    try:
        for attempt in range(3):
            try:
                with opener(ORIGIN+identity['archive'],timeout=90) as response, temp.open('xb') as out:
                    count=0; h=hashlib.sha256()
                    while chunk:=response.read(1024*1024):
                        count+=len(chunk)
                        require(count<=MAX_ARCHIVE,'SDK archive size limit exceeded')
                        h.update(chunk);out.write(chunk)
                require(count>0 and h.hexdigest()==identity['sha256'],'official SDK checksum mismatch')
                os.replace(temp,archive)
                return False
            except (OSError,ValueError):
                temp.unlink(missing_ok=True)
                if attempt==2:raise
                time.sleep(2**attempt)
    finally:
        temp.unlink(missing_ok=True)


def workspace(env):
    temp=Path(env['RUNNER_TEMP']).resolve()
    root=temp/'bfp-flutter-archive'
    require(root.resolve()==root and not root.is_symlink(), 'unsafe SDK workspace')
    return root


def context(env):
    require(active_context() and env.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and env.get('PLATFORM') in ('windows','macos','android')
            and not any(env.get(k) for k in ('GH_TOKEN','GITHUB_TOKEN','RELEASE_APP_PRIVATE_KEY')),
            'isolated CI-only hosted SDK pool required')
    return worker(env)


def worker(env):
    host=env['RUNNER_OS']; host_arch=env['RUNNER_ARCH']
    # The existing Windows ARM64 workflow deliberately installs an x64 SDK,
    # then applies its independently checked native Dart/engine transformation.
    arch='x64' if host=='Windows' or host_arch=='X64' else 'arm64'
    from scripts.ci.bfp_pool import HOSTS
    require(HOSTS.get((env['PLATFORM'],env['PLATFORM_ARCH']))==(host,host_arch), 'unexpected SDK worker architecture')
    return host,arch


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=('plan','install','reset'));a=p.parse_args()
    execute(os.environ, context(os.environ), a.mode, 'bfp-ci-')


def execute(env, target, mode, prefix):
    host,arch=target
    root=workspace(env)
    version=env['BFP_FLUTTER_VERSION']
    if mode=='plan':
        identity=select(read_manifest(host),version,host,arch)
        root.mkdir(parents=True,exist_ok=False)
        (root/'downloads').mkdir()
        (root/'identity.json').write_text(json.dumps(identity,sort_keys=True))
        archive=root/'downloads'/PurePosixPath(identity['archive']).name
        write_output('path',str(archive));write_output('key',f"{prefix}flutter-archive-v1-{host}-{arch}-{identity['sha256']}")
        return
    identity=json.loads((root/'identity.json').read_text())
    require(identity==select(dict(base_url=ORIGIN,releases=[dict(channel='stable',version=version,dart_sdk_arch=arch,archive=identity['archive'],sha256=identity['sha256'])]),version,host,arch),'SDK plan drift')
    archive=root/'downloads'/PurePosixPath(identity['archive']).name
    require(archive.parent.resolve()==root/'downloads','unsafe SDK cache directory')
    started=time.monotonic()
    reused=ensure_archive(identity,archive)
    sdk=root/'sdk'
    if mode=='reset':
        require(env.get('BFP_DESKTOP_PAIR')=='true' and env.get('VARIANT')=='sos'
                and sdk.resolve()==sdk and not sdk.is_symlink()
                and Path(env['FLUTTER_ROOT']).resolve()==sdk/'flutter', 'only reset this paired job SDK')
        shutil.rmtree(sdk)
    sdk.mkdir(exist_ok=False)
    # Only archives matching the official digest may be extracted. The clean
    # extraction is private to this worker; SDK patches never reach the cache.
    if archive.suffix != '.zip':
        command=['tar','-xf',str(archive),'-C',str(sdk)]
    elif host == 'Windows':
        # Git Bash's unzip is not on the native Python worker's PATH.
        command=[sys.executable,'-I','-m','zipfile','-e',str(archive),str(sdk)]
    else:
        command=['unzip','-q',str(archive),'-d',str(sdk)]
    subprocess.run(command,check=True,timeout=900)
    flutter=sdk/'flutter';require((flutter/'bin/flutter').is_file(),'SDK extraction incomplete')
    pub=Path(env['PUB_CACHE']) if env.get('PUB_CACHE') else (Path(env['LOCALAPPDATA'])/'Pub/Cache' if host=='Windows' else Path.home()/'.pub-cache')
    with open(env['GITHUB_ENV'],'a',encoding='utf-8') as out:
        out.write(f'FLUTTER_ROOT={flutter}\nPUB_CACHE={pub}\n')
    with open(env['GITHUB_PATH'],'a',encoding='utf-8') as out:
        for path in (flutter/'bin',flutter/'bin/cache/dart-sdk/bin',pub/'bin'):
            out.write(str(path)+'\n')
    write_output('archive_reused','true' if reused else 'false')
    write_output('setup_seconds',str(round(time.monotonic()-started,3)))
    print('BFP Flutter official archive '+('reused' if reused else 'downloaded')+'; private extraction verified')


if __name__=='__main__':main()
