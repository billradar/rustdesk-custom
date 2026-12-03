#!/usr/bin/env bash
# Run inside the disposable PID and network namespaces created by linux_ci_runtime.sh.
set -euo pipefail

binary=$1
scratch=$2
uid=$3
gid=$4
[[ $(ip -o link show | wc -l) == 1 && $(ip -o link show lo) == *' lo: '* ]]
ip link set lo up

endpoint() {
    local role=$1 display=$2
    shift 2
    local home="$scratch/$role"
    install -d -o "$uid" -g "$gid" -m 0700 "$home" "$home/tmp" "$home/config" "$home/runtime"
    unshare --mount --propagation private -- bash -euc '
        mount --bind "$1/tmp" /tmp
        mount -o remount,bind,nosuid,nodev /tmp
        exec setpriv --reuid "$2" --regid "$3" --init-groups --no-new-privs \
            env -i PATH=/usr/bin:/bin HOME="$1" XDG_CONFIG_HOME="$1/config" \
            XDG_RUNTIME_DIR="$1/runtime" XDG_SESSION_TYPE=x11 NO_AT_BRIDGE=1 \
            xvfb-run -n "$4" -s "-screen 0 1280x900x24 -nolisten tcp" \
            dbus-run-session -- "${@:5}"
    ' endpoint "$home" "$uid" "$gid" "$display" "$@"
}

# The generated password is scoped to these two disposable clients.
password="fixture$(tr -d '-' </proc/sys/kernel/random/uuid)"
host_config="$scratch/host/config/rustdesk"
install -d -o "$uid" -g "$gid" -m 0700 "$host_config"
install -o "$uid" -g "$gid" -m 0600 /dev/null "$host_config/RustDesk.toml"
printf 'password = "%s"\n' "$password" > "$host_config/RustDesk.toml"
cat > "$host_config/RustDesk2.toml" <<'TOML'
[options]
direct-server = 'Y'
direct-access-port = '21118'
approve-mode = 'password'
verification-method = 'use-permanent-password'
TOML
chown "$uid:$gid" "$host_config/RustDesk2.toml"

probe=$(realpath scripts/build/linux_ci_session.py)
endpoint host 99 bash -euc '
    openbox >/dev/null 2>&1 &
    python3 "$1" host &
    exec "$2" --server
' host "$probe" "$binary" > "$scratch/host.log" 2>&1 &
host=$!
for _ in {1..30}; do
    kill -0 "$host" || { echo 'RustDesk host exited'; exit 1; }
    if ss -Hltn 'sport = :21118' | read -r _; then
        break
    fi
    sleep 1
done
[[ -n $(ss -Hltn 'sport = :21118') ]] || { echo 'Direct listener did not start'; exit 1; }

endpoint controller 100 bash -euc '
    openbox >/dev/null 2>&1 &
    "$2" --connect 127.0.0.1:21118 --password "$3" >"$HOME/client.log" 2>&1 &
    exec python3 "$1" controller "$4"
' controller "$probe" "$binary" "$password" "$scratch/host/key-received"
