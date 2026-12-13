#!/usr/bin/env bash
set -euo pipefail
variant=${1:?Variant required}
ref=${2:?Upstream ref required}
[[ "$variant" == standard || "$variant" == sos ]] || exit 1
[[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]] || { echo 'Windows Git Bash is required.' >&2; exit 1; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
configuration=${BUILD_CONFIGURATION:-PRODUCTION}
if [[ "${BUILD_CHANNEL:-stable}" == ci ]]; then
    [[ "$configuration" == "TEST ONLY" && "${PLATFORM:-}" == windows && "$variant" == "${VARIANT:-}" ]] || exit 1
    if [[ "${PLATFORM_ARCH:-}" == aarch64 ]]; then
        source "$root/scripts/validation/test_config.sh"
        python3 -m scripts.build.windows_arm64_fixture profile "$PREPARED_SOURCE_DIR"
    else
        [[ "${PLATFORM_ARCH:-}" == x86_64 ]] || exit 1
        source "$root/scripts/build/platform_ci_guard.sh"
    fi
else
    [[ "$configuration" != "TEST ONLY" || "${BUILD_CHANNEL:-stable}" != ci ]] || exit 1
fi
python3 "$root/scripts/source/verify_source.py" --config-only
mkdir -p "$root/.work" "$root/artifacts"
if [[ "${BUILD_CHANNEL:-stable}" == ci ]]; then
    workspace="$PREPARED_SOURCE_DIR"
elif [[ -n "${PREPARED_SOURCE_DIR:-}" ]]; then
    workspace="$PREPARED_SOURCE_DIR"
    python3 - "$workspace" "$variant" <<'PYVERIFY'
import os,sys
from pathlib import Path
sys.path.insert(0,'scripts')
from scripts.source.prepared_source import verify_tree
verify_tree(Path(sys.argv[1]),sys.argv[2],os.environ['UPSTREAM_EXPECTED_SHA'],os.environ['PATCHSET'],os.environ['GITHUB_SHA'],os.environ['GITHUB_RUN_ID'])
PYVERIFY
else
workspace=$(mktemp -d "$root/.work/$variant.XXXXXX")
bash "$root/scripts/source/prepare.sh" "$ref" "$workspace"
if [[ -z "${PATCHSET:-}" ]]; then
    sha=$(git -C "$workspace" rev-parse HEAD)
    bash "$root/scripts/source/select_patchset.sh" "$sha" --source "$workspace" --report "$workspace/patchset-selection.json"
    export PATCHSET=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["selected"])' "$workspace/patchset-selection.json")
fi
bash "$root/scripts/source/apply_patches.sh" "$workspace" "$variant"
fi
[[ "$PATCHSET" == v1 ]] || export AUTOMATION_MODE=1
python3 "$root/scripts/source/verify_source.py" "$workspace" "$variant" ${AUTOMATION_MODE:+--automation}
if [[ -n "${AUTOMATION_MODE:-}" ]]; then
    python3 - "$workspace" "$variant" "$root/scripts" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from scripts.validation.compatibility import contracts
contracts(Path(sys.argv[1]), sys.argv[2])
PY
fi
# Prepared sources already contain the bridge restored and verified during preparation.
# Standalone builds restore the separate verified bridge artifact here.
if [[ -z "${PREPARED_SOURCE_DIR:-}" ]]; then
    : "${RUSTDESK_BRIDGE_DIR:?Generate the official Flutter bridge first (see test-build.yml)}"
    python3 "$root/scripts/release/package.py" restore-bridge "$workspace" "$RUSTDESK_BRIDGE_DIR"
fi
head_arm=false
if [[ "${BUILD_CHANNEL:-}" != ci && "${WINDOWS_ARCH:-}" == aarch64 ]]; then
    head_arm=$(python3 -c 'from scripts.build.nightly_head import active; print(str(active()).lower())')
fi
# The corresponding official build.py owns Rust/Cargo and Flutter compilation.
if [[ "${WINDOWS_ARCH:-x86_64}" == aarch64 ]]; then
    if [[ "${BUILD_CHANNEL:-stable}" == ci ]]; then
        python3 -m scripts.build.windows_arm64_fixture transform "$workspace" --bridge "${RUSTDESK_ARM64_BRIDGE_DIR:?Dedicated ARM64 bridge required}"
        (cd "$workspace/flutter" && flutter pub get --enforce-lockfile)
        python3 -m scripts.build.windows_arm64_fixture verify "$workspace"
    else
        python3 -m scripts.build.windows_arm64 transform "$workspace" --bridge "${RUSTDESK_ARM64_BRIDGE_DIR:?Dedicated ARM64 bridge required}"
        if [[ "$head_arm" == true || ( "${BUILD_CHANNEL:-stable}" == nightly && "${UPSTREAM_EXPECTED_SHA:-}" == 7c980dfa24fedfc700df196adfe2d6db1912a7d8 ) || ( "${BUILD_CHANNEL:-stable}" == stable && "${UPSTREAM_EXPECTED_SHA:-}" == c8fcee54fa301850cbe22190e0c2dc38ba4f67bf ) ]]; then
            (cd "$workspace/flutter" && flutter pub get --enforce-lockfile)
            python3 -m scripts.build.windows_arm64 verify "$workspace"
        fi
    fi
fi
pushd "$workspace" >/dev/null
flags=(--portable --flutter --skip-portable-pack --hwcodec)
[[ "${WINDOWS_ARCH:-x86_64}" == aarch64 ]] || flags+=(--vram)
if [[ "${BUILD_CHANNEL:-stable}" == ci && "${WINDOWS_ARCH:-x86_64}" == aarch64 ]]; then
    # Return to the repository root for isolated fixture context checks.
    popd >/dev/null
    python3 -m scripts.build.windows_arm64_fixture build "$workspace"
elif [[ "$head_arm" != true && "${WINDOWS_ARCH:-x86_64}" == aarch64 && ( ( "${BUILD_CHANNEL:-stable}" == nightly && "${UPSTREAM_EXPECTED_SHA:-}" == 7c980dfa24fedfc700df196adfe2d6db1912a7d8 ) || ( "${BUILD_CHANNEL:-stable}" == stable && "${UPSTREAM_EXPECTED_SHA:-}" == c8fcee54fa301850cbe22190e0c2dc38ba4f67bf ) ) ]]; then
    popd >/dev/null
    python3 -m scripts.build.windows_arm64 build-locked "$workspace"
else
    python3 build.py "${flags[@]}"
    popd >/dev/null
fi
if [[ "$head_arm" == true ]]; then
    python3 -m scripts.build.windows_arm64 verify "$workspace"
fi
python3 "$root/scripts/release/package.py" package "$workspace" "$variant" "$ref" "$root/artifacts" "$root"
