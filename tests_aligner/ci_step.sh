#!/usr/bin/env bash
# Befehl ausführen; das Protokollende landet als Annotation am Lauf (auch ohne Log-Download lesbar).
# Aufruf: tests/ci_step.sh "Titel" befehl args...
title="$1"; shift
log=$(mktemp)
set -o pipefail
"$@" 2>&1 | tee "$log"
rc=${PIPESTATUS[0]}
tail_txt=$(grep -v '^\s*$' "$log" | tail -n "${CI_TAIL:-45}" | cut -c1-220 | sed 's/%/%25/g' | awk '{printf "%s%%0A", $0}')
if [ "$rc" -ne 0 ]; then
  echo "::error title=${title} (Exit ${rc})::${tail_txt}"
else
  echo "::notice title=${title}::${tail_txt}"
fi
exit "$rc"
