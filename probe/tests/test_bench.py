import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analysis_bench  # noqa: E402


def _slow_child(queue, *args):
    time.sleep(30)
    queue.put({"seconds": 30})


def test_bench_aborts_below_floor(monkeypatch):
    monkeypatch.setattr(analysis_bench, "AFTER_EXIT_WAIT_S", 0)
    started = time.monotonic()
    res = analysis_bench.bench(2, Path("/nonexistent"), None, [], target=_slow_child,
                               meminfo=lambda: 1400, ctx="fork")
    assert res["aborted"] == "mem_floor"
    assert res["phase_reached"] == "laden"
    assert time.monotonic() - started < 10


def test_line_error_uses_first_word():
    truth = [{"text": "a b", "start": 10.0, "end": 12.0}]
    placed = [[("a", 0.9, 1.2, -0.1), ("b", 1.3, 1.6, -0.1)]]
    errs = analysis_bench.line_errors_ms(truth, placed, pad=1.0)
    assert errs == [100.0]
