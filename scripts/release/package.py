#!/usr/bin/env python3
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.release.naming import windows_installer_name

WINDOWS_ARCH = os.environ.get('WINDOWS_ARCH', 'x86_64')
if WINDOWS_ARCH not in ('x86_64', 'aarch64'): raise ValueError('Invalid Windows architecture')
EXPECTED_SHA = os.environ.get('UPSTREAM_EXPECTED_SHA')
BRIDGE_FILES = [
    'src/bridge_generated.rs', 'src/bridge_generated.io.rs',
    'flutter/lib/generated_bridge.dart', 'flutter/lib/generated_bridge.freezed.dart',
    'flutter/macos/Runner/bridge_generated.h', 'flutter/ios/Runner/bridge_generated.h',
]

def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()

def patch_hash(root, folder):
    from scripts.upstream.patchsets import patch_hash as digest
    return digest(folder)


def build_windows_installers(tree, release, packages, version):
    """Build the same user-facing Windows EXE/MSI installers used by upstream."""
    packages.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.setdefault('PYTHONUNBUFFERED', '1')

    # Upstream's self-extracted installer is generated from the complete Release
    # directory. Keep the internal unpacked bundle for audit, but publish only the
    # generated installer executable.
    manifest = tree / 'res/manifest.xml'
    if manifest.is_file():
        lines = manifest.read_text().splitlines(keepends=True)
        manifest.write_text(''.join(line for line in lines if 'dpiAware' not in line))
    portable_root = tree / 'libs/portable'
    requirements = portable_root / 'requirements.txt'
    generate = portable_root / 'generate.py'
    if not requirements.is_file() or not generate.is_file():
        raise ValueError('Windows portable packer sources are incomplete')
    # Invoke the pinned portable packer directly with the workflow Python
    # instead of spawning Git Bash. This keeps Python/Cargo on the native
    # Windows toolchain and avoids depending on an unrelated POSIX/WSL shell.
    subprocess.run(
        [sys.executable, '-m', 'pip', 'install', '-r', str(requirements)],
        cwd=portable_root, check=True, env=env,
    )
    subprocess.run(
        [
            sys.executable, str(generate),
            '-f', str(release),
            '-o', str(portable_root),
            '-e', str(release / 'rustdesk.exe'),
        ],
        cwd=portable_root, check=True, env=env,
    )
    packed = tree / 'target/release/rustdesk-portable-packer.exe'
    if not packed.is_file() or packed.stat().st_size == 0:
        raise ValueError('Windows self-extracted EXE was not generated')
    exe = packages / windows_installer_name(version, os.environ.get('BUILD_VARIANT', 'standard'), 'exe', WINDOWS_ARCH)
    shutil.copy2(packed, exe)

    # Upstream builds the MSI from res/msi using the reviewed WiX project.
    # setup-msbuild is installed by the calling workflow before this script runs.
    msi_root = tree / 'res/msi'
    from scripts.source.branding import msi_arguments
    subprocess.run(
        [sys.executable, 'preprocess.py', '--arp', '-d', str(release), *msi_arguments(tree)],
        cwd=msi_root, check=True, env=env,
    )
    subprocess.run(
        ['nuget', 'restore', 'msi.sln'],
        cwd=msi_root, check=True, env=env,
    )
    subprocess.run(
        [
            'msbuild', 'msi.sln',
            '-p:Configuration=Release',
            '-p:Platform='+('ARM64' if WINDOWS_ARCH=='aarch64' else 'x64'),
            '/p:TargetVersion=Windows10',
        ],
        cwd=msi_root, check=True, env=env,
    )
    candidates = sorted((tree / 'res/msi/Package/bin').glob('*/Release/en-us/Package.msi'))
    if len(candidates)!=1:
        raise ValueError('Windows MSI was not generated')
    msi = candidates[0]
    if msi.stat().st_size == 0:
        raise ValueError('Generated Windows MSI is empty')
    msi_out = packages / windows_installer_name(version, os.environ.get('BUILD_VARIANT', 'standard'), 'msi', WINDOWS_ARCH)
    if WINDOWS_ARCH=='aarch64':
        # PowerShell treats arguments after a string passed to -Command as part
        # of the command text; they are not reliably bound to $args. Pass the
        # MSI path through the child environment instead.
        env['RUSTDESK_MSI_PATH'] = str(msi.resolve())
        script = "$ErrorActionPreference='Stop'; $i=New-Object -ComObject WindowsInstaller.Installer; $d=$i.OpenDatabase($env:RUSTDESK_MSI_PATH,0); if (-not $d) { throw 'Unable to open generated MSI' }; $t=$d.SummaryInformation(0).Property(7); if ($t -notmatch '^Arm64;') { throw 'MSI template is not ARM64' }"
        subprocess.run(['powershell.exe','-NoProfile','-Command',script],check=True,env=env)
    shutil.copy2(msi, msi_out)
    return exe, msi_out

command, tree, *args = sys.argv[1:]
tree = Path(tree)
if command == 'restore-bridge':
    bridge = Path(args[0])
    info = json.loads((bridge / 'bridge-info.json').read_text())
    if info['upstream_sha'] != git(tree, 'rev-parse', 'HEAD') or (EXPECTED_SHA and info['upstream_sha'] != EXPECTED_SHA):
        raise SystemExit('Bridge/source upstream SHA mismatch')
    for name in BRIDGE_FILES:
        src = bridge / name
        if hashlib.sha256(src.read_bytes()).hexdigest() != info['files'][name]:
            raise SystemExit(f'Bridge hash mismatch: {name}')
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, tree / name)
elif command == 'bridge-info':
    info = {'upstream_sha': git(tree, 'rev-parse', 'HEAD'), 'files': {}}
    if EXPECTED_SHA and info['upstream_sha'] != EXPECTED_SHA:
        raise SystemExit('Unsupported bridge upstream SHA')
    for name in BRIDGE_FILES:
        info['files'][name] = hashlib.sha256((tree / name).read_bytes()).hexdigest()
    (tree / 'bridge-info.json').write_text(json.dumps(info, indent=2) + '\n')
elif command == 'package':
    variant, ref, output, root = args
    if variant not in ('standard', 'sos'):
        raise SystemExit('Invalid variant')
    output, root = Path(output), Path(root)
    release = tree / ('flutter/build/windows/'+('arm64' if WINDOWS_ARCH=='aarch64' else 'x64')+'/runner/Release')
    for name in ['rustdesk.exe', 'librustdesk.dll', 'flutter_windows.dll', 'dylib_virtual_display.dll']:
        if not (release / name).is_file() or (release / name).stat().st_size == 0:
            raise SystemExit(f'Missing compiled output: {name}')
    if not (release / 'data/flutter_assets').is_dir():
        raise SystemExit('Missing Flutter assets')
    library = (release / 'librustdesk.dll').read_bytes()
    # Test binaries must carry the compile-time inputs, rather than merely having env vars.
    # Never print the values, password digest, or any part of the executable.
    for name in ['RUSTDESK_ID_SERVER', 'RUSTDESK_API_SERVER', 'RUSTDESK_KEY']:
        value = os.environ.get(name, '').encode()
        if not value or value not in library:
            raise SystemExit(f'Compiled configuration not found: {name} (value withheld)')
    relay = os.environ.get('RUSTDESK_RELAY_SERVER', '').encode()
    if relay and relay not in library:
        raise SystemExit('Compiled relay configuration not found (value withheld)')
    # Do not assume optimized short strings survive as contiguous DLL bytes.
    # Query the built DLL's existing configuration API instead.
    native_library = tree / 'target/release/librustdesk.dll'
    if not native_library.is_file() or native_library.read_bytes() != library:
        raise SystemExit('Packaged DLL differs from the freshly built Rust DLL')
    configuration = os.environ.get('BUILD_CONFIGURATION', 'TEST ONLY')
    if configuration == 'PRODUCTION':
        from scripts.signing.production_config import compiled
        compiled(release / 'librustdesk.dll')
    else:
        from scripts.validation.native_config_probe import verify
        verify(release / 'librustdesk.dll')
    print('Compiled configuration presence: PASS (values withheld)')
    topmost = Path(os.environ['RUSTDESK_TOPMOST_DLL'])
    if not topmost.is_file():
        raise SystemExit('Missing WindowInjection.dll')
    shutil.copy2(topmost, release / 'WindowInjection.dll')
    version = (os.environ.get('ARTIFACT_IDENTITY') or os.environ.get('UPSTREAM_TAG') or 'source-' + git(tree, 'rev-parse', 'HEAD')[:12]).lstrip('v')
    import re
    from scripts.upstream.patchsets import valid_version
    nightly_version = (os.environ.get('BUILD_CHANNEL') == 'nightly' and len(version) <= 81
                       and valid_version(version, 'nightly'))
    if not nightly_version and not re.fullmatch(r'[0-9A-Za-z][0-9A-Za-z.-]{0,80}', version):
        raise SystemExit('Invalid artifact version')
    suffix = '' if configuration == 'PRODUCTION' else '-test'
    os.environ['BUILD_VARIANT'] = variant
    folder = output / f'rustdesk-{version}-{variant}{suffix}-windows-{WINDOWS_ARCH}'
    if folder.exists():
        raise SystemExit('Artifact destination already exists; never overwrite it')
    sha = git(tree, 'rev-parse', 'HEAD')
    if EXPECTED_SHA and sha != EXPECTED_SHA:
        raise SystemExit('Unexpected artifact upstream SHA')
    from scripts.build.windows_printer import stage as stage_printer
    printer_driver = stage_printer(release, WINDOWS_ARCH)
    folder.mkdir(parents=True)
    shutil.copytree(release, folder / 'rustdesk')
    build_windows_installers(tree, release, folder / 'packages', version)
    # Keep the unpacked bundle and provenance internally; Release/Draft publication
    # selects only the generated Windows installers from packages/.
    info = {
        'printer_driver': printer_driver,
        'variant': variant,
        'patchset': os.environ.get('PATCHSET', 'v1'),
        'upstream_repository': 'rustdesk/rustdesk',
        'upstream_ref': ref,
        'upstream_sha': sha,
        'upstream_tag': os.environ.get('UPSTREAM_TAG'),
        'patch_revision': os.environ.get('PATCH_REVISION', '1'),
        'upstream_version': os.environ.get('UPSTREAM_VERSION', version),
        'channel': os.environ.get('BUILD_CHANNEL', 'stable'),
        'hbb_common_sha': git(tree / 'libs/hbb_common', 'rev-parse', 'HEAD'),
        'custom_repository': os.environ.get('GITHUB_REPOSITORY', 'billradar/rustdesk-custom'),
        'architecture': WINDOWS_ARCH,
        'configuration_validation': 'PASS',
        'password_configuration_validation': 'PASS',
        'password_validation_method': 'built-dll-native-bridge',
        'custom_repository_sha': git(root, 'rev-parse', 'HEAD'),
        'common_patch_hash': patch_hash(root, 'common'),
        'sos_patch_hash': patch_hash(root, 'sos') if variant == 'sos' else None,
        'build_time': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'workflow_run': os.environ.get('GITHUB_RUN_ID'),
        'platform': 'windows-'+WINDOWS_ARCH,
        'signed': False,
        'configuration': configuration,
        'runtime_ui_validation': 'SKIPPED BY USER',
        'real_remote_session_validation': 'NOT TESTED',
    }
    if (tree / 'source-manifest.json').exists():
        manifest = json.loads((tree / 'source-manifest.json').read_text())
        info.update(prepare_run=manifest['prepare_workflow_run'], build_run=os.environ.get('GITHUB_RUN_ID'),
                    prepared_source_manifest_hash=hashlib.sha256((tree / 'source-manifest.json').read_bytes()).hexdigest(),
                    build_adapter_signature=manifest['build_adapter_signature'])
        from scripts.build.build_adapter import check
        if 'formal_validation' in manifest:
            from scripts.build.formal_validation import build_profile, worker_identity
            if configuration!='TEST ONLY' or os.environ.get('BUILD_CHANNEL')!='ci':
                raise ValueError('Formal source cannot enter production Windows packaging')
            if WINDOWS_ARCH=='aarch64':
                from scripts.build.windows_arm64_fixture import context
                context(tree, variant)
            info['formal_source_evidence']=worker_identity(tree,variant)
            profile=build_profile(tree,sha)
            if profile['signature']!=manifest['build_adapter_signature']:
                raise ValueError('Formal Windows build adapter signature mismatch')
        else:
            if info['channel']=='nightly':
                if manifest.get('client_update_identity',{}).get('channel')!='nightly':
                    raise ValueError('Windows Nightly package source channel mismatch')
                profile=check(tree,channel='nightly')
                if profile['signature']!=manifest['build_adapter_signature']:
                    raise ValueError('Windows Nightly build adapter signature mismatch')
            else:
                profile=check(tree)
                from scripts.build import stable_dryrun_admission as admission
                from scripts.build import nightly_head
                if sha==admission.SOURCE and not nightly_head.active(sha):
                    admission.validate_manifest(manifest,info)
                    if profile['signature']!=manifest['build_adapter_signature']:
                        raise ValueError('Stable dry-run Windows adapter signature mismatch')
        if WINDOWS_ARCH=='aarch64':
            if 'formal_validation' in manifest:
                from scripts.build.windows_arm64_fixture import verify, RECEIPT
                profile=verify(tree)
                shutil.copy2(tree/RECEIPT,folder/RECEIPT)
            else:
                from scripts.build.windows_arm64 import verify_transform
                profile=verify_transform(tree)
                shutil.copy2(tree/'windows-arm64-transform.json',folder/'windows-arm64-transform.json')
        engine = os.environ.get('ENGINE_LIBRARY_SHA256' if WINDOWS_ARCH=='aarch64' else 'ENGINE_ARCHIVE_SHA256', '')
        if not re.fullmatch('[0-9a-f]{64}', engine):
            raise SystemExit('Official engine download identity missing')
        info['engine_library_sha256' if WINDOWS_ARCH=='aarch64' else 'engine_archive_sha256'] = engine
        if WINDOWS_ARCH=='aarch64' and engine!=hashlib.sha256((release/'flutter_windows.dll').read_bytes()).hexdigest():
            raise ValueError('Packaged native engine differs from precached engine')
        info['build_toolchain'] = {k: profile[k] for k in ('rust', 'flutter', 'llvm', 'vcpkg', 'helper_commit', 'bridge_rust', 'bridge_flutter', 'frb', 'cargo_expand')}
        shutil.copy2(tree / 'source-manifest.json', folder / 'source-manifest.json')
    if configuration == 'PRODUCTION':
        from scripts.signing.production_config import server_fingerprint
        info['server_config_fingerprint'] = server_fingerprint()
    info.update(prepared_source_identity=info.get('prepared_source_manifest_hash'),
                platform_patch_hash=None, runner=os.environ.get('RUNNER_OS'),
                runner_arch=os.environ.get('RUNNER_ARCH'), runner_image=os.environ.get('ImageOS'),
                build_job=os.environ.get('GITHUB_JOB'), package_type='portable-flutter-bundle',
                signed_status='NOT ENABLED')
    (folder / 'build-info.json').write_text(json.dumps(info, indent=2) + '\n')
    shutil.copy2(root / 'patchsets' / os.environ.get('PATCHSET', 'v1') / 'patchset.json', folder / 'patchset.json')
    # Preserve corresponding patch source and the AGPL licence with the test bundle.
    if (tree / 'custom-source.sbom.json').exists():
        shutil.copy2(tree / 'custom-source.sbom.json', folder / 'custom-source.sbom.json')
    shutil.copy2(tree / 'LICENCE', folder / 'LICENCE')
    shutil.copy2(root / 'README.md', folder / 'SOURCE-README.md')
    shutil.copytree(root / 'patchsets' / os.environ.get('PATCHSET', 'v1') / 'common', folder / 'patches/common')
    if variant == 'sos':
        shutil.copytree(root / 'patchsets' / os.environ.get('PATCHSET', 'v1') / 'sos', folder / 'patches/sos')
    entries = []
    for file in sorted(folder.rglob('*')):
        if file.is_file():
            entries.append(hashlib.sha256(file.read_bytes()).hexdigest() + '  ' + file.relative_to(folder).as_posix())
    (folder / 'SHA256SUMS').write_text('\n'.join(entries) + '\n')
    subprocess.run([sys.executable, str(root / 'scripts/release/github.py'), 'validate', str(folder)], check=True)
    print(f'Test artifact ready: {folder.name}')
else:
    raise SystemExit('Unknown command')
