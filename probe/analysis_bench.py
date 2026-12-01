"""Analysezeit und Speicher auf dem Yellow messen – nur mit selbst erzeugtem Testaudio.

Je Lauf ein eigener Kindprozess: Modell laden, einmal über den Titel, Zeilen anlegen.
Der Elternprozess beobachtet MemAvailable und beendet den Lauf unter der Speichergrenze.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import threading
import time
from pathlib import Path

MEM_FLOOR_MB = 1500
AFTER_EXIT_WAIT_S = 10
LANGUAGE = "deu"
PAD_S = 1.0
MODEL_DIR = Path(os.environ.get("ALIGNER_MODEL_DIR", "/models"))


def read_mem_available() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return -1


def line_errors_ms(truth: list, placed: list, pad: float = PAD_S) -> list:
    """Abstand Zeilenanfang (erstes Wort) zur Wahrheit in ms; None, wenn eine Zeile nicht angelegt wurde."""
    out = []
    for t, words in zip(truth, placed):
        if not words or words[0][1] is None:
            out.append(None)
            continue
        start = (t["start"] - pad) + float(words[0][1])
        out.append(round(abs(start - t["start"]) * 1000, 1))
    return out


PHASES = ("laden", "emissionen", "zeilen", "fertig")


def _child(queue, phase, threads: int, model_dir: str, wav16, truth: list) -> None:
    import resource
    os.environ["ALIGNER_THREADS"] = str(threads)
    os.environ.setdefault("ALIGNER_ORT_LOWMEM", "1")
    from aligner.engines import MmsAligner
    t0 = time.monotonic()
    al = MmsAligner(model_dir=Path(model_dir))
    t_load = time.monotonic() - t0
    rss_load = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    phase.value = 1
    emissions, stride = al.emit(wav16)
    t_emit = time.monotonic() - t0 - t_load
    phase.value = 2
    placed = [al.align_slice(emissions, stride, max(0.0, t["start"] - PAD_S), t["end"] + PAD_S, t["text"], LANGUAGE)
              for t in truth]
    phase.value = 3
    total = time.monotonic() - t0
    errs = [e for e in line_errors_ms(truth, placed) if e is not None]
    queue.put({"seconds": round(total, 1), "load_s": round(t_load, 1), "emit_s": round(t_emit, 1),
               "lines_placed": len(errs), "lines_total": len(truth),
               "line_err_ms_mean": round(sum(errs) / len(errs), 1) if errs else None,
               "line_err_ms_max": max(errs) if errs else None,
               "rss_after_load_mb": rss_load,
               "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024})


def bench(threads: int, model_dir: Path, wav16, truth: list, target=_child, meminfo=read_mem_available,
          ctx: str = "spawn") -> dict:
    context = mp.get_context(ctx)
    queue = context.Queue()
    phase = context.Value("i", 0)
    before = meminfo()
    proc = context.Process(target=target, args=(queue, phase, threads, str(model_dir), wav16, truth))
    proc.start()
    low = {"min": before, "aborted": None}

    def watch() -> None:
        while proc.is_alive():
            now = meminfo()
            low["min"] = min(low["min"], now)
            if now < MEM_FLOOR_MB:
                low["aborted"] = "mem_floor"
                proc.terminate()
                return
            time.sleep(0.5)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    result: dict = {}
    while proc.is_alive() or not queue.empty():
        try:
            result = queue.get(timeout=1)
            break
        except Exception:  # noqa: BLE001 - leere Warteschlange: weiter warten
            if not proc.is_alive():
                break
    proc.join()
    watcher.join(timeout=2)
    time.sleep(AFTER_EXIT_WAIT_S)
    result.update({"threads": threads, "model": str(model_dir), "mem_available_before_mb": before,
                   "min_mem_available_mb": low["min"], "mem_available_after_exit_mb": meminfo(),
                   "aborted": low["aborted"] or (None if "seconds" in result else f"exit {proc.exitcode}"),
                   "phase_reached": PHASES[phase.value]})
    return result


def _quantize(src_dir: Path, dst_dir: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic
    (dst_dir / "align").mkdir(parents=True, exist_ok=True)
    quantize_dynamic(str(src_dir / "align" / "mms-fa.onnx"), str(dst_dir / "align" / "mms-fa.onnx"),
                     weight_type=QuantType.QInt8)


def main() -> None:
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly

    import make_song

    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", default="2,3,4")
    ap.add_argument("--seconds", type=float, default=240)
    ap.add_argument("--out", default="/data/report/bench.json")
    args = ap.parse_args()
    song_dir = Path("/tmp/song")
    make_song.main(str(song_dir), args.seconds)
    stereo, rate = sf.read(song_dir / "song.wav", dtype="float32", always_2d=True)
    wav16 = resample_poly(stereo.mean(axis=1), 160, 441).astype(np.float32)
    truth = json.loads((song_dir / "truth.json").read_text())
    report = {"audio_s": args.seconds, "lines": len(truth), "mem_floor_mb": MEM_FLOOR_MB,
              "cpu": os.cpu_count(), "runs": []}
    out = Path(args.out)

    def save(note: str) -> None:
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
        print(note, flush=True)

    for n in [int(x) for x in args.threads.split(",") if x.strip()]:
        save(f"Lauf fp32 mit {n} Threads startet …")
        report["runs"].append(bench(n, MODEL_DIR, wav16, truth))
        save(f"fp32/{n}: {json.dumps(report['runs'][-1], ensure_ascii=False)}")
        if report["runs"][-1].get("phase_reached") == "laden" and report["runs"][-1].get("aborted"):
            save("Abbruch schon beim Laden – die Threadzahl ändert daran nichts, weitere Läufe entfallen.")
            break
    ok = [r for r in report["runs"] if not r.get("aborted")]
    if ok:
        best = min(ok, key=lambda r: r["seconds"])["threads"]
        int8_dir = Path("/data/models/int8")
        save("int8-Modell wird erzeugt …")
        t0 = time.monotonic()
        proc = mp.get_context("spawn").Process(target=_quantize, args=(MODEL_DIR, int8_dir))
        proc.start()
        lowest = read_mem_available()
        while proc.is_alive():           # auch das Umwandeln braucht viel Speicher: gleiche Grenze
            now = read_mem_available()
            lowest = min(lowest, now)
            if now < MEM_FLOOR_MB:
                proc.terminate()
                break
            time.sleep(0.5)
        proc.join()
        report["quantize"] = {"seconds": round(time.monotonic() - t0, 1), "exit": proc.exitcode,
                              "min_mem_available_mb": lowest}
        if (int8_dir / "align" / "mms-fa.onnx").exists():
            report["runs"].append(bench(best, int8_dir, wav16, truth))
            save(f"int8/{best}: {json.dumps(report['runs'][-1], ensure_ascii=False)}")
    save("== Messung fertig: " + str(out))


if __name__ == "__main__":
    main()
