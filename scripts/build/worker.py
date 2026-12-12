"""Common native entry point policy. No signer, uploader or publisher."""
from pathlib import Path
import re
import shutil
import sys

ARCHES = {p: {'x86_64','aarch64'} for p in ('linux','windows','macos')}
ARCHES['android'] = {'x86_64','aarch64','armv7'}


def windows_bash(env):
    """Resolve Git for Windows explicitly. System32/bash.exe starts WSL."""
    roots = []
    git = shutil.which('git.exe')
    if git:
        directory = Path(git).resolve().parent
        if directory.name.lower() in ('cmd', 'bin'):
            root = directory.parent
            if root.name.lower() in ('mingw64', 'mingw32', 'clangarm64', 'usr'):
                root = root.parent
            roots.append(root)
    for key in ('ProgramFiles', 'ProgramW6432'):
        if env.get(key):
            roots.append(Path(env[key]) / 'Git')
    for root in roots:
        shell = root / 'bin/bash.exe'
        if (root.is_absolute() and shell.is_file() and
                (root/'usr/bin/cygpath.exe').is_file() and
                shell.resolve().is_relative_to(root.resolve())):
            return str(shell)
    raise RuntimeError('TOOLCHAIN: Git for Windows bash.exe missing; refusing WSL fallback')


def commands(env):
    platform, arch, variant = env['PLATFORM'], env['PLATFORM_ARCH'], env['VARIANT']
    flavor = env.get('BUILD_FLAVOR')
    if flavor and (flavor != 'unattended-wayland' or platform != 'linux' or variant not in ('standard','sos')):
        raise ValueError('BUILD_COMPAT: forbidden build flavor')
    if (arch not in ARCHES.get(platform, ()) or variant not in ('standard','sos')
            or (platform == 'android' and variant != 'standard')):
        raise ValueError('BUILD_COMPAT: unsupported target')
    channel = env.get('BUILD_CHANNEL')
    config = env.get('BUILD_CONFIGURATION')
    if channel == 'ci':
        if (config != ('CI_PACKAGE_TEST' if platform == 'linux' else 'TEST ONLY')
                or env.get('FORMAL_VALIDATION') != 'true' or flavor
                or any(env.get(k) for k in ('GH_TOKEN','GITHUB_TOKEN','RELEASE_APP_PRIVATE_KEY'))):
            raise ValueError('BUILD_COMPAT: invalid fixture worker')
    elif (channel not in ('stable','nightly') or config != 'PRODUCTION'
          or env.get('FORMAL_VALIDATION') == 'true' or (flavor and channel != 'nightly')):
        raise ValueError('BUILD_COMPAT: invalid release worker')
    if platform != 'windows':
        return [['bash','scripts/build/'+('linux_wayland' if flavor else platform)+'.sh']]
    sha = env['UPSTREAM_EXPECTED_SHA']
    if env.get('WINDOWS_ARCH','x86_64') != arch or not re.fullmatch('[a-f0-9]{40}',sha):
        raise ValueError('BUILD_COMPAT: Windows architecture or source drift')
    result = [[windows_bash(env),f'scripts/build/{variant}.sh',sha]]
    if channel == 'ci':
        if arch == 'aarch64':
            result.append([sys.executable,'-m','scripts.build.windows_arm64_fixture','report','.work/native/source'])
        else:
            result.append([sys.executable,'-m','scripts.build.platform_ci_report','.work/native/source',
                           platform,arch,variant])
    return result


def windows_helper(env):
    from scripts.build.windows_arm64 import pe
    machine = 'ARM64' if env['PLATFORM_ARCH']=='aarch64' else 'x64'
    helper = Path('.work/topmost/WindowInjection')/machine/'Release/WindowInjection.dll'
    pe(helper, env['PLATFORM_ARCH'])
    env['RUSTDESK_TOPMOST_DLL'] = str(helper.resolve())
