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


def test_analysis_tab_refreshes_only_while_visible_and_escapes_server_text():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'if (S.tab !== "analysis")' in js                    # Abruf nur bei sichtbarem Reiter
    body = js.partition("function viewAnalysis")[2].partition("\n}\n")[0]
    assert "esc(" in body and "last_errors" in body and "label_vs_heard_ms" in body
    for field in ("reason", "track_id"):                        # Serverstrings nie ungeschützt einsetzen
        for line in body.splitlines():
            if f".{field}" in line and "${" in line:
                assert f"esc(" in line, line
