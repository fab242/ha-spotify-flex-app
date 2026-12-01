#!/usr/bin/env bash
# CI-only s6 smoke: actual D-Bus / Avahi and the real svc-soloist launcher with a fake soloist;
# no Spotify, Home Assistant, PipeWire audio or AirPlay.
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
  local scenario="$1" dbus_mode="$2" avahi_mode="$3" soloist_mode="${4:-normal}"
  CURRENT="${NETWORK}-${scenario}"
  echo "=== Scenario: $scenario (dbus=$dbus_mode, avahi=$avahi_mode) ==="
  docker run -d --name "$CURRENT" \
    --network "$NETWORK" --security-opt no-new-privileges \
    --pids-limit 128 --memory 256m \
    -e "SMOKE_DBUS_MODE=$dbus_mode" \
    -e "SMOKE_AVAHI_MODE=$avahi_mode" \
    -e "SMOKE_SOLOIST_MODE=$soloist_mode" \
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
# The fake soloist exits 0 after 2 s: finish must record "<code> <unix-time>" and s6 must start it again.
check_soloist_exit_and_restart() {
  local n starts
  for ((n=0; n<80; n++)); do
    if docker exec "$CURRENT" grep -Eq '^0 [0-9]+$' /run/flex/soloist.exit >/dev/null 2>&1; then break; fi
    sleep 0.5
  done
  if ! docker exec "$CURRENT" grep -Eq '^0 [0-9]+$' /run/flex/soloist.exit >/dev/null 2>&1; then
    echo "FAIL: /run/flex/soloist.exit missing or malformed in $CURRENT" >&2
    return 1
  fi
  for ((n=0; n<120; n++)); do
    starts="$(docker exec "$CURRENT" sh -c 'wc -l < /run/smoke/soloist_starts' 2>/dev/null || echo 0)"
    if (( starts >= 2 )); then return 0; fi
    sleep 0.5
  done
  echo "FAIL: svc-soloist was not restarted in $CURRENT" >&2
  return 1
}
# The fake soloist exits 1 at once: finish must count fast failures in /run/flex/soloist.fails
# (run then waits 5 s, 30 s ...) and /run/flex/soloist.exit must carry code 1.
check_soloist_crash_backoff() {
  local n fails
  for ((n=0; n<120; n++)); do
    fails="$(docker exec "$CURRENT" cat /run/flex/soloist.fails 2>/dev/null || echo 0)"
    if [[ "$fails" =~ ^[0-9]+$ ]] && (( fails >= 2 )); then break; fi
    sleep 0.5
  done
  if ! [[ "$fails" =~ ^[0-9]+$ ]] || (( fails < 2 )); then
    echo "FAIL: fast failures were not counted in /run/flex/soloist.fails in $CURRENT (got '$fails')" >&2
    return 1
  fi
  if ! docker exec "$CURRENT" grep -Eq '^1 [0-9]+$' /run/flex/soloist.exit >/dev/null 2>&1; then
    echo "FAIL: /run/flex/soloist.exit does not carry exit code 1 in $CURRENT" >&2
    return 1
  fi
}
stop_case() {
  docker rm -f "$CURRENT" >/dev/null
  CURRENT=""
}

# Healthy start with authentic D-Bus/Avahi and the original s6 service launchers.
start_case healthy normal normal
wait_marker owntone_started
wait_marker soloist_started
check_avahi
present owntone_avahi_running
check_soloist_exit_and_restart
stop_case

# A soloist that keeps failing fast: counter counts up (no restart storm: run waits 5 s, 30 s, 60 s).
start_case crashing normal normal crash
wait_marker soloist_started
check_soloist_crash_backoff
stop_case

# A slow real system bus must hold back Avahi and OwnTone's start command.
# (s6 has no readiness notification here: Soloist's own start is not gated on D-Bus/Avahi.)
start_case delayed-dbus delayed normal
sleep 1
absent avahi_invoked
absent owntone_started
wait_marker owntone_started
wait_marker soloist_started
present owntone_avahi_running
stop_case

# Even when the Avahi process exists, OwnTone waits for its RUNNING state.
start_case delayed-avahi normal delayed
sleep 1
absent owntone_started
wait_marker owntone_started
present owntone_avahi_running
stop_case

# No D-Bus: no Avahi registration and no OwnTone launch.
start_case missing-dbus absent normal
wait_error "ERROR: dbus not ready"
absent avahi_invoked
absent owntone_started
stop_case

# No Avahi: the OwnTone launcher fails closed.
start_case missing-avahi normal absent
wait_error "ERROR: avahi not ready"
absent owntone_started
stop_case

echo "PASS: isolated Debian trixie / s6 / real D-Bus and Avahi smoke scenarios incl. Soloist exit, restart and crash back-off"
