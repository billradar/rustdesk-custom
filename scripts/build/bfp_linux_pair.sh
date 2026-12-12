#!/usr/bin/env bash
# Isolated, opt-in CI measurement: never used by ordinary or release workers.
set -euo pipefail
python3 -m scripts.ci.bfp_linux verify-worker
root=$PWD
seed=/opt/artifacts/vcpkg
[[ "$EXPECTED_VCPKG" =~ ^[0-9a-f]{40}$ && "$(git -C "$seed" rev-parse HEAD)" == "$EXPECTED_VCPKG" ]]
test -x "$seed/vcpkg"
# The setup action supplies only a pinned checkout and bootstrapped executable.
# Do not inherit its installed, buildtrees, packages, downloads or mutable caches.
[[ -z "$(git -C "$seed" status --porcelain --untracked-files=no)" ]]
if [[ $# == 0 ]]; then
  status=0
  # Separate shell processes preserve errexit even though the controller
  # captures each exit code; retain a successful variant's report on failure.
  for variant in standard sos; do
    bash "$0" "$variant" || status=1
  done
  exit "$status"
fi
[[ $# == 1 && ( "$1" == standard || "$1" == sos ) ]] || exit 1
variant=$1
export VARIANT=$variant
source scripts/validation/test_config.sh
export PREPARED_SOURCE_DIR="$root/.work/native/source"
if [[ "$variant" == sos ]]; then
  sudo rm -rf -- .work/native
  python3 scripts/source/prepared_source.py unpack --bundle .work/bfp/sos-bundle --destination .work/native --variant sos --sha "$UPSTREAM_EXPECTED_SHA" --patchset v4 --formal-validation
  python3 scripts/source/verify_source.py .work/native/source sos --automation
fi
export VCPKG_ROOT="$root/.work/bfp/$variant/artifacts/vcpkg"
test ! -e "$VCPKG_ROOT"
mkdir -p "$(dirname "$VCPKG_ROOT")"
git clone --no-hardlinks --no-checkout "$seed" "$VCPKG_ROOT"
git -C "$VCPKG_ROOT" checkout --detach "$EXPECTED_VCPKG"
cp -- "$seed/vcpkg" "$VCPKG_ROOT/vcpkg"
test "$(git -C "$VCPKG_ROOT" rev-parse HEAD)" = "$EXPECTED_VCPKG"
python3 scripts/platform/platform_adapter.py "$PREPARED_SOURCE_DIR" --platform linux --arch "$PLATFORM_ARCH" --channel ci --output ".work/bfp/$variant-profile.json"
python3 - <<'PY'
import json,os
from pathlib import Path
p=json.loads(Path('.work/bfp/'+os.environ['VARIANT']+'-profile.json').read_text())
a=json.loads(Path('.work/bfp/standard-profile.json').read_text())
assert p==a and p['vcpkg']==os.environ['EXPECTED_VCPKG'] and p['release_eligible'] is False
manifest=json.loads((Path(os.environ['PREPARED_SOURCE_DIR'])/'vcpkg.json').read_text())
assert manifest['vcpkg-configuration']['default-registry']['baseline']==p['vcpkg']
assert p['triplet'] in ('x64-linux','arm64-linux')
PY
# Fresh remains a clean control. Paired shares only ABI-keyed third-party
# archives for matching manifests; vcpkg still installs into each own tree.
export VCPKG_BINARY_SOURCES=clear
if [[ "$(python3 -c 'import json,os;print(json.loads(os.environ["BFP_PLAN"])["mode"])')" == paired ]]; then
  export VCPKG_BINARY_SOURCES="$(python3 -m scripts.ci.bfp_pool pair)"
fi
# Host tools and Docker image may be reused, but Rust/Flutter are installed
# afresh inside each ephemeral container; no variant-native output is reused.
start=$SECONDS
bash scripts/build/linux.sh
printf '%s\n' "$((SECONDS-start))" > ".work/bfp/$variant-timing.json"
python3 -m scripts.ci.native_completion .work/native/package-report.json linux "$PLATFORM_ARCH" "$VARIANT"
cp -- .work/native/package-report.json ".work/bfp/$variant-report.json"
sudo rm -rf -- .work/native ".work/bfp/$variant"
