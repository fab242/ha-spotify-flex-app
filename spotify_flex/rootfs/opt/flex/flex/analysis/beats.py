"""Takterkennung aus dem empfangenen Audio – nur Zahlen (Tempo, Taktstart, Vertrauen), kein Audio.

Ablauf: Stereo 44,1 kHz -> Mono 11,025 kHz -> Einsatzkurve (spektraler Fluss, ~86 Werte/s) ->
Tempo per Autokorrelation (70–180 BPM, leichte Vorliebe für ~120 BPM gegen Halb-/Doppeltempo) ->
Feinabgleich von Tempo und Taktstart über ein Kammfilter auf der ganzen gehörten Strecke.
Zeiten beziehen sich auf die Titelposition (dieselbe Zeitbasis wie die Wortzeiten).
"""
from __future__ import annotations

import numpy as np
from scipy.signal import resample_poly

from .versions import BEATS_VERSION as VERSION  # eine Quelle für Store und Runner (ohne numpy)

SR_IN = 44100
SR_B = 11025
HOP = 128                      # ~11,6 ms
WIN = 1024
FPS = SR_B / HOP
BPM_MIN, BPM_MAX = 70.0, 180.0
MIN_SECONDS = 20.0             # so viel gehörtes Audio braucht ein erstes Ergebnis
LAG = WIN / SR_B * 0.85      # Einsatz erscheint in der Kurve, sobald er ins Fenster rutscht (~79 ms früher)


def onset_envelope(stereo44: np.ndarray, cov: np.ndarray | None = None, cov_step: float = 0.1) -> np.ndarray:
    """Einsatzstärke je Rahmen; Rahmen ohne empfangenes Audio sind 0."""
    if not len(stereo44):
        return np.zeros(0, dtype=np.float32)
    mono = stereo44.astype(np.float32).mean(axis=1) / 32768.0
    y = resample_poly(mono, 1, 4).astype(np.float32)
    n = 1 + max(0, (len(y) - WIN) // HOP)
    if len(y) < WIN:
        return np.zeros(0, dtype=np.float32)
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    frames = y[idx] * np.hanning(WIN).astype(np.float32)[None, :]
    mag = np.log1p(100.0 * np.abs(np.fft.rfft(frames, axis=1)))
    pos = np.maximum(0.0, np.diff(mag, axis=0, prepend=mag[:1]))
    # Bassbereich (Bassdrum, < ~200 Hz) stärker gewichten: Schläge liegen dort, Hi-Hats auf den Offbeats nicht
    low = int(200 / (SR_B / WIN)) + 1
    full, bass = pos.sum(axis=1), pos[:, 1:low].sum(axis=1)
    fs, bs = full.std() or 1.0, bass.std() or 1.0
    flux = full / fs + 2.0 * bass / bs
    if cov is not None and len(cov):
        t = (np.arange(n) * HOP + WIN / 2) / SR_B
        ok = cov[np.minimum(len(cov) - 1, (t / cov_step).astype(int))]
        # Rahmen an Lückenrändern würden falsche Einsätze erzeugen
        ok = ok & np.roll(ok, 1) & np.roll(ok, -1)
        flux = np.where(ok, flux, 0.0)
    # gleitenden Mittelwert abziehen (~0,5 s), nur Spitzen bleiben
    k = max(1, int(FPS * 0.5))
    flux = np.maximum(0.0, flux - np.convolve(flux, np.ones(k) / k, mode="same"))
    s = flux.std()
    return (flux / s).astype(np.float32) if s > 0 else flux.astype(np.float32)


def _comb(env: np.ndarray, period: float, phase: float) -> float:
    """Mittlere Einsatzstärke auf dem Raster phase + k*period (lineare Interpolation)."""
    pos = np.arange(phase, len(env) - 1, period)
    if len(pos) < 4:
        return 0.0
    i = pos.astype(int)
    f = pos - i
    return float(((1 - f) * env[i] + f * env[i + 1]).mean())


def estimate(env: np.ndarray) -> dict | None:
    """Tempo, Taktstart und Vertrauen aus einer Einsatzkurve."""
    if len(env) < FPS * MIN_SECONDS or not np.any(env > 0):
        return None
    lo, hi = int(FPS * 60 / BPM_MAX), int(np.ceil(FPS * 60 / BPM_MIN))
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1: len(e) + hi + 2]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lags = np.arange(lo, hi + 1)
    bpm = 60.0 * FPS / lags
    # Vorliebe um 120 BPM (log-normal), dazu Bestätigung durch das Doppelte der Periode
    prior = np.exp(-0.5 * (np.log2(bpm / 120.0) / 0.9) ** 2)
    double = np.array([ac[min(len(ac) - 1, 2 * l)] for l in lags])
    score = (ac[lags] + 0.5 * np.maximum(0.0, double)) * prior
    best = lags[int(np.argmax(score))]
    # Feinabgleich: Periode ±3 % und Phase per Kammfilter über die ganze Strecke
    best_p, best_ph, best_v = float(best), 0.0, -1.0
    for p in np.linspace(best * 0.97, best * 1.03, 61):
        phases = np.linspace(0, p, max(8, int(p * 2)), endpoint=False)
        vals = [_comb(env, p, ph) for ph in phases]
        j = int(np.argmax(vals))
        if vals[j] > best_v:
            best_p, best_ph, best_v = float(p), float(phases[j]), float(vals[j])
    phases = np.linspace(0, best_p, max(8, int(best_p * 2)), endpoint=False)
    vals = np.array([_comb(env, best_p, ph) for ph in phases])
    mean = float(vals.mean()) if len(vals) else 0.0
    # Vertrauen: wie deutlich der beste Taktstart über dem Durchschnitt aller Phasen liegt
    # (Rauschen ~0,33, deutlicher Takt ≥ 0,7 -> auf 0…1 abbilden)
    peak = 0.0 if best_v <= 0 else (best_v - mean) / (best_v + 1e-9)
    conf = max(0.0, min(1.0, (peak - 0.35) / 0.35))
    return {
        "version": VERSION,
        "bpm": round(60.0 * FPS / best_p, 2),
        "offset_ms": int(round((best_ph / FPS + LAG) * 1000 % (60000.0 / (60.0 * FPS / best_p)))),
        "confidence": round(conf, 2),
    }


def analyze(stereo44: np.ndarray, cov: np.ndarray | None = None, cov_step: float = 0.1) -> dict | None:
    return estimate(onset_envelope(stereo44, cov, cov_step))
