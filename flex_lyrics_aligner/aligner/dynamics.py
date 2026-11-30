"""Kompakte, titelpositionsbezogene Musikdynamik aus dem ohnehin empfangenen PCM.

100-ms-Raster, keine zusätzliche Audioaufzeichnung und keine KI-Modelle.
Messwerte sind Signalmerkmale, keine Stimmungsklassifikation.
"""
from __future__ import annotations

import numpy as np

VERSION = 1
HOP_MS = 100
SAMPLES = 4410  # 44,1 kHz / 10
MAX_FRAMES = 12000
WIN = np.hanning(SAMPLES).astype(np.float32)
FREQ = np.fft.rfftfreq(SAMPLES, 1.0 / 44100)
BASS = (FREQ >= 35) & (FREQ <= 180)


def measure(stereo: np.ndarray) -> tuple[int, int]:
    """RMS und Bass-RMS, 0..255; feste dB-Skala vermeidet Rückwirkung späterer Titelteile."""
    if stereo.shape != (SAMPLES, 2):
        raise ValueError("Dynamikfenster muss genau 100 ms Stereo-PCM enthalten")
    mono = stereo.astype(np.float32).mean(axis=1) / 32768.0
    rms = float(np.sqrt(np.mean(mono * mono)))
    spectrum = np.fft.rfft(mono * WIN)
    bass_rms = float(np.sqrt(2.0 * np.sum(np.abs(spectrum[BASS]) ** 2)) / np.sum(WIN))
    # 0 bei <= -60 dBFS, 255 bei >= -12 dBFS (weiche Kompression per dB).
    def encode(v: float) -> int:
        return int(np.clip(np.rint((20 * np.log10(max(v, 1e-6)) + 60) * 255 / 48), 0, 255))
    return encode(bass_rms), encode(rms)


def onset(current: int, previous: int | None) -> int:
    """Positive Dynamikänderung; nach Lücken bewusst kein künstlicher Einschlag."""
    if previous is None:
        return 0
    return int(np.clip((current - previous) * 4, 0, 255))


def pack(values: list[tuple[int, int, int] | None], start_index: int = 0) -> dict:
    """Nur vorhandene Frames übertragen. Kein Nullwert wird als Stille ausgegeben."""
    frames = [[(i + start_index) * HOP_MS, *v] for i, v in enumerate(values) if v is not None]
    return {"version": VERSION, "hop_ms": HOP_MS, "timebase": "track_position_ms",
            "channels": ["bass_energy", "energy", "onset_strength"],
            "encoding": "uint8", "frames": frames,
            "covered_frames": len(frames)}
