"""Exact-source unified Linux DRM recipe, not an admission or signing policy."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from functools import lru_cache
from scripts.build import nightly_head

SOURCE = '7c980dfa24fedfc700df196adfe2d6db1912a7d8'
CI_STABLE_SOURCE = 'c8fcee54fa301850cbe22190e0c2dc38ba4f67bf'
CI_STABLE_PLATFORM_SIGNATURE = 'ec1318d8e03b9964ccaebceb09f28b73704f6e310bea2f669658116cc81ef1bb'
BUILD_SHA256 = '8915ac961a3e7501b1e8c947fe68f3eca02c26f9c4eec98150423ddba55c3559'
JOB_SHA256 = 'd9ce68999d57a53d520634e022c05716a5dacb9a8158e4cf0e2ee98189c32d35'
PLATFORM_SIGNATURE = 'e0088ad3904b46512dbee723259d39c34e8abad6da7f70bd04922119a03abc30'
PIN = '12600215d37ae66417a8dcef1e56c01ccf2933ac'
VERSION = '0.6.1'
HDR_PIN = 'd31b23421681002b4877a2f62bffbe2f915de099'


def git_text(tree, *args):
    return subprocess.check_output(['git', '-C', str(tree), *args],
                                   timeout=120, env={**os.environ, 'GIT_TERMINAL_PROMPT':'0'}).decode('utf-8')


def meson_version(text):
    """Read only the pinned project's declared numeric version, not generated output."""
    projects = re.findall(r"(?ms)^project\(\s*['\"]libdrmtap['\"]\s*,(.*?)^\s*\)", text)
    require(len(projects)==1, 'missing or ambiguous libdrmtap project declaration')
    versions = re.findall(r"\bversion\s*:\s*['\"]([0-9]+\.[0-9]+\.[0-9]+)['\"]", projects[0])
    require(len(versions)==1, 'missing or ambiguous libdrmtap version declaration')
    require(versions[0].split('.')[0]=='0', 'unsupported libdrmtap ABI major')
    return versions[0]


def checkout_version(tree, pin):
    require(git_text(tree,'rev-parse','HEAD').strip()==pin, 'dependency source drift')
    entry=git_text(tree,'ls-tree',pin,'--','meson.build').strip()
    require(re.fullmatch(r'100644 blob [a-f0-9]{40}\tmeson\.build',entry),
            'unsafe libdrmtap version source')
    committed=git_text(tree,'show',pin+':meson.build')
    path=Path(tree)/'meson.build'
    require(path.is_file() and not path.is_symlink() and path.read_bytes().decode('utf-8')==committed,
            'libdrmtap version file drift')
    return meson_version(committed)


@lru_cache(maxsize=32)
def remote_version(pin):
    # Validators do not possess a dependency checkout. Fetch only the immutable
    # commit from the fixed official repository; never trust a package's version.
    with tempfile.TemporaryDirectory(prefix='drmtap-version-') as directory:
        git_text(directory,'init','--bare','--quiet')
        git_text(directory,'fetch','--quiet','--depth=1','--no-tags',REPOSITORY,pin)
        require(git_text(directory,'rev-parse','FETCH_HEAD').strip()==pin,
                'dependency version fetch drift')
        entry=git_text(directory,'ls-tree',pin,'--','meson.build').strip()
        require(re.fullmatch(r'100644 blob [a-f0-9]{40}\tmeson\.build',entry),
                'unsafe libdrmtap version source')
        return meson_version(git_text(directory,'show',pin+':meson.build'))


def version_for(pin, checkout=None):
    require(isinstance(pin,str) and re.fullmatch('[a-f0-9]{40}',pin),
            'invalid libdrmtap version pin')
    known={PIN:VERSION,HDR_PIN:'0.6.3'}.get(pin)
    if checkout is not None:
        actual=checkout_version(checkout,pin)
        require(known is None or actual==known, 'fixed dependency version drift')
        return actual
    return known if known is not None else remote_version(pin)


def target_pin(upstream_sha):
    return HDR_PIN if upstream_sha == CI_STABLE_SOURCE else PIN


def backport_hdr(tree):
    # Only the verified Linux worker copy changes, before both host and container builds.
    path = Path(tree) / 'build.py'
    require(sha(path) == BUILD_SHA256, 'unexpected 1.5.5 build script')
    raw = path.read_bytes()
    require(raw.count(PIN.encode()) == 1, 'ambiguous 1.5.5 DRM pin')
    path.write_bytes(raw.replace(PIN.encode(), HDR_PIN.encode()))

REPOSITORY = 'https://github.com/rustdesk-org/libdrmtap'
FEATURES = 'hwcodec,flutter,unix-file-copy-paste,drm,drm-wake'
NATIVE = 'cargo build --locked --lib $JOBS --features '+FEATURES+' --release'
PACKAGING = 'python3 ./build.py --flutter --skip-cargo'
TEST_GROUPS = [
    ('', 'drm_capturer_tests'), ('', 'ipc::test'), ('', 'cursor_pos_tests'),
    ('', 'peer_abs_sample_tests'), ('', 'input_map_tests'), ('', 'drm_pacing_tests'),
    ('-p scrap ', 'hotspot_provenance_tests'), ('-p scrap ', 'hotspot_guess_tests'),
    ('-p scrap ', 'plane_rotation_tests'), ('-p scrap ', 'crtc_refresh_tests'),
    ('-p scrap ', 'drmtap_dl::tests'),
]


def require(ok, message):
    if not ok:
        raise ValueError('UNIFIED_DRM: '+message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source(tree):
    return subprocess.check_output(['git','-C',str(tree),'rev-parse','HEAD'],text=True).strip()


def enabled(upstream_sha):
    if nightly_head.unified(upstream_sha):
        return True
    if upstream_sha == CI_STABLE_SOURCE and os.environ.get('BUILD_CHANNEL') == 'ci':
        from scripts.build import formal_validation
        formal_validation.context(upstream_sha)
        return True
    if upstream_sha == CI_STABLE_SOURCE and os.environ.get('BUILD_CHANNEL','stable') == 'stable':
        from scripts.build import stable_dryrun_admission
        try:
            stable_dryrun_admission.event_context(upstream_sha)
        except ValueError:
            return False
        return True
    return upstream_sha == SOURCE


def recipe_signature(upstream_sha):
    require(enabled(upstream_sha), 'unreviewed exact packaging source')
    return CI_STABLE_PLATFORM_SIGNATURE if upstream_sha == CI_STABLE_SOURCE else PLATFORM_SIGNATURE


def dependency_pin(tree, *, optional=False):
    if not nightly_head.active():
        return PIN
    # Parse the immutable upstream declaration without importing build.py.
    text = (Path(tree)/'build.py').read_text()
    pins = re.findall(r"^LIBDRMTAP_SHA_PINNED\s*=\s*['\"]([a-f0-9]{40})['\"]\s*$", text, re.M)
    if optional and len(pins)!=1:
        return None  # Report an incompatible dependency in the Linux job.
    require(len(pins)==1, 'missing or ambiguous upstream DRM pin')
    return pins[0]


def validate_recipe(tree, profile, job):
    from scripts.platform.platform_adapter import digest
    tree = Path(tree)
    actual = source(tree)
    if not nightly_head.unified(actual):
        require(enabled(actual) and sha(tree/'build.py')==BUILD_SHA256,
                'unreviewed exact packaging source')
        require(profile['signature']==recipe_signature(actual) and
                digest(json.loads(json.dumps(job)))==JOB_SHA256,
                'unreviewed official Linux job')
    require(not os.environ.get('BUILD_FLAVOR') and
            not any(k.startswith('DRMTAP_') for k in os.environ),
            'dedicated flavor or dependency override forbidden')
    text=(tree/'build.py').read_text()
    for key,value in [('LIBDRMTAP_REPO_PINNED',REPOSITORY),('LIBDRMTAP_SHA_PINNED',dependency_pin(tree))]:
        require(re.search(r'^'+key+r' = '+re.escape(repr(value))+r'$',text,re.M),
                'dependency pin mismatch')
    return True


def adapt(script):
    commands=[line.strip() for line in script.splitlines()]
    require(commands.count(NATIVE)==1 and commands.count(PACKAGING)==1
            and script.count('check_rpm_drm "$name"')==2
            and script.count('# rpm package')==1 and script.count('# rpm suse package')==1
            and 'export DRMTAP_PREBUILT_DIR=/workspace/third_party/libdrmtap/build-pkg' in script,
            'official DRM/DEB/RPM recipe drift')
    test_script = '''FEATURES=$(python3 ./build.py --flutter --hwcodec --unix-file-copy-paste --print-features)
test "$FEATURES" = 'hwcodec,flutter,unix-file-copy-paste,drm,drm-wake'
DRM_TEST_TOTAL=0
DRM_TEST_GROUPS=0
run_drm_tests() {
  local out ran
  out=$("$@" 2>&1) || { printf '%s\\n' "$out"; return 1; }
  ran=$(printf '%s\\n' "$out" | awk '/^running [0-9]+ tests?$/ { n += $2 } END { print n+0 }')
  test "$ran" -gt 0
  DRM_TEST_TOTAL=$((DRM_TEST_TOTAL + ran))
  DRM_TEST_GROUPS=$((DRM_TEST_GROUPS + 1))
}
'''
    for package,name in TEST_GROUPS:
        test_script += f'run_drm_tests cargo test --locked {package}--lib --features drm {name}\n'
    test_script += 'run_drm_tests cargo test --locked -p clipboard --features unix-file-copy-paste\n'
    test_script += '''printf '{"groups":%s,"tests":%s}\\n' "$DRM_TEST_GROUPS" "$DRM_TEST_TOTAL" > /workspace/unified-drm-tests.json
cargo build --locked --lib $JOBS --features "$FEATURES" --release'''
    result = script.replace(NATIVE,test_script).replace(PACKAGING,
           PACKAGING+' --hwcodec --unix-file-copy-paste')
    verify_rendered_recipe(result)
    return result


def verify_rendered_recipe(recipe):
    """Enforce the unified worker contract before installing native dependencies."""
    require('--no-drm' not in recipe
            and "test \"$FEATURES\" = '"+FEATURES+"'" in recipe
            and 'cargo build --locked --lib $JOBS --features "$FEATURES" --release' in recipe
            and PACKAGING+' --hwcodec --unix-file-copy-paste' in recipe
            and 'export DRMTAP_PREBUILT_DIR=/workspace/third_party/libdrmtap/build-pkg' in recipe
            and recipe.count('check_rpm_drm "$name"')==2
            and recipe.count('run_drm_tests cargo test')==len(TEST_GROUPS)+1,
            'rendered unified DRM worker recipe mismatch')


def prepare_dependency(tree):
    from scripts.platform.platform_adapter import inspect
    tree=Path(tree).resolve()
    arch=os.environ['PLATFORM_ARCH']
    current,job=inspect(tree,'linux',arch)
    # Dependency preparation must precede the official crate-type adjustment.
    reviewed=json.loads(Path('.work/platform-profile.json').read_text())
    require(reviewed['architecture']==arch and
            reviewed['signature']==current['signature'] and
            (nightly_head.unified(source(tree)) or current['signature']==recipe_signature(source(tree))),
            'missing or changed verified platform profile')
    validate_recipe(tree,reviewed,job)
    pin=dependency_pin(tree)
    if source(tree) == CI_STABLE_SOURCE:
        backport_hdr(tree)
        pin=HDR_PIN
    spec=importlib.util.spec_from_file_location('upstream_build',tree/'build.py')
    module=importlib.util.module_from_spec(spec)
    sys.argv=['build.py']
    spec.loader.exec_module(module)
    output=Path(module.build_libdrmtap_so())
    version=version_for(pin, tree/'third_party/libdrmtap')
    require(output.name=='libdrmtap.so.'+version and output.is_file()
            and not output.is_symlink(),'unexpected built dependency')
    require(source(tree/'third_party/libdrmtap')==pin,'dependency source drift')
    module.assert_so_satisfies_the_runtime_abi_gate(str(output))
    print('Unified DRM pinned dependency and upstream ABI check: PASS')


def test_evidence(tree):
    pin=HDR_PIN if source(tree)==CI_STABLE_SOURCE else dependency_pin(tree)
    require(source(Path(tree)/'third_party/libdrmtap')==pin,'built dependency source drift')
    p=Path(tree)/'unified-drm-tests.json'
    result=json.loads(p.read_text())
    groups=len(TEST_GROUPS)+1
    require(set(result)=={'groups','tests'} and result['groups']==groups
            and type(result['tests']) is int and result['tests']>=groups,
            'missing nonzero DRM test execution evidence')
    return dict(mode='UNIFIED_DRM',libdrmtap_sha=pin,libdrmtap_version=version_for(pin, Path(tree)/'third_party/libdrmtap'),
                test_groups=groups,test_count=result['tests'])


def payload(root, arch, pin=PIN):
    from scripts.platform.platform_package import architecture
    root=Path(root)
    libs=list(root.rglob('librustdesk.so'))
    require(len(libs)==1 and not libs[0].is_symlink(),'ambiguous native library')
    binary=libs[0].read_bytes()
    architecture(binary,'linux',arch)
    require(all(m in binary for m in (b'/usr/lib/rustdesk/libdrmtap.so.0',
                                     b'enable-drm-display-wake')), 'DRM/wake absent from binary')
    directory=root/'usr/lib/rustdesk'
    real=directory/('libdrmtap.so.'+version_for(pin))
    link=directory/'libdrmtap.so.0'
    require(real.is_file() and not real.is_symlink() and link.is_symlink()
            and os.readlink(link)==real.name
            and {p.name for p in root.rglob('libdrmtap.so*')}=={real.name,link.name},
            'unexpected capture library or SONAME inventory')
    data=real.read_bytes()
    architecture(data,'linux',arch)
    require(all(m in data for m in (b'libEGL.so.1',b'eglCreateImageKHR'))
            and not any(m in data for m in (b'socketpair',b'/usr/libexec/drmtap-helper')),
            'EGL capture path absent or privileged helper present')
    return sha(real)


def validate_source_evidence(info, manifest):
    actual=manifest.get('upstream_sha')
    if nightly_head.unified(actual):
        require(info.get('upstream_sha') == actual and info.get('channel') == os.environ['BUILD_CHANNEL']
                and manifest.get('client_update_identity',{}).get('channel') == os.environ['BUILD_CHANNEL']
                and not info.get('build_flavor'), 'Nightly unified source mismatch')
        pin=manifest.get('libdrmtap_sha','')
        require(isinstance(pin,str) and re.fullmatch('[0-9a-f]{40}',pin), 'missing prepared DRM pin')
        verify_evidence(info.get('drm',{}),HDR_PIN if actual==CI_STABLE_SOURCE else pin)
        return
    if actual==CI_STABLE_SOURCE:
        from scripts.build import stable_dryrun_admission
        stable_dryrun_admission.validate_manifest(manifest,info)
    require(info.get('upstream_sha')==actual and enabled(actual)
            and manifest.get('files',{}).get('build.py')==BUILD_SHA256
            and info.get('platform_adapter_signature')==recipe_signature(actual)
            and not info.get('build_flavor'), 'unified production source mismatch')
    verify_evidence(info.get('drm',{}),target_pin(actual))


def deb_identity(package):
    fields={k:subprocess.check_output(['dpkg-deb','-f',str(package),k],text=True).strip()
            for k in ('Package','Conflicts','Replaces')}
    require(fields['Package']=='rustdesk','noncanonical unified DEB name')
    for k in ('Conflicts','Replaces'):
        require(re.search(r'(?:^|,)\s*rustdesk-unattended-wayland(?:\s|,|$)',fields[k]),
                'legacy Wayland package migration relationship missing: '+k)


def verify_evidence(d,pin=PIN):
    groups=len(TEST_GROUPS)+1
    require(d.get('mode')=='UNIFIED_DRM' and d.get('libdrmtap_sha')==pin
            and d.get('libdrmtap_version')==version_for(pin) and d.get('test_groups')==groups
            and type(d.get('test_count')) is int and d['test_count']>=groups,
            'unified DRM report evidence absent')
    require(set(d)=={'mode','libdrmtap_sha','libdrmtap_version','test_groups','test_count'},
            'unexpected unified DRM evidence fields')


def verify_report(report):
    verify_evidence(report.get('drm',{}),target_pin(report.get('upstream_sha')))
    hashes=[p.get('libdrmtap_sha256','') for p in report.get('packages',[])]
    require(len(hashes)==3 and all(re.fullmatch('[a-f0-9]{64}',h) for h in hashes)
            and all(hashes),'DEB/RPM capture library digest evidence missing')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('tree',type=Path)
    a=p.parse_args()
    prepare_dependency(a.tree)
