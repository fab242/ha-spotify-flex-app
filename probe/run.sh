#!/bin/bash
# Wegwerf-Probe Phase 0. Startet nur, was die gewählte Stufe braucht; Ton- und Netzwerkdienste
# laufen erst in der Stufe "soloist" (Teil 2, eigene Freigabe).
set -u
opt() { python3 -c "import json,sys; print(json.load(open('/data/options.json')).get(sys.argv[1], ''))" "$1"; }
STAGE="$(opt stage)"
mkdir -p /data/report
echo "== Spotify Flex Probe, Stufe: ${STAGE}"

case "${STAGE}" in
  build)
    {
      echo "glibc: $(ldd --version | head -1)"
      echo "owntone: $(/usr/sbin/owntone -v 2>&1 | head -1)"
      echo "flex-eq: $(test -x /usr/bin/flex-eq && echo vorhanden)"
      echo "pipewire: $(pipewire --version 2>&1 | tail -1)"
      echo "wireplumber: $(wireplumber --version 2>&1 | tail -1)"
      echo "python: $(python3 --version)"
      python3 -c "import onnxruntime, ctc_forced_aligner, numpy; print('onnxruntime', onnxruntime.__version__, '| numpy', numpy.__version__)"
      echo "modell: $(ls -la /models/align 2>&1 | tail -n +2 | tr '\n' ' ')"
      echo "platz: $(df -h / | tail -1)"
      echo "speicher: $(grep -E 'MemTotal|MemAvailable' /proc/meminfo | tr -s ' ' | tr '\n' ' ')"
    } | tee /data/report/build.txt
    ;;
  analysis)
    python3 /probe/analysis_bench.py --threads "$(opt analysis_threads)" --seconds "$(opt analysis_seconds)" \
      --out /data/report/bench.json
    ;;
  soloist)
    if [ "$(opt audio_backend)" != "pipewire" ]; then
      echo "Nur PipeWire ist in der Probe installiert (pulseaudio und pipewire-pulse schließen sich unter Debian aus)."
      exec sleep infinity
    fi
    mkdir -p /run/dbus /run/avahi-daemon /run/flex /music /run/pw /data/owntone /data/soloist/state /data/soloist/cache
    for f in /run/flex/spotify.raw /run/flex/tap.raw /music/spotify; do [ -p "$f" ] || { rm -f "$f"; mkfifo "$f"; }; done
    chmod 666 /run/flex/spotify.raw
    echo "0 0 0 0 0 0 0" > /run/flex/eq.conf
    sed -e 's|@NAME@|Spotify Flex Probe|' /probe/owntone.conf.in > /data/owntone/owntone.conf
    chown -R owntone:owntone /data/owntone /music
    dbus-daemon --system --fork --nopidfile
    avahi-daemon --no-chroot --no-drop-root -f /probe/avahi.conf -D
    /usr/bin/flex-eq /run/flex/spotify.raw /music/spotify /run/flex/eq.conf /run/flex/tap.raw &
    sleep 2
    /usr/sbin/owntone -f -c /data/owntone/owntone.conf -P /run/owntone.pid &
    export XDG_RUNTIME_DIR=/run/pw
    pipewire & sleep 2
    wireplumber & sleep 3
    python3 /probe/soloist_probe.py --select-speakers "$(opt speakers)" &
    echo "Soloist laden: $(python3 /probe/soloist_fetch.py)"
    BIN=/data/soloist/current
    if [ ! -x "${BIN}" ]; then echo "Soloist fehlt – Download fehlgeschlagen."; exec sleep infinity; fi
    echo "Soloist-Version: $("${BIN}" --version 2>&1 | head -1)"
    missing="$(ldd "$(readlink -f "${BIN}")" 2>/dev/null | grep 'not found' || true)"
    [ -n "${missing}" ] && echo "Fehlende Bibliotheken: ${missing}"
    KEY="$(opt soloist_api_key)"
    if [ -z "${KEY}" ]; then echo "Option soloist_api_key ist leer – bitte selbst eintragen und Probe neu starten."; exec sleep infinity; fi
    python3 /probe/soloist_probe.py --check "$(opt check)" --queue-uri "$(opt queue_uri)" \
      --context "$(opt webapi_context)" --offset-uri "$(opt webapi_offset_uri)" &
    # Der Schlüssel steht nur auf der Befehlszeile (Soloist kennt keinen anderen Weg) und wird nie ausgegeben.
    while true; do
      "${BIN}" -n "Home Flex Probe" -k "${KEY}" -D /data/soloist/state -C /data/soloist/cache -z 512 \
        -w 127.0.0.1:8771 -d flex_pipe
      code=$?
      echo "Soloist beendet (Code ${code})"
      [ "${code}" = "10" ] && { echo "Soloist-Version abgelaufen."; break; }
      sleep 5
    done
    ;;
esac
echo "== fertig, Probe wartet (stoppen über die App-Seite)"
exec sleep infinity
