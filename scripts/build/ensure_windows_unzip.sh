#!/usr/bin/env bash
# The pinned Flutter action calls unzip -q -o ARCHIVE -d DIRECTORY.
# Prefer the runner's unzip. If absent, use the Windows inbox ZIP-capable tar
# with a narrowly scoped shim, never download another executable.
set -euo pipefail
: "${RUNNER_TEMP:?}" "${GITHUB_PATH:?}"
[[ "${RUNNER_OS:-}" == Windows ]] || { echo 'Windows runner required' >&2; exit 1; }
echo "Runner OS: ${RUNNER_OS}; architecture: ${RUNNER_ARCH:-unknown}"
if command -v unzip >/dev/null 2>&1; then
  echo "Existing unzip: $(command -v unzip)"
else
  echo 'unzip missing from Bash PATH; checking Windows inbox tar.exe'
  tar_exe="$(cygpath -u "${WINDIR:?}")/System32/tar.exe"
  test -x "$tar_exe"
  "$tar_exe" --version
  shim_dir="$(cygpath -u "$RUNNER_TEMP")/rustdesk-flutter-unzip"
  mkdir -p "$shim_dir"
  cat > "$shim_dir/unzip" <<'SHIM'
#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 5 || "$1" != -q || "$2" != -o || "$4" != -d ]]; then
  echo 'Unsupported unzip invocation; review the pinned Flutter action' >&2
  exit 2
fi
tar_exe="$(cygpath -u "${WINDIR:?}")/System32/tar.exe"
test -f "$3"
mkdir -p "$5"
MSYS2_ARG_CONV_EXCL='*' exec "$tar_exe" -xf "$(cygpath -w "$3")" -C "$(cygpath -w "$5")"
SHIM
  chmod +x "$shim_dir/unzip"
  export PATH="$shim_dir:$PATH"
  printf '%s\n' "$(cygpath -w "$shim_dir")" >> "$GITHUB_PATH"
  echo "Using inbox tar-based unzip shim: $(command -v unzip)"
fi
# Exercise the exact pinned action invocation on a real archive, including
# paths containing spaces, before downloading the large Flutter SDK.
probe="$(mktemp -d)"
trap 'rm -rf -- "$probe"' EXIT
python3 -c 'import sys,zipfile; z=zipfile.ZipFile(sys.argv[1],"w"); z.writestr("flutter/bin/probe.txt","rustdesk-unzip-ok"); z.close()' "$(cygpath -w "$probe/test archive.zip")"
unzip -q -o "$probe/test archive.zip" -d "$probe/out dir"
test "$(cat "$probe/out dir/flutter/bin/probe.txt")" = rustdesk-unzip-ok
echo 'Flutter ZIP extraction preflight: PASS'
