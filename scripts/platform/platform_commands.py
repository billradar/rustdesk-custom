#!/usr/bin/env python3
"""Execute named commands only after reviewing the exact upstream job signature."""
import os,shutil,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from scripts.build.formal_validation import CANDIDATE_VERSIONS
from scripts.platform.platform_adapter import check,render
root,platform,arch,phase=sys.argv[1:];root=Path(root).resolve();profile,job=check(root,platform,arch)
names={('macos','setup'):['Install build runtime','Install NASM','Patch flutter','Workaround for flutter issue'],('macos','build'):['Build rustdesk'],('android','deps'):['Install vcpkg dependencies'],('android','native'):['Build rustdesk lib'],('android','package'):['Build rustdesk']}
selected=names[(platform,phase)]
if platform=='android' and phase=='deps' and any(s.get('name')=='Check JNI natives are in ffi.FFI' for s in job['steps']):
 selected=['Check JNI natives are in ffi.FFI']+selected
if platform=='macos' and arch=='aarch64' and phase=='setup' and profile.get('macos_flutter344'):
 selected=[n for n in selected if n!='Patch flutter']
 selected.insert(0,'Keep CocoaPods for Flutter 3.44 (arm64)')
for name in selected:
 s=next(s for s in job['steps'] if s.get('name')==name)
 script=render(s['run'],profile).replace('/workspace',str(root))
 if platform=='macos' and name=='Install NASM':
  from scripts.build.nasm_download import resilient
  script=resilient(script)
 if platform=='macos' and name=='Install build runtime':
  from scripts.build.macos_intel_runtime import applies, validate_recipe, xcode_recipe
  if applies(os.environ,arch):
   validate_recipe(script)
   if os.environ.get('BFP_MACOS_INTEL_RUNTIME')!='1':
    raise ValueError('BFP_INTEL_RUNTIME: required host preflight missing')
   continue  # Only the reviewed runtime installation is replaced.
  script=xcode_recipe(script)
 if platform=='macos':
  # Official GNU sed spelling cannot be used with BSD sed on hosted macOS.
  script=script.replace('sed -i -e','sed -i \'\' -e')
 if platform=='android' and phase=='package':
  # Retry only the APK build, keeping the reviewed recipe's source setup and package moves once.
  bash_wrapper = """
flutter() {
 if [[ "${1:-} ${2:-}" == 'build apk' ]]; then
  python3 "$RUSTDESK_MAVEN_FALLBACK_SCRIPT" gradle "$(type -P flutter)" "$@"
 else
  command flutter "$@"
 fi
}
"""
  script_path=Path(__file__).resolve().parents[1]/'build/maven_fallback.py'
  args=['bash','-euo','pipefail','-c','RUSTDESK_MAVEN_FALLBACK_SCRIPT="$1"\n'+bash_wrapper+script,'android-package',str(script_path)]
 else:
  args=['bash','-euo','pipefail','-c',script]
 from scripts.build.macos_intel_runtime import applies as intel_runtime
 if (platform,arch,phase)==('macos','x86_64','build') and os.environ.get('BUILD_CHANNEL')=='ci' and intel_runtime(os.environ,arch):
  from scripts.build.intel_flutter import build
  build(root,args)
 elif (platform,arch,phase)==('macos','aarch64','build') and (profile.get('nightly_head') or profile.get('candidate_source_sha') in CANDIDATE_VERSIONS):
  # Resolve the reviewed Flutter 3.44 lock once. The implicit pub get in
  # flutter build can rewrite the lockfile covered by the Mac receipt.
  flutter=shutil.which('flutter')
  if flutter is None:
   raise ValueError('Flutter executable required for the locked Mac ARM64 build')
  lock=root/'flutter/pubspec.lock'
  expected_lock=lock.read_bytes()
  subprocess.run([flutter,'pub','get','--enforce-lockfile'],cwd=root/'flutter',check=True)
  if lock.read_bytes()!=expected_lock:
   raise ValueError('Locked Flutter resolution changed flutter/pubspec.lock')
  with TemporaryDirectory(prefix='rustdesk-locked-flutter-') as directory:
   wrapper=Path(directory)/'flutter'
   wrapper.write_text("""#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-} ${2:-}" == 'build macos' ]]; then
  shift 2
  exec "$RUSTDESK_LOCKED_FLUTTER" build macos --no-pub "$@"
fi
exec "$RUSTDESK_LOCKED_FLUTTER" "$@"
""")
   wrapper.chmod(0o755)
   env=dict(os.environ,PATH=directory+os.pathsep+os.environ['PATH'],RUSTDESK_LOCKED_FLUTTER=flutter)
   subprocess.run(args,cwd=root,env=env,check=True)
  if lock.read_bytes()!=expected_lock:
   raise ValueError('Locked Flutter build changed flutter/pubspec.lock')
 else:
  subprocess.run(args,cwd=root,check=True)
