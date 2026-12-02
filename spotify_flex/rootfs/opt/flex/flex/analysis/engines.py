"""Das KI-Modell: bekannten Text per CTC-Forced-Alignment anlegen (MMS/wav2vec2 als ONNX, nur CPU).

Stimmfreistellung (MDX-Net) gehört nicht zur App und ist nicht übernommen."""
from __future__ import annotations

import logging
import math
import os
from pathlib import Path

import numpy as np

SR, SR_IN = 16000, 44100   # wie in session.py (dort ohne Import dieses Moduls, damit Tests kein ONNX brauchen)

_LOGGER = logging.getLogger("aligner.engines")
MODEL_DIR = Path(os.environ.get("ALIGNER_MODEL_DIR", "/models"))
LONG_AUDIO = 45.0   # s: längere Stücke (ganzer Titel) werden in Fenstern verarbeitet


class MmsAligner:
    """Bekannten Text per CTC-Forced-Alignment wortgenau anlegen (MMS-Modell als ONNX, nur CPU)."""

    def __init__(self, model_dir: Path = MODEL_DIR) -> None:
        import onnxruntime
        from ctc_forced_aligner import MODEL_URL, Tokenizer, ensure_onnx_model
        path = model_dir / "align" / "mms-fa.onnx"
        ensure_onnx_model(str(path), MODEL_URL)
        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("ALIGNER_THREADS", "3"))
        # Sparsames Laden (in Phase 0 auf dem Gerät erprobt, ohne sprengt die Analyse die Speichergrenze):
        # keine Graph-Optimierung, kein Arena-/Muster-Speicher, Gewichte direkt vom Allokator. Abschalten: 0.
        if os.environ.get("ALIGNER_ORT_LOWMEM", "1") != "0":
            opts.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_DISABLE_ALL
            opts.enable_cpu_mem_arena = False
            opts.enable_mem_pattern = False
            opts.add_session_config_entry("session.use_device_allocator_for_initializers", "1")
        self.model = onnxruntime.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer()

    @staticmethod
    def _alignable(word: str, language: str) -> bool:
        from ctc_forced_aligner import get_uroman_tokens, text_normalize
        return bool(get_uroman_tokens([text_normalize(word, language)], language)[0].strip())

    def align(self, wav16: np.ndarray, text: str, language: str):
        from ctc_forced_aligner import generate_emissions
        words = text.split()
        if not words or len(wav16) < SR // 4:
            return None
        ok = [self._alignable(w, language) for w in words]
        if not any(ok):
            return None
        peak = float(np.abs(wav16).max()) or 1.0
        wav = (wav16 / peak * 0.9).astype(np.float32)
        long = len(wav) / SR > LONG_AUDIO
        if long:   # ganzer Titel (Text ohne Zeitstempel): in 30-s-Fenstern, Pausen zwischen allen Wörtern erlaubt
            emissions, stride = generate_emissions(self.model, wav, window_length=30, context_length=2, batch_size=1)
        else:      # Fenster = Länge des Stücks (die Bibliothek füllt sonst jedes Stück auf 30 s + 4 s Rand auf)
            emissions, stride = generate_emissions(self.model, wav, window_length=max(1, math.ceil(len(wav) / SR)),
                                                   context_length=1, batch_size=1)
        return self._place(emissions, stride, words, ok, language, "segment" if long else "edges")

    def emit(self, wav16: np.ndarray):
        """Das schwere Modell einmal über den ganzen Titel laufen lassen -> (Emissionen, Schritt in ms).
        Einzelne Zeilen werden danach mit align_slice() nur noch ausgeschnitten und angelegt."""
        from ctc_forced_aligner import generate_emissions
        peak = float(np.abs(wav16).max()) or 1.0
        wav = (wav16 / peak * 0.9).astype(np.float32)
        return generate_emissions(self.model, wav, window_length=30, context_length=2, batch_size=1)

    def align_slice(self, emissions: np.ndarray, stride: float, a: float, e: float, text: str, language: str):
        """Zeile aus den Emissionen des ganzen Titels anlegen; Zeiten relativ zu a (wie align())."""
        words = text.split()
        ok = [self._alignable(w, language) for w in words]
        if not words or not any(ok):
            return None
        lo = max(0, int(a * 1000 / stride))
        hi = min(len(emissions), int(math.ceil(e * 1000 / stride)))
        part = emissions[lo:hi]
        if len(part) < 13:     # unter ~0,25 s: wie align() nichts anlegen
            return None
        return self._place(part, stride, words, ok, language, "edges")

    def _place(self, emissions, stride, words: list, ok: list, language: str, star_frequency: str):
        from ctc_forced_aligner import get_alignments, get_spans, postprocess_results, preprocess_text
        tokens_starred, text_starred = preprocess_text(" ".join(w for w, k in zip(words, ok) if k), romanize=True,
                                                       language=language,
                                                       star_frequency=star_frequency)
        segments, scores, blank = get_alignments(emissions, tokens_starred, self.tokenizer)
        spans = get_spans(tokens_starred, segments, blank)
        found = postprocess_results(text_starred, spans, stride, scores)
        if len(found) != sum(ok):
            return None
        # Score je Frame (Summe der Log-Wahrscheinlichkeiten / Anzahl Frames) -> vergleichbar über Wortlängen
        timed = iter([(w["text"], float(w["start"]), float(w["end"]),
                       float(w["score"]) / max(1.0, (float(w["end"]) - float(w["start"])) * 1000 / stride))
                      for w in found])
        out: list = []
        for w, k in zip(words, ok):
            out.append(next(timed) if k else (w, None, None, None))
        # nicht ausrichtbare Wörter (z. B. reine Zahlen) zwischen die Nachbarn legen
        for i, (w, s, e, sc) in enumerate(out):
            if s is None:
                prev_e = next((out[j][2] for j in range(i - 1, -1, -1) if out[j][2] is not None), 0.0)
                next_s = next((out[j][1] for j in range(i + 1, len(out)) if out[j][1] is not None), prev_e + 0.3)
                out[i] = (w, prev_e, max(prev_e, next_s), None)
        return out
