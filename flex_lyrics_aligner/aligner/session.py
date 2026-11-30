"""Eine Analyse-Sitzung pro Titel: Audio sammeln, Stimme freistellen, Zeilen wortgenau anlegen.

Ablauf (stückweise, während der Titel läuft):
1. Die App schickt rohes PCM (44,1 kHz, 16 bit, stereo) mit der Position im Titel.
2. Jede Zeile wird zuerst direkt auf der Aufnahme angelegt (schnell). Nur wenn das unsicher ist,
   stellt der Separator für die Blöcke dieser Zeile die Stimme frei und die Zeile wird darauf neu
   angelegt (Modus „auto“). „always“ stellt jede gesungene Stelle frei, „never“ nie. Rein
   instrumentale Blöcke werden nie freigestellt.
3. Zeile für Zeile wird der bekannte Text in einem Fenster um die lrclib-Zeit angelegt. Der
   Versatz zwischen lrclib und Aufnahme wird aus den bereits angelegten Zeilen geschätzt; jede Zeile
   beginnt frühestens nach dem letzten Wort der vorigen (keine Verwechslung bei Wiederholungen).
4. Zeilen, deren Ergebnis unplausibel ist, bleiben ohne Wortzeiten – die App nutzt dort weiter
   lrclib. Lieber keine als falsche Zeiten.

Eigener Liedtext ohne Zeitstempel („untimed“): Zeilen haben kein ``t``. Sobald der Titel (fast) ganz
gehört ist, wird der ganze Text in einem Durchgang an die ganze Aufnahme angelegt (grob). Daraus
bekommt jede Zeile ihre Zeit; danach läuft die normale, genaue Anlage Zeile für Zeile wie oben.
"""
from __future__ import annotations

import os
import statistics
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from . import beats as beat_detect
from . import dynamics
from .text import language as detect_language, spoken, words as split_words

SR_IN = 44100          # Eingang: wie go-librespot ausgibt
SR = 16000             # Arbeitsrate der Modelle
BLOCK = 12.0           # s je Freistell-Block (klein = Wortzeiten kommen beim ersten Hören früher)
PAD = 1.0              # s Rand links/rechts gegen Kanten-Artefakte
COV = 0.1              # s Auflösung der Abdeckungsmasken
WIDE = 6.0             # s Suchrand, solange der Versatz unbekannt ist
NARROW = 3.0           # s Suchrand, sobald der Versatz feststeht
MAX_DURATION = 20 * 60
MIX_STRICT = 0.5       # auf der ungetrennten Aufnahme muss die Treffsicherheit um so viel besser sein
MODES = ("auto", "always", "never")
ROUGH_COVERAGE = 0.9   # so viel des Titels muss gehört sein, bevor ein Text ohne Zeiten angelegt wird
RETIME_BELOW = 0.5     # passt weniger als die Hälfte der Zeilen, waren die lrclib-Zeiten wohl für eine andere Fassung
USE_EMISSIONS = os.environ.get("ALIGNER_EMISSIONS", "1") != "0"   # Modell einmal je Titel statt je Zeile (0 = aus)
CHECK_TIMED = os.environ.get("ALIGNER_CHECK", "0") == "1"   # Gegenprobe bei lrclib-Zeiten (auf echter Musik unzuverlässig)
CHECK_TOLERANCE_MS = 1000  # so weit dürfen zeilenweise Ergebnisse im Mittel von der Gegenprobe abweichen


class Separator(Protocol):
    def vocals(self, stereo44: np.ndarray) -> np.ndarray: ...  # int16 (n,2) -> float32 16k mono


class Aligner(Protocol):
    def align(self, wav16: np.ndarray, text: str, language: str) -> list[tuple[str, float, float, float]] | None: ...


def to16k_mono(stereo44: np.ndarray) -> np.ndarray:
    from scipy.signal import resample_poly
    mono = stereo44.astype(np.float32).mean(axis=1) / 32768.0
    return resample_poly(mono, 160, 441).astype(np.float32)


@dataclass
class Line:
    t: int | None              # lrclib-Zeit (ms); None = eigener Text ohne Zeitstempel
    text: str
    words: list[dict] | None = None
    state: str = "open"        # open | done | failed | skip
    score: float | None = None
    use_voc: bool = False      # auf freigestellter Stimme anlegen
    source: str | None = None  # mix | voc
    reason: str | None = None  # warum verworfen (zur Fehlersuche)


@dataclass
class Session:
    track_id: str
    duration_ms: int
    lines: list[Line]
    language: str
    created: float = field(default_factory=time.time)
    finished: bool = False
    touched: float = field(default_factory=time.time)
    mode: str = "auto"
    untimed: bool = False      # eigener Text ohne Zeitstempel: erst grob über den ganzen Titel anlegen
    rough: str = "none"        # none | done | failed
    retimed: bool = False      # lrclib-Zeiten verworfen, Zeiten aus der groben Anlage über den ganzen Titel
    check: dict | None = None  # Ergebnis der Gegenprobe über den ganzen Titel
    mapping_revision: int = 0   # 0: ältere App-Zeitbasis, 1: FXT3-Capture-Uhr
    beats_only: bool = False    # nur Takterkennung (Liedtext schon fertig oder keiner vorhanden)
    dynamics_only: bool = False  # bewusst ohne Takt- oder Liedtextverarbeitung
    emis: Any = field(default=None, repr=False, compare=False)  # (Emissionen, Schritt ms) des ganzen Titels; False = fehlgeschlagen
    discarded: bool = field(default=False, repr=False, compare=False)  # zurückgesetzt: nie mehr speichern
    emis_noted: bool = field(default=False, repr=False, compare=False)  # Grund für „ohne Gesamtlauf“ schon im Log

    def __post_init__(self) -> None:
        dur = min(self.duration_ms / 1000, MAX_DURATION)
        self.dur = dur
        self.raw = np.zeros((int(dur * SR_IN) + SR_IN, 2), dtype=np.int16)
        self.raw_cov = np.zeros(int(dur / COV) + 2, dtype=bool)
        self.voc = np.zeros(int(dur * SR) + SR, dtype=np.float32)
        self.voc_cov = np.zeros_like(self.raw_cov)
        self.blocks_done: set[int] = set()
        self.lock = threading.Lock()
        self._backup: dict | None = None   # Stand vor einer Neuanlage nach der Gegenprobe
        self.offset: float | None = None   # s: Aufnahme minus lrclib
        self.log: list[str] = []
        self.beats: dict | None = None     # Tempo, Taktstart, Vertrauen (nur Zahlen)
        self.beats_heard = 0.0             # gehörte Sekunden bei der letzten Takterkennung
        self.dynamic_frames: list[tuple[int, int, int] | None] = [None] * min(dynamics.MAX_FRAMES, int(dur * 10))
        self.dynamic_intervals: list[tuple[int, int]] = []  # Samplebereiche, nicht gerundete COV-Maske
        self.dynamic_updated_ms: int | None = None

    # ------------------------------------------------------------ Eingang
    @classmethod
    def create(cls, track_id: str, duration_ms: int, lines: list[dict], language: str | None = None,
               mode: str = "auto", mapping_revision: int = 0, beats_only: bool = False,
               dynamics_only: bool = False) -> "Session":
        if mapping_revision not in (0, 1):
            raise ValueError("Nicht unterstützte Mapping-Revision (0 oder 1).")
        if beats_only or dynamics_only:
            return cls(track_id=track_id, duration_ms=int(duration_ms), lines=[], language=language or "eng",
                       mode="never", mapping_revision=mapping_revision,
                       beats_only=beats_only, dynamics_only=dynamics_only)
        untimed = any(ln.get("t") is None for ln in lines)
        parsed = []
        for ln in lines:
            text = str(ln.get("text") or "").strip()
            if untimed and not text:
                continue
            parsed.append(Line(t=None if untimed else int(ln.get("t") or 0), text=text, use_voc=mode == "always",
                               state="open" if any(spoken(w) for w in split_words(text)) else "skip"))
        if not untimed:
            parsed.sort(key=lambda l: l.t)
        lang = language or detect_language([l.text for l in parsed])
        return cls(track_id=track_id, duration_ms=int(duration_ms), lines=parsed, language=lang,
                   mode=mode if mode in MODES else "auto", untimed=untimed,
                   mapping_revision=mapping_revision)

    def add_audio(self, pos_ms: int, pcm: bytes) -> None:
        data = np.frombuffer(pcm[: len(pcm) // 4 * 4], dtype=np.int16).reshape(-1, 2)
        start = int(round(pos_ms / 1000 * SR_IN))
        if start < 0 or start >= len(self.raw) or not len(data):
            return
        end = min(len(self.raw), start + len(data))
        with self.lock:
            self.raw[start:end] = data[: end - start]
            self._update_dynamics(start, end)
            # angebrochene Zehntelsekunden an den Rändern mitzählen: die Stücke der App enden nicht auf dem
            # Raster – sonst bliebe an jeder Stückgrenze ein „Loch“, und Zeilen darüber warteten für immer
            a = int(np.floor(start / SR_IN / COV + 1e-9))
            b = int(np.ceil(end / SR_IN / COV - 1e-9))
            self.raw_cov[a:b] = True
            self.touched = time.time()

    def _update_dynamics(self, start: int, end: int) -> None:
        """Innerhalb des Audio-Locks nur vollständig belegte 100-ms-Fenster berechnen."""
        intervals = sorted([*self.dynamic_intervals, (start, end)])
        joined: list[tuple[int, int]] = []
        for a, b in intervals:
            if joined and a <= joined[-1][1]:
                joined[-1] = (joined[-1][0], max(b, joined[-1][1]))
            else:
                joined.append((a, b))
        self.dynamic_intervals = joined
        first = max(0, start // dynamics.SAMPLES - 1)
        last = min(len(self.dynamic_frames), (end + dynamics.SAMPLES - 1) // dynamics.SAMPLES + 1)
        changed = False
        for i in range(first, last):
            a, b = i * dynamics.SAMPLES, (i + 1) * dynamics.SAMPLES
            if not (a < end and b > start):
                continue
            if not any(x <= a and y >= b for x, y in joined):
                continue
            bass, energy = dynamics.measure(self.raw[a:b])
            prev = self.dynamic_frames[i - 1] if i else None
            self.dynamic_frames[i] = (bass, energy, dynamics.onset(bass, prev[0] if prev else None))
            changed = True
            # Wenn die vorherige Periode erst später ankommt, Onset nachträglich berichtigen.
            if i + 1 < len(self.dynamic_frames) and self.dynamic_frames[i + 1] is not None:
                next_bass, next_energy, _ = self.dynamic_frames[i + 1]
                self.dynamic_frames[i + 1] = (next_bass, next_energy, dynamics.onset(next_bass, bass))
        if changed:
            self.dynamic_updated_ms = int(time.time() * 1000)

    def dynamic_covered_times(self) -> set[int]:
        """Get timestamp coverage without building the entire dynamics payload."""
        with self.lock:
            return {i * dynamics.HOP_MS for i, frame in enumerate(self.dynamic_frames)
                    if frame is not None}

    def dynamics_result(self, from_ms: int | None = None,
                        to_ms: int | None = None) -> dict:
        with self.lock:
            if from_ms is None:
                result = dynamics.pack(self.dynamic_frames)
            else:
                lo = max(0, from_ms // dynamics.HOP_MS)
                hi = min(len(self.dynamic_frames),
                         (to_ms + dynamics.HOP_MS - 1) // dynamics.HOP_MS)
                result = dynamics.pack(self.dynamic_frames[lo:hi], start_index=lo)
                result["frames"] = [f for f in result["frames"] if from_ms <= f[0] < to_ms]
                result["covered_frames"] = sum(f is not None for f in self.dynamic_frames)
        result["mapping_revision"] = self.mapping_revision
        result["duration_ms"] = self.duration_ms
        result["updated_at_ms"] = self.dynamic_updated_ms
        return result

    # ------------------------------------------------------------ Hilfen
    def _covered(self, mask: np.ndarray, a: float, b: float) -> bool:
        a, b = max(0.0, a), min(self.dur, b)
        if b <= a:
            return True
        return bool(mask[int(a / COV): int(np.ceil(b / COV))].all())

    def _passed(self, a: float, e: float) -> bool:
        """Fenster hat Lücken, aber dahinter kam schon Audio an: die Wiedergabe ist darüber hinweg."""
        if self._covered(self.raw_cov, a, e):
            return False
        return bool(self.raw_cov[int(min(self.dur, e + 2.0) / COV):].any())

    def received_until(self) -> float:
        """Ende des lückenlos empfangenen Audios ab 0 (nur zur Anzeige)."""
        idx = np.argmin(self.raw_cov) if not self.raw_cov.all() else len(self.raw_cov)
        return min(self.dur, idx * COV)

    # ------------------------------------------------------------ Text ohne Zeitstempel
    def heard(self) -> float:
        """Anteil des Titels, der schon angekommen ist (0…1)."""
        n = max(1, int(self.dur / COV))
        return float(self.raw_cov[:n].mean())

    def _sung(self) -> list[Line]:
        return [l for l in self.lines if l.state != "skip"]

    def _check_due(self) -> bool:
        """Gegenprobe fällig: Titel mit lrclib-Zeiten ganz gehört, jede Zeile zeilenweise geprüft."""
        if not CHECK_TIMED or self.untimed or self.rough != "none" or not self.finished or self.heard() < ROUGH_COVERAGE:
            return False
        sung = self._sung()
        return bool(sung) and not any(l.state == "open" for l in sung)

    def _rough_ready(self) -> bool:
        """Text ohne Zeitstempel: Titel (fast) ganz gehört."""
        if not self.untimed or self.rough != "none" or self.heard() < ROUGH_COVERAGE:
            return False
        return self.finished or self.received_until() >= self.dur - 1.5 or self.heard() >= 0.99

    def _unseparated(self) -> list[int]:
        """Gehörte Blöcke, deren Gesang noch nicht freigestellt ist (für die Anlage über den ganzen Titel)."""
        out = []
        for b in range(int(np.ceil(self.dur / BLOCK))):
            a, e = b * BLOCK, min(self.dur, (b + 1) * BLOCK)
            if b not in self.blocks_done and self._covered(self.raw_cov, a, e):
                out.append(b)
        return out

    def needs_rough(self) -> bool:
        if self._check_due():
            return True
        if not self._rough_ready():
            return False
        return self.mode == "never" or not self._unseparated()

    def _rough_starts(self, aligner: Aligner) -> list[int | None] | None:
        """Ganzen Text in einem Durchgang an die ganze Aufnahme anlegen -> Startzeit (ms) je Zeile."""
        with self.lock:
            if self.untimed and self.mode != "never":
                wav = self.voc[: int(self.dur * SR)].copy()      # freigestellter Gesang des ganzen Titels
                chunk = None
            else:
                chunk = self.raw[: int(self.dur * SR_IN)].copy()
        if chunk is not None:
            wav = to16k_mono(chunk)
        per_line = [[spoken(w) for w in split_words(l.text) if spoken(w)] for l in self.lines]
        text = " ".join(w for ws in per_line for w in ws)
        try:
            res = aligner.align(wav, text, self.language)
        except Exception as err:  # noqa: BLE001
            self.log.append(f"Grobe Anlage: Fehler {err}")
            res = None
        if not res or len(res) != sum(len(ws) for ws in per_line):
            return None
        firsts = [w[1] for w in res]
        span = max(firsts) - min(firsts)
        # Das CTC-Modell kann schwierige Gesangspassagen überkomprimieren. Neben dem
        # bisherigen Mindestabstand muss die Gesamtspanne auch zur Textmenge passen.
        word_count = sum(len(ws) for ws in per_line)
        line_count = sum(bool(ws) for ws in per_line)
        min_span = max(min(10.0, 0.3 * self.dur), 0.12 * word_count + 0.2 * line_count)
        if span < min_span:
            self.log.append(f"Grobe Anlage unplausibel ({word_count} Wörter, {line_count} Zeilen in "
                            f"{span:.1f} s; mindestens {min_span:.1f} s erwartet)")
            return None
        out: list[int | None] = []
        k = 0
        for ws in per_line:
            if ws:
                out.append(int(round(res[k][1] * 1000)))
                k += len(ws)
            else:
                out.append(None)
        # Zeilen ohne Wörter (♪) bekommen die Zeit der nächsten gesungenen Zeile
        nxt = out[-1] if out and out[-1] is not None else 0
        for i in range(len(out) - 1, -1, -1):
            if out[i] is None:
                out[i] = nxt
            nxt = out[i]
        return out

    def rough_align(self, aligner: Aligner) -> None:
        """Ohne Zeitstempel: Zeilenzeiten aus der Anlage über den ganzen Titel.
        Mit lrclib-Zeiten (Gegenprobe): Weichen die zeilenweisen Ergebnisse deutlich davon ab (falscher
        Anfangsversatz, der sich festgesetzt hat) oder passt kaum eine Zeile (andere Fassung), werden alle
        Zeilen ausgehend von der Gegenprobe neu angelegt."""
        verify = not self.untimed
        starts = self._rough_starts(aligner)
        if starts is None:
            self.rough = "failed"
            self.check = {"rough": "failed"}
            self.log.append("Grobe Anlage des ganzen Texts fehlgeschlagen")
            return
        self.rough = "done"
        if not verify:
            for line, t in zip(self.lines, starts):
                line.t = t
            self.offset = 0.0
            self.log.append("Text ohne Zeitstempel grob angelegt")
            return
        sung = [(l, r) for l, r in zip(self.lines, starts) if l.state != "skip"]
        vs_lrc = statistics.median(r - l.t for l, r in sung)
        devs = [abs(l.words[0]["s"] - r) for l, r in sung if l.state == "done" and l.words]
        dev = statistics.median(devs) if devs else None
        done = sum(l.state == "done" for l, _ in sung)
        redo = done < RETIME_BELOW * len(sung) or (dev is not None and dev > CHECK_TOLERANCE_MS)
        self.check = {"rough_vs_lrclib_ms": int(vs_lrc), "lines_vs_rough_ms": int(dev) if dev is not None else None,
                      "action": "redone" if redo else "kept"}
        self.log.append(f"Gegenprobe: lrclib {vs_lrc:+.0f} ms, Zeilen {dev if dev is not None else '-'} ms "
                        f"-> {'neu angelegt' if redo else 'bestätigt'}")
        if not redo:
            return
        self._backup = {"offset": self.offset, "lines": [
            {"t": l.t, "words": l.words, "state": l.state, "source": l.source, "score": l.score} for l in self.lines]}
        for line, t in zip(self.lines, starts):
            line.t = t
            if line.state != "skip":
                line.state, line.words, line.score, line.source = "open", None, None, None
                line.use_voc = self.mode == "always"
        self.offset = 0.0
        self.retimed = True

    # ------------------------------------------------------------ Arbeit
    def _needs_voc(self, a: float, e: float) -> bool:
        """Braucht eine offene Zeile die freigestellte Stimme in [a, e]? (Instrumentalteile nie freistellen)"""
        for i, line in enumerate(self.lines):
            if line.state == "open" and line.use_voc:
                wa, we = self._window(i)
                if wa < e and we > a:
                    return True
        return False

    def _mask(self, line: Line) -> np.ndarray:
        return self.voc_cov if line.use_voc else self.raw_cov

    def _audio(self, line: Line, a: float, e: float) -> np.ndarray:
        with self.lock:
            if line.use_voc:
                return self.voc[int(a * SR): int(e * SR)].copy()
            chunk = self.raw[int(a * SR_IN): int(e * SR_IN)].copy()
        return to16k_mono(chunk)

    def next_block(self) -> int | None:
        if self.untimed and self.rough != "done":
            # eigener Text: vor der Anlage über den ganzen Titel den Gesang überall freistellen
            if self.mode == "never" or not self._rough_ready():
                return None
            todo = self._unseparated()
            return todo[0] if todo else None
        nblocks = int(np.ceil(self.dur / BLOCK))
        for b in range(nblocks):
            if b in self.blocks_done:
                continue
            a, e = b * BLOCK, min(self.dur, (b + 1) * BLOCK)
            if not self._needs_voc(a, e):
                continue
            if self._covered(self.raw_cov, a - PAD, e + PAD) or (self.finished and self._covered(self.raw_cov, a, e)):
                return b
        return None

    def separate_block(self, b: int, separator: Separator | None) -> None:
        a, e = b * BLOCK, min(self.dur, (b + 1) * BLOCK)
        pa, pe = max(0.0, a - PAD), min(self.dur, e + PAD)
        if not (self._covered(self.raw_cov, pa, pe)):
            pa, pe = a, e
        with self.lock:
            chunk = self.raw[int(pa * SR_IN): int(pe * SR_IN)].copy()
        voc = separator.vocals(chunk) if separator else to16k_mono(chunk)
        lo = int(round((a - pa) * SR))
        hi = lo + int(round((e - a) * SR))
        piece = voc[lo:hi]
        s = int(round(a * SR))
        with self.lock:
            self.voc[s: s + len(piece)] = piece
            self.voc_cov[int(a / COV): int(np.ceil(e / COV))] = True
            self.blocks_done.add(b)

    def _window(self, i: int) -> tuple[float, float]:
        line = self.lines[i]
        off = self.offset if self.offset is not None else 0.0
        margin = NARROW if self.offset is not None else WIDE
        nxt = next((l.t for l in self.lines[i + 1:]), None)
        # eine Zeile dauert selten länger als ~1 s je Wort + 4 s (lange Instrumentalteile nicht mitnehmen)
        longest = line.t / 1000 + 4.0 + 1.0 * max(1, len(split_words(line.text)))
        line_end = min(nxt / 1000, longest) if nxt is not None else longest
        start = line.t / 1000 + off - margin
        end = line_end + off + margin
        prev = next((l for l in reversed(self.lines[:i]) if l.state == "done"), None)
        if prev and prev.words:
            start = max(start, prev.words[-1]["e"] / 1000 - 0.15)
        return max(0.0, start), min(self.dur, end)

    def next_line(self) -> int | None:
        """Nächste Zeile in Reihenfolge, deren Fenster schon freigestellt vorliegt."""
        if self.untimed and self.rough != "done":
            return None
        for i, line in enumerate(self.lines):
            if line.state == "skip":
                continue
            if line.state != "open":
                continue
            a, e = self._window(i)
            if e - a < 0.5:
                line.state = "failed"
                continue
            if self._covered(self._mask(line), a, e) or self._trimmed(i) is not None:
                return i
            if self.finished or self._passed(a, e):
                continue    # dieses Stück wurde nicht gehört (vorgespult/abgebrochen) – später nachholen
            return None     # sonst streng der Reihe nach auf das Audio warten
        self._settle_redo()
        return None

    def _settle_redo(self) -> None:
        """Neuanlage nach der Gegenprobe fertig: nur behalten, wenn sie nicht deutlich schlechter ist."""
        backup = self._backup
        if backup is None or any(l.state == "open" for l in self._sung()):
            return
        self._backup = None
        new_done = sum(l.state == "done" for l in self._sung())
        old_done = sum(b["state"] == "done" for b in backup["lines"])
        if new_done >= 0.8 * old_done:
            return
        for line, b in zip(self.lines, backup["lines"]):
            line.t, line.words, line.state, line.source, line.score = b["t"], b["words"], b["state"], b["source"], b["score"]
        self.offset, self.retimed = backup["offset"], False
        if self.check:
            self.check["action"] = "kept"
            self.check["note"] = f"Neuanlage schlechter ({new_done} statt {old_done} Zeilen)"
        self.log.append(f"Neuanlage verworfen: {new_done} statt {old_done} Zeilen")

    def _trimmed(self, i: int) -> tuple[float, float] | None:
        """Fenster auf das tatsächlich gehörte Stück kürzen, solange der Kern der Zeile drin liegt
        (z. B. Wiedergabe startete kurz vor dieser Zeile)."""
        a, e = self._window(i)
        line = self.lines[i]
        mask = self._mask(line)
        off = self.offset or 0.0
        core_a = line.t / 1000 + off - 1.0
        core_e = min(e, line.t / 1000 + off + 2.0 + 0.6 * len(split_words(line.text)))
        if not self._covered(mask, core_a, core_e):
            return None
        lo = int(max(0.0, core_a) / COV)
        while lo > int(a / COV) and mask[lo - 1]:
            lo -= 1
        hi = int(np.ceil(core_e / COV))
        while hi < int(np.ceil(e / COV)) and hi < len(mask) and mask[hi]:
            hi += 1
        if hi < int(np.ceil(e / COV)) and not (self.finished or self._passed(a, e)):
            return None   # Ende kommt noch – abwarten
        return lo * COV, hi * COV

    def emissions_state(self, aligner: Aligner, probe: bool = True) -> str:
        """Warum der Modelllauf über den ganzen Titel läuft oder nicht (für Log und /health).

        probe=False ruft next_line() nicht auf (das verändert Zeilen) – für Abfragen neben dem Worker."""
        if not USE_EMISSIONS:
            return "off"
        if self.emis is not None:
            return "done" if self.emis else "failed"
        if self.untimed or self.beats_only or self.dynamics_only:
            return "not_applicable"
        if not hasattr(aligner, "emit"):
            return "no_model"
        if not self.finished:
            return "not_finished"
        if not probe:
            return "due"
        i = self.next_line()
        if i is None:
            return "no_line_ready"
        return "voc_line" if self.lines[i].use_voc else "due"

    def emissions_due(self, aligner: Aligner) -> bool:
        """Titel fertig gehört, Zeilen offen, Aligner kann Emissionen -> das Modell einmal über den ganzen Titel."""
        return self.emissions_state(aligner) == "due"

    def heard_seconds(self) -> float:
        return float(self.raw_cov[: max(1, int(self.dur / COV))].sum()) * COV

    def compute_emissions(self, aligner: Aligner) -> None:
        with self.lock:
            chunk = self.raw[: int(self.dur * SR_IN)].copy()
        try:
            self.emis = aligner.emit(to16k_mono(chunk))
        except Exception as err:  # noqa: BLE001 – dann wie bisher Zeile für Zeile
            self.emis = False
            self.log.append(f"Emissionen über den ganzen Titel: Fehler {err}")

    def align_line(self, i: int, aligner: Aligner, min_score: float) -> None:
        line = self.lines[i]
        a, e = self._window(i)
        if not self._covered(self._mask(line), a, e):
            a, e = self._trimmed(i) or (a, e)
        wav = self._audio(line, a, e)
        self.last_audio_s = e - a                      # für die Messung im Protokoll (Audio je Rechenzeit)
        display = split_words(line.text)
        keep = [w for w in display if spoken(w)]
        text = " ".join(spoken(w) for w in keep)
        try:
            if self.emis and not line.use_voc:      # aus den Emissionen des ganzen Titels ausschneiden
                res = aligner.align_slice(self.emis[0], self.emis[1], a, e, text, self.language)
            else:
                res = aligner.align(wav, text, self.language)
        except Exception as err:  # noqa: BLE001 – eine Zeile darf nicht alles stoppen
            self.log.append(f"Zeile {i}: Fehler {err}")
            res = None
        ok, reason = self._plausible(res, len(keep), e - a, min_score if line.use_voc else min_score + MIX_STRICT)
        if not ok:
            if not line.use_voc and self.mode == "auto":
                line.use_voc = True   # erneut, auf freigestellter Stimme
                self.log.append(f"Zeile {i}: auf der Aufnahme unsicher ({reason}) – Gesang wird freigestellt")
                return
            line.state, line.reason = "failed", reason
            self.log.append(f"Zeile {i} verworfen: {reason}")
            return
        if not line.use_voc:
            res = self._cap_ends(res)
        line.words = [{"w": w, "s": int(round((a + s) * 1000)), "e": int(round((a + en) * 1000))}
                      for w, (_, s, en, _) in zip(keep, res)]
        line.source = "voc" if line.use_voc else "mix"
        scores = [sc for *_, sc in res if sc is not None]
        line.score = round(statistics.fmean(scores), 3) if scores else None
        line.state = "done"
        self._update_offset()

    @staticmethod
    def _cap_ends(res: list) -> list:
        """Auf der ungetrennten Aufnahme ziehen Instrumente das Wortende gern in die Pause hinein:
        Wortdauer auf das 2,5-Fache der typischen Dauer der Zeile begrenzen (mind. 1 s)."""
        durs = sorted(e - s for _, s, e, _ in res)
        cap = max(1.0, 2.5 * durs[len(durs) // 2])
        out = []
        for k, (w, s, e, sc) in enumerate(res):
            nxt = res[k + 1][1] if k + 1 < len(res) else None
            e = min(e, s + cap) if nxt is None else min(e, max(s, nxt), s + cap)
            out.append((w, s, e, sc))
        return out

    @staticmethod
    def _plausible(res, n_words: int, win: float, min_score: float) -> tuple[bool, str]:
        if not res:
            return False, "kein Ergebnis"
        if len(res) != n_words:
            return False, f"{len(res)} statt {n_words} Wörter"
        last = -1.0
        for _, s, e, _ in res:
            if s < last - 0.02 or e < s or e - s > 6.0:
                return False, "Wortzeiten unplausibel"
            last = e
        if res[0][1] < 0 or res[-1][2] > win + 0.05:
            return False, "außerhalb des Fensters"
        span = res[-1][2] - res[0][1]
        if n_words > 1 and span < 0.12 * n_words:
            return False, "zu kurz"
        scores = [sc for *_, sc in res if sc is not None]
        if scores and statistics.fmean(scores) < min_score:
            return False, f"Treffsicherheit {statistics.fmean(scores):.2f}"
        return True, ""

    def _update_offset(self) -> None:
        anchors = [(l.t / 1000, l.words[0]["s"] / 1000 - l.t / 1000)
                   for l in self.lines if l.state == "done" and l.words and l.t is not None]
        # Zwei ähnliche Fehlzuordnungen dürfen das Suchfenster nicht schon auf ±3 s verengen.
        # Die Anker müssen sich über genügend verschiedene Liedstellen verteilen.
        if len(anchors) < 3 or max(t for t, _ in anchors) - min(t for t, _ in anchors) < 8.0:
            return
        med = statistics.median(d for _, d in anchors)
        # Bei nur drei Ankern muss jeder passen; ein Zweier-Mehrheitsfehler ist kein Beweis.
        inliers = sum(abs(d - med) < 0.8 for _, d in anchors)
        required = max(3, (4 * len(anchors) + 4) // 5)  # mindestens 80 % übereinstimmend
        self.offset = med if inliers >= required else None

    def has_work(self) -> bool:
        return self.needs_rough() or self.next_block() is not None or self.next_line() is not None

    def complete(self) -> bool:
        return self.finished and (self.dynamics_only or not self.has_work())

    # ------------------------------------------------------------ Takt
    BEATS_EVERY = 15.0   # s neu gehörtes Audio bis zur nächsten Takterkennung

    def beats_due(self) -> bool:
        if self.dynamics_only:
            return False
        heard_s = float(self.raw_cov[: max(1, int(self.dur / COV))].sum()) * COV
        if heard_s < beat_detect.MIN_SECONDS:
            return False
        return heard_s >= self.beats_heard + self.BEATS_EVERY or (self.finished and heard_s > self.beats_heard)

    def detect_beats(self) -> None:
        with self.lock:
            n = int(self.dur * SR_IN)
            raw = self.raw[:n].copy()
            cov = self.raw_cov.copy()
        heard_s = float(cov[: max(1, int(self.dur / COV))].sum()) * COV
        res = beat_detect.analyze(raw, cov, COV)
        self.beats_heard = heard_s
        if res:
            res["covered_ms"] = int(heard_s * 1000)
            # Capture identity belongs to the beat result, not just the parent
            # lyrics record (which may have come from a different analysis).
            res["duration_ms"] = self.duration_ms
            res["mapping_revision"] = self.mapping_revision
            self.beats = res

    # ------------------------------------------------------------ Ausgabe
    def result(self) -> dict[str, Any]:
        lines = [{"t": l.t, "text": l.text, "words": l.words, "state": l.state, "source": l.source,
                  **({"reason": l.reason} if l.reason else {})} for l in self.lines]
        sung = [l for l in self.lines if l.state != "skip"]
        done = sum(l.state == "done" for l in sung)
        return {
            "track_id": self.track_id, "language": self.language, "duration_ms": self.duration_ms,
            "offset_ms": int(round(self.offset * 1000)) if self.offset is not None else None,
            "mapping_revision": self.mapping_revision,
            "lines": lines, "aligned": done, "total": len(sung),
            # fertig = jede gesungene Zeile wurde geprüft (übersprungene Titelteile fehlen noch)
            "complete": self.finished and all(l.state in ("done", "failed") for l in sung) and not self._check_due(),
            "pending_check": self._check_due() or self._backup is not None,
            "covered_ms": int(self.received_until() * 1000),
            "log": self.log[-40:],
            "untimed": self.untimed, "rough": self.rough if self.untimed else None, "retimed": self.retimed, "check": self.check,
            "beats": self.beats,
        }
