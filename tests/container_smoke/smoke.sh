#!/usr/bin/env bash
# CI-only s6 smoke: actual D-Bus / Avahi; no Spotify, Home Assistant or AirPlay.
set -euo pipefail

IMAGE="spotify-flex-startup-smoke:ci"
NETWORK="flex-smoke-${GITHUB_RUN_ID:-local}-$$"
CURRENT=""
CONTAINERS=()

diagnostics() {
  if [[ -n "$CURRENT" ]]; then
    echo "--- recent logs for $CURRENT ---"
    docker logs "$CURRENT" 2>&1 | tail -n 100 || true
  fi
}
cleanup() {
  for container in "${CONTAINERS[@]}"; do
    docker rm -f "$container" >/dev/null 2>&1 || true
  done
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
}
trap 'status=$?; if (( status != 0 )); then diagnostics; fi; cleanup' EXIT

docker network create --driver bridge --internal "$NETWORK" >/dev/null

start_case() {
  local scenario="$1" zeroconf="$2" dbus_mode="$3" avahi_mode="$4"
  CURRENT="${NETWORK}-${scenario}"
  echo "=== Scenario: $scenario (zeroconf=$zeroconf, dbus=$dbus_mode, avahi=$avahi_mode) ==="
  docker run -d --name "$CURRENT" \
    --network "$NETWORK" --security-opt no-new-privileges \
    --pids-limit 128 --memory 256m \
    -e "SMOKE_ZEROCONF=$zeroconf" \
    -e "SMOKE_DBUS_MODE=$dbus_mode" \
    -e "SMOKE_AVAHI_MODE=$avahi_mode" \
    "$IMAGE" >/dev/null
  CONTAINERS+=("$CURRENT")
}

present() { docker exec "$CURRENT" test -f "/run/smoke/$1" >/dev/null 2>&1; }
absent() {
  if present "$1"; then
    echo "FAIL: $1 appeared prematurely in $CURRENT" >&2
    return 1
  fi
}
wait_marker() {
  local marker="$1" n
  for ((n=0; n<80; n++)); do
    if present "$marker"; then return 0; fi
    sleep 0.5
  done
  echo "FAIL: no marker $marker in $CURRENT" >&2
  return 1
}
wait_error() {
  local message="$1" n
  for ((n=0; n<90; n++)); do
    if docker logs "$CURRENT" 2>&1 | grep -Fq "$message"; then return 0; fi
    sleep 0.5
  done
  echo "FAIL: no expected log '$message' in $CURRENT" >&2
  return 1
}
check_avahi() {
  docker exec "$CURRENT" /bin/sh /opt/flex/wait-service-ready avahi 1
}
stop_case() {
  docker rm -f "$CURRENT" >/dev/null
  CURRENT=""
}

# Healthy starts with authentic D-Bus/Avahi and the original s6 service launchers.
start_case healthy-on true normal normal
wait_marker owntone_started
wait_marker librespot_started
check_avahi
present owntone_avahi_running
present librespot_avahi_running
stop_case

# A slow real system bus must hold back Avahi and all dependent start commands.
start_case delayed-dbus true delayed normal
sleep 1
absent avahi_invoked
absent owntone_started
absent librespot_started
wait_marker owntone_started
wait_marker librespot_started
present owntone_avahi_running
present librespot_avahi_running
stop_case

# Even when the Avahi process exists, dependants wait for its RUNNING state.
start_case delayed-avahi true normal delayed
sleep 1
absent owntone_started
absent librespot_started
wait_marker owntone_started
wait_marker librespot_started
present owntone_avahi_running
present librespot_avahi_running
stop_case

# Zeroconf disabled: go-librespot must skip its direct Avahi gate;
# OwnTone still depends on Avahi via its own original launcher.
start_case healthy-off false normal normal
wait_marker owntone_started
wait_marker librespot_started
present owntone_avahi_running
present librespot_zeroconf_disabled
check_avahi
stop_case

# No D-Bus: no Avahi registration and no premature dependent launch.
start_case missing-dbus true absent normal
wait_error "ERROR: dbus not ready"
absent avahi_invoked
absent owntone_started
absent librespot_started
stop_case

# No Avahi: both the OwnTone and Zeroconf-enabled receiver launchers fail closed.
start_case missing-avahi true normal absent
wait_error "ERROR: avahi not ready"
absent owntone_started
absent librespot_started
stop_case

echo "PASS: isolated Alpine 3.22 / s6 / real D-Bus and Avahi smoke scenarios"
