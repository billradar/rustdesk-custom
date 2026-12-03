#!/usr/bin/env bash
# Start the verified test fixture in a fresh home with no external network.
set -euo pipefail

tree=.work/native/source
report=.work/native/package-report.json
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir "$scratch/home"

mapfile -t package < <(jq -er '
  select(.schema=="linux-v4-ci-package-smoke-v1" and .result=="PASS"
         and .release_eligible==false and .arch=="x86_64" and .variant=="standard")
  | .packages[] | select(.format=="deb") | .name,.sha256
' "$report")
[[ "${#package[@]}" == 2 && "${package[0]}" =~ ^rustdesk[a-zA-Z0-9._+-]*\.deb$ && "${package[1]}" =~ ^[a-f0-9]{64}$ ]]
printf '%s  %s\n' "${package[1]}" "$tree/${package[0]}" | sha256sum --check
dpkg-deb -x "$tree/${package[0]}" "$scratch/package"
binary="$scratch/package/usr/share/rustdesk/rustdesk"
[[ -f "$binary" && ! -L "$binary" && -x "$binary" ]]

sudo unshare --net -- setpriv --reuid "$(id -u)" --regid "$(id -g)" --init-groups \
    env -i PATH=/usr/bin:/bin HOME="$scratch/home" TMPDIR="$scratch" \
    timeout 35s xvfb-run -a dbus-run-session -- bash -euo pipefail -c '
        "$1" >"$TMPDIR/client.log" 2>&1 &
        client=$!
        trap '\''kill "$client" 2>/dev/null || true; wait "$client" 2>/dev/null || true'\'' EXIT
        for _ in {1..24}; do
            kill -0 "$client" 2>/dev/null || { cat "$TMPDIR/client.log"; exit 1; }
            if xdotool search --onlyvisible --pid "$client" >/dev/null 2>&1; then
                sleep 1
                kill -0 "$client"
                exit 0
            fi
            sleep 1
        done
        cat "$TMPDIR/client.log"
        exit 1
    ' runtime "$binary"
jq -n --arg sha "${package[1]}" --arg run "$GITHUB_RUN_ID" --arg attempt "$GITHUB_RUN_ATTEMPT" \
    --arg head "$GITHUB_SHA" --arg upstream "$UPSTREAM_EXPECTED_SHA" \
    '{schema:"v4-linux-runtime-smoke-v1",result:"PASS",platform:"linux",architecture:"x86_64",
      variant:"standard",visible_client_window:true,network:"ISOLATED",
      production_signing:"NOT_TESTED",real_remote_session:"NOT_TESTED",release_eligible:false,
      package_sha256:$sha,run_id:$run,attempt:$attempt,custom_repository_sha:$head,upstream_sha:$upstream}' \
    > .work/native/runtime-report.json
