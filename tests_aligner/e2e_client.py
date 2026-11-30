"""Schickt das Testlied wie die App stückweise an den laufenden Container und prüft die Genauigkeit.

python tests/e2e_client.py SONGDIR URL [--strict] [--untimed] [--batch]

--batch: ganzen Titel nach dem Hören in einer Anfrage schicken (POST /tracks/<id>/analyze), wie die App ab Weg A.

--untimed: Text ohne Zeitstempel schicken (eigener Liedtext), wird erst grob über den ganzen Titel angelegt.
"""
import json
import statistics
import struct
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

TRACK = "TESTsong0000000000001"


def call(url, method="GET", body=None, raw=None, timeout=60):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/octet-stream" if raw is not None else "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def main(songdir: str, base: str, strict: bool, untimed: bool = False, batch: bool = False) -> None:
    track = TRACK.replace("TEST", "UNTI") if untimed else TRACK
    if batch:
        track = track.replace("0000", "BATC", 1)
    d = Path(songdir)
    audio, sr = sf.read(d / "song.wav", dtype="int16", always_2d=True)
    truth = json.loads((d / "truth.json").read_text())
    lrc = json.loads((d / "lrc.json").read_text())
    if untimed:
        lrc = [{"text": l["text"]} for l in lrc]
    for _ in range(120):
        try:
            print("health:", call(base + "/health"))
            break
        except Exception:  # noqa: BLE001
            time.sleep(2)
    t0 = time.monotonic()
    meta = {"duration_ms": int(len(audio) / sr * 1000), "lines": lrc}
    step = int(10.023 * sr)   # wie die App: Stückgrenzen nicht auf dem Zehntelsekunden-Raster
    if batch:
        m = json.dumps(meta).encode()
        parts = [b"FXA1", struct.pack("<I", len(m)), m]
        for pos in range(0, len(audio), step):
            pcm = audio[pos:pos + step].tobytes()
            parts += [struct.pack("<qI", round(pos / sr * 1000), len(pcm)), pcm]
        print("analyze:", call(f"{base}/tracks/{track}/analyze", "POST", raw=b"".join(parts), timeout=300))
    else:
        print("start:", call(f"{base}/tracks/{track}/start", "POST", meta))
        for pos in range(0, len(audio), step):
            call(f"{base}/tracks/{track}/audio?pos_ms={round(pos / sr * 1000)}", "POST", raw=audio[pos:pos + step].tobytes())
        call(f"{base}/tracks/{track}/finish", "POST", {})
    res = None
    for _ in range(900):
        res = call(f"{base}/tracks/{track}")
        if res.get("complete"):
            break
        time.sleep(2)
    took = time.monotonic() - t0
    health = call(base + "/health")
    print(json.dumps(health, indent=1))
    errs = []
    print(f"\nDauer gesamt: {took:.1f} s für {len(audio) / sr:.0f} s Audio")
    print(f"Versatz geschätzt: {res.get('offset_ms')} ms (richtig: {'0, ohne Zeitstempel' if untimed else -1500})")
    for line, tr in zip(res["lines"], truth):
        if not line.get("words"):
            print(f"  ✗ {tr['text'][:40]:40} – keine Wortzeiten ({line.get('state')})")
            continue
        s = line["words"][0]["s"] / 1000
        e = line["words"][-1]["e"] / 1000
        errs.append(abs(s - tr["start"]))
        print(f"  ✓ {tr['text'][:40]:40} Start {s:6.2f} (soll {tr['start']:6.2f}, Δ {s - tr['start']:+.2f})  "
              f"Ende {e:6.2f} (soll {tr['end']:6.2f})  Wörter {len(line['words'])}")
    aligned = len(errs)
    print(f"\n{aligned}/{len(truth)} Zeilen angelegt; Startfehler Median {statistics.median(errs) if errs else -1:.3f} s, "
          f"max {max(errs) if errs else -1:.3f} s")
    print(f"Gegenprobe über den ganzen Titel: {res.get('check')}")
    if strict:
        assert aligned >= 0.75 * len(truth), "zu wenige Zeilen angelegt"
        if not untimed and res.get("check"):   # nur wenn ALIGNER_CHECK=1: Gegenprobe muss -1,5 s sehen
            chk = res.get("check") or {}
            assert chk.get("action") == "kept", f"Gegenprobe: {chk}"
            assert abs((chk.get("rough_vs_lrclib_ms") or 0) + 1500) < 500, f"Gegenprobe: {chk}"
        assert statistics.median(errs) < 0.25 and max(errs) < 0.6, "zu ungenau"


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--strict" in sys.argv, "--untimed" in sys.argv, "--batch" in sys.argv)
