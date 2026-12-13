#!/usr/bin/env bash
# The pinned Flutter action calls unzip -q -o ARCHIVE -d DIRECTORY.
set -euo pipefail
: "${RUNNER_TEMP:?}" "${GITHUB_PATH:?}"
[[ "${RUNNER_OS:-}" == Windows ]] || { echo 'Windows runner required' >&2; exit 1; }
echo "Runner OS: ${RUNNER_OS}; architecture: ${RUNNER_ARCH:-unknown}"
if ! command -v unzip >/dev/null 2>&1; then
  choco install unzip --yes --no-progress
  export PATH="/c/ProgramData/chocolatey/bin:$PATH"
  echo 'C:/ProgramData/chocolatey/bin' >> "$GITHUB_PATH"
fi
# Native Python does not inherit Git Bash's /usr/bin search path.
exe=$(type -P unzip)
[[ ! -f "$exe.exe" ]] || exe="$exe.exe"
printf 'RUSTDESK_UNZIP=%s\n' "$(cygpath -w "$exe")" >> "${GITHUB_ENV:?}"
# Exercise the exact pinned action invocation on a real archive, including
# paths containing spaces, before downloading the large Flutter SDK.
probe="$(mktemp -d)"
trap 'rm -rf -- "$probe"' EXIT
python3 -c 'import sys,zipfile; z=zipfile.ZipFile(sys.argv[1],"w"); z.writestr("flutter/bin/probe.txt","rustdesk-unzip-ok"); z.close()' "$(cygpath -w "$probe/test archive.zip")"
unzip -q -o "$probe/test archive.zip" -d "$probe/out dir"
test "$(cat "$probe/out dir/flutter/bin/probe.txt")" = rustdesk-unzip-ok
echo 'Flutter ZIP extraction preflight: PASS'
