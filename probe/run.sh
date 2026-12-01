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
    echo "Stufe soloist ist Teil 2 und in dieser Fassung noch nicht enthalten."
    ;;
esac
echo "== fertig, Probe wartet (stoppen über die App-Seite)"
exec sleep infinity
