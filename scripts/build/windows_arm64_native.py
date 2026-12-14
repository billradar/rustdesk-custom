"""Exact-source Windows ARM64 native build command contract, shared across channels.

This module does not select or admit a source. Callers must verify their own
channel-specific receipts before and after invoking it.
"""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys


def require(ok, message):
    if not ok:
        raise ValueError('WINDOWS_ARM64_NATIVE: '+message)


def sha(path):
    path=Path(path)
    require(path.is_file() and not path.is_symlink(), 'missing or unsafe input: '+path.name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_after(tree, expected, stage):
    changed=[n for n,h in expected.items() if sha(Path(tree)/n)!=h]
    require(not changed, stage+' source drift: '+', '.join(changed))


def locked_flutter_command(command):
    # The dedicated worker already ran pub get --enforce-lockfile.
    # Do not let the official build's implicit second pub get rewrite inputs.
    if command == 'flutter build windows --release':
        return command+' --no-pub'
    return command


# These are the three native stages of the exact pinned upstream build.py.
# In particular the virtual-display crate has its own Cargo command and cwd.
NATIVE_STAGES = (
    ('libs/virtual_display/dylib','cargo build --locked --release','virtual display Cargo'),
    ('.','cargo build --locked --features hwcodec,flutter --lib --release','main Cargo'),
    ('flutter','flutter build windows --release','Flutter'),
)


def checked_native_command(tree, expected, seen, command, original):
    if not command.startswith(('cargo build ', 'flutter build ')):
        return original(command)
    require(len(seen)<len(NATIVE_STAGES), 'extra native build command: '+command)
    relative, wanted, stage=NATIVE_STAGES[len(seen)]
    require(command==wanted and Path.cwd().resolve()==(Path(tree)/relative).resolve(),
            'unexpected '+stage+' command or directory: '+command)
    verify_after(tree,expected,'before '+stage)
    original(locked_flutter_command(command))
    verify_after(tree,expected,'after '+stage)
    seen.append(stage)


def build(tree, manifest, expected, *, live_recipe=False):
    """Run exact reviewed commands; live callers must verify their source/profile first.

    Fixed-source recipes still require the pinned normalized build.py hash.
    Live recipes require the prepared-source digest and the same command contract.
    """
    tree=Path(tree).resolve()
    from scripts.platform.unified_drm import BUILD_SHA256
    raw=(tree/'build.py').read_bytes()
    require(sha(tree/'build.py')==manifest['files'].get('build.py')
            and (live_recipe or hashlib.sha256(raw.replace(b'\r\n',b'\n')).hexdigest()==BUILD_SHA256),
            'unreviewed upstream build script')
    cwd=Path.cwd()
    argv=sys.argv[:]
    seen=[]
    try:
        os.chdir(tree)
        spec=importlib.util.spec_from_file_location('upstream_windows_build',tree/'build.py')
        module=importlib.util.module_from_spec(spec)
        sys.argv=['build.py','--portable','--flutter','--skip-portable-pack','--hwcodec']
        spec.loader.exec_module(module)
        original=module.system2
        def checked(command):
            return checked_native_command(tree,expected,seen,command,original)
        module.system2=checked
        module.main()
        require(seen==[stage for _,_,stage in NATIVE_STAGES],
                'incomplete reviewed Windows native build sequence')
    finally:
        os.chdir(cwd)
        sys.argv=argv
