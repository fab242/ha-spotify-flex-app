"""Einstellungsseite: Bereich „Liedtext-Analyse“ mit zweiter Nachfrage vor dem Zurücksetzen."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "spotify_flex/rootfs/opt/flex/static"


def test_settings_page_has_reset_section_with_confirmation():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "Liedtext-Analyse" in js
    assert "api/lyrics/reset/targets" in js and '"api/lyrics/reset"' in js
    assert "Aktuellen Titel zurücksetzen" in js and "Playlist zurücksetzen" in js
    assert "Ja, zurücksetzen" in js and "Abbrechen" in js
    assert "neu gehört" in js                       # Hinweis: Titel müssen neu gehört werden


def test_reset_is_sent_only_after_the_confirmation_button():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    first, _, rest = js.partition('case "rs-yes"')
    assert "token:" not in first                    # das Token wird erst im Zweig der Bestätigung gesendet
    assert "token:" in rest


def test_soloist_problem_codes_have_german_texts():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    block = js.partition("const SOLOIST_PROBLEMS")[2].partition("};")[0]
    for code in ("nokey", "download", "expired", "crashing"):
        assert f"{code}: " in block
    assert "Schlüssel fehlt" in block and "SOLOIST_PROBLEMS[so.problem] || so.problem" in js


def test_analysis_tab_present():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'role="tab" data-tab="analysis"' in html
    assert '"api/analysis"' in js
    assert "analysis: viewAnalysis" in js                       # Reiter wird gerendert
    assert "api/lyrics/reset/targets" in js and '"api/lyrics/reset"' in js   # Zurücksetzen wie bisher
    assert "Ja, zurücksetzen" in js                                           # mit zweiter Bestätigung


def test_analysis_tab_refreshes_only_while_visible():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'if (S.tab !== "analysis")' in js                    # Abruf nur bei sichtbarem Reiter
    assert "Analyse nicht erreichbar" in js and "unreachable: true" in js


def test_analysis_view_escapes_hostile_server_text():
    """Verhalten: viewAnalysis läuft in Node mit feindlichen Werten, Ausgabe darf kein rohes Tag enthalten."""
    import json
    import shutil
    import subprocess

    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("Node nicht installiert")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    esc = next(l for l in js.splitlines() if l.startswith("const esc = "))
    view = "function viewAnalysis" + js.partition("function viewAnalysis")[2].partition("\n}\n")[0] + "\n}\n"
    evil = "<img onerror=x>"
    payload = {"enabled": True, "running": evil, "waiting": evil, "done": 1, "dropped": 0, "failed": 1,
               "min_mem_available_mb": 500, "tap_messages": 3,
               "memory": {"rss_mb": evil, "anon_mb": 100.5, "file_mb": None, "active_file_mb": 20.0},
               "last_errors": [{"track_id": evil, "reason": evil, "at": 1}],
               "diag": [{"track_id": evil, "latency_ms": 100, "label_vs_spotify_ms": 5, "label_vs_heard_ms": 6,
                         "src_dev_median_ms": 7, "src_dev_max_abs_ms": 9, "src_matched": 4, "src_dev_why": evil,
                         "ahead_ms": 1, "tap_age_ms": 2, "samples": 3, "at": 1},
                        {"track_id": "B", "src_dev_median_ms": None, "src_dev_why": evil}]}
    script = f"{esc}\n{view}\nconst S = {{ analysis: {json.dumps(payload)} }};\nprocess.stdout.write(viewAnalysis());"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
    assert "&lt;img onerror=x&gt;" in out and "<img" not in out
    assert "+5 ms" in out and "+100 ms" not in out              # Vorzeichen nur bei Abweichungen
    assert "anonym 100.5 MB" in out and "Dateicache – (aktiv 20 MB, inaktiv –)" in out
