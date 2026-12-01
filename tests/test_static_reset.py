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
