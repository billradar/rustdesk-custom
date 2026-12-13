#!/usr/bin/env bash
# Disposable cache for a single explicit CI pair. Never export its contents.
set -euo pipefail
[[ ${BUILD_CHANNEL:-} == ci && ${BUILD_CONFIGURATION:-} == 'TEST ONLY' &&
   ${GITHUB_EVENT_NAME:-} == workflow_dispatch && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
   ${BFP_DESKTOP_PAIR:-} == true && ${PLATFORM:-} == macos && ${RUNNER_OS:-} == macOS ]]
root="${RUNNER_TEMP:?}/paired-rust-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
case "${1:?}" in
  setup)
    [[ ${VARIANT:-} == standard && -z ${RUSTC_WRAPPER:-} ]]
    case "$RUNNER_ARCH" in
      X64) arch=x86_64; sha=398438425a0e25a40157984189fdaf2d2d0d1f3788cf06d49da2702a41e80c4b ;;
      ARM64) arch=aarch64; sha=4d5281f8760963347b29b9ca4ab1dbde99712c17329619fc9cecba1577ccc8d2 ;;
      *) exit 1 ;;
    esac
    mkdir -m 700 "$root"
    dist="sccache-v0.12.0-$arch-apple-darwin"
    curl --retry 2 --max-time 90 -fsSL "https://github.com/mozilla/sccache/releases/download/v0.12.0/$dist.tar.gz" -o "$root/tool.tar.gz"
    (cd "$root" && echo "$sha  tool.tar.gz" | shasum -a 256 -c - &&
      tar -xzf tool.tar.gz "$dist/sccache" && mv "$dist/sccache" sccache)
    export SCCACHE_DIR="$root/data" SCCACHE_CACHE_SIZE=2G SCCACHE_SERVER_PORT=43876
    "$root/sccache" --start-server
    {
      echo "SCCACHE_DIR=$SCCACHE_DIR"
      echo "SCCACHE_CACHE_SIZE=$SCCACHE_CACHE_SIZE"
      echo "SCCACHE_SERVER_PORT=$SCCACHE_SERVER_PORT"
      echo "PAIRED_WRAPPER=$root/sccache"
    } >> "$GITHUB_ENV"
    ;;
  standard|sos)
    [[ ${PAIRED_WRAPPER:-} == "$root/sccache" && ${VARIANT:-} == "$1" ]]
    if [[ $1 == sos ]]; then
      trap '"$root/sccache" --stop-server >/dev/null || true; rm -rf -- "$root"' EXIT
    fi
    stats=$("$root/sccache" --show-stats)
    {
      echo "### Rust cache · $1"
      echo '~~~'
      printf '%s\n' "$stats" | grep -E '^(Compile requests |Cache (hits|misses) \(Rust\)|Cache read errors |Non-cacheable calls )'
      echo '~~~'
    } >> "$GITHUB_STEP_SUMMARY"
    if [[ $1 == standard ]]; then "$root/sccache" --zero-stats; fi
    ;;
  *) exit 2 ;;
esac
