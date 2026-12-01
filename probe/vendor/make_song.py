"""Künstliches Testlied: Sprachausgabe (espeak-ng) als Gesang über Akkorden und Schlagzeug.

python make_song.py OUTDIR [--seconds N]  -> song.wav (44,1 kHz stereo), truth.json, lrc.json (absichtlich verschoben)
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

SR = 44100
LINES = [
    (6.0, "Ich laufe durch die Straßen dieser Stadt"),
    (12.5, "und jede Nacht denk ich an dich"),
    (19.0, "Wir tanzen bis der Morgen kommt"),
    (26.0, "die Lichter gehen langsam aus"),
    (36.0, "Ich laufe durch die Straßen dieser Stadt"),
    (42.5, "und jede Nacht denk ich an dich"),
    (49.0, "Bleib noch ein bisschen hier bei mir"),
    (56.0, "dann sind wir endlich wieder frei"),
]
LRC_SHIFT = 1.5   # lrclib-Zeiten 1,5 s zu spät
DUR = 66.0


def tts(text: str) -> np.ndarray:
    raw = subprocess.run(["espeak-ng", "-v", "de", "-s", "150", "--stdout", text], check=True, capture_output=True).stdout
    path = Path("/tmp/tts.wav")
    path.write_bytes(raw)
    data, rate = sf.read(path, dtype="float32")
    return resample_poly(data, SR, rate).astype(np.float32)


def music(n: int) -> np.ndarray:
    t = np.arange(n) / SR
    out = np.zeros(n, dtype=np.float32)
    chords = [(220.0, 277.2, 329.6), (196.0, 246.9, 293.7), (174.6, 220.0, 261.6), (196.0, 246.9, 329.6)]
    for i in range(int(DUR / 2) + 1):
        a, b = int(i * 2 * SR), min(n, int((i + 1) * 2 * SR))
        for f in chords[i % 4]:
            for h in (1, 2, 3):
                out[a:b] += np.sin(2 * np.pi * f * h * t[a:b]) * (0.05 / h)
    rng = np.random.default_rng(1)
    for beat in np.arange(0, DUR, 0.5):          # Bass-Drum + Hi-Hat
        a = int(beat * SR)
        k = np.arange(int(0.12 * SR))
        out[a:a + len(k)] += (np.sin(2 * np.pi * 60 * k / SR) * np.exp(-k / (0.03 * SR)) * 0.5)[: n - a]
        h = rng.normal(0, 0.06, int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / (0.008 * SR))
        a2 = int((beat + 0.25) * SR)
        out[a2:a2 + len(h)] += h[: max(0, n - a2)]
    return out


def lines_for(seconds: float) -> list:
    """Die Zeilen alle 66 s wiederholen, bis das Lied voll ist (Probe: längere Titel messen)."""
    out, k = [], 0
    while True:
        rep = [(s + k * 66.0, t) for s, t in LINES if s + k * 66.0 < seconds - 8.0]
        if not rep:
            return out
        out += rep
        k += 1


def main(outdir: str, seconds: float = 66.0) -> None:
    global DUR
    DUR = float(seconds)
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    n = int(DUR * SR)
    voice = np.zeros(n, dtype=np.float32)
    truth = []
    for start, text in lines_for(DUR):
        v = tts(text)
        env = np.abs(v)
        onset = int(np.argmax(env > env.max() * 0.05))
        end = len(v) - int(np.argmax(env[::-1] > env.max() * 0.05))
        a = int(start * SR) - onset
        voice[a:a + len(v)] += v[: n - a]
        truth.append({"text": text, "start": round(start, 3), "end": round(start + (end - onset) / SR, 3)})
    voice /= np.abs(voice).max()
    mix = voice * 0.6 + music(n) * 0.9
    mix /= np.abs(mix).max() * 1.05
    stereo = np.stack([mix, mix * 0.97], axis=1)
    sf.write(out / "song.wav", stereo, SR, subtype="PCM_16")
    (out / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1))
    lrc = [{"t": int((t["start"] + LRC_SHIFT) * 1000), "text": t["text"]} for t in truth]
    (out / "lrc.json").write_text(json.dumps(lrc, ensure_ascii=False, indent=1))
    print(f"Lied {DUR:.0f} s, {len(truth)} Zeilen -> {out}")


if __name__ == "__main__":
    secs = float(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 66.0
    main(sys.argv[1], secs)
