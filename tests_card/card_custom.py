"""Eigenen Liedtext in der Kachel eintragen, bearbeiten, löschen.

python3 tests_card/card_custom.py OUTDIR
"""
import asyncio
import json
import sys

from playwright.async_api import async_playwright

from card_exact import OUT, serve


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    port = serve()
    errors = []
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page(viewport={"width": 1400, "height": 700})
        p.on("pageerror", lambda e: errors.append(str(e)))
        await p.clock.install()
        await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html?exact=1&nolyrics=1&pos=4")
        await p.clock.run_for(1500)
        await p.wait_for_function("window.__card?.shadowRoot?.querySelector('.surface.ready')")
        await p.clock.run_for(30000)                        # Nachfragen bei lrclib abwarten
        sr = "window.__card.shadowRoot"
        box = f"{sr}.querySelector('.lyrics-panel .lyrics-copy')"
        add = f"{sr}.querySelector('.lyr-add')"
        sheet = f"{sr}.querySelector('.sheet')"
        txt = await p.evaluate(f"{box}.innerText")
        assert "kein Liedtext" in txt and "eintragen" not in txt, txt
        assert await p.evaluate(f"!{add}.hidden && {add}.offsetWidth > 0"), "Knopf neben dem Titel fehlt"
        await p.screenshot(path=str(OUT / "custom_button.png"))
        await p.evaluate(f"{add}.click()")
        await p.clock.run_for(600)                          # Blatt fährt auf
        assert await p.evaluate(f"!!{sheet}.querySelector('textarea.ltext')")
        await p.evaluate(f"{sheet}.querySelector('textarea.ltext').value = 'Erste Zeile\\nZweite Zeile'")
        await p.screenshot(path=str(OUT / "custom_edit.png"))
        await p.evaluate(f"{sheet}.querySelector('[data-a=lyr-save]').click()")
        await p.clock.run_for(1500)
        calls = json.loads(await p.evaluate("JSON.stringify(window.__calls.filter(c => c[2]?.service === 'set_lyrics').map(c => c[2].service_data))"))
        assert calls == [{"uri": "spotify:track:T1", "text": "Erste Zeile\nZweite Zeile"}], calls
        assert await p.evaluate(f"!{add}.hidden && {add}.dataset.mode === 'edit'"), "Bearbeiten-Knopf neben dem Titel"
        assert await p.evaluate(f"{box}.querySelectorAll('.pline').length") == 2, "eine Zeile pro Liedzeile"
        assert await p.evaluate(f"{sr}.querySelector('.sheet-wrap').hidden")
        txt = await p.evaluate(f"{box}.innerText")
        assert "Erste Zeile" in txt and "Eigenen Liedtext bearbeiten" in txt, txt
        src = await p.evaluate(f"{sr}.querySelector('.lsrc').textContent")
        assert "Eigener Text" in src, src
        await p.screenshot(path=str(OUT / "custom_saved.png"))
        await p.evaluate(f"{add}.click()")                  # Bearbeiten über den Knopf neben dem Titel
        await p.clock.run_for(600)
        assert await p.evaluate(f"{sheet}.querySelector('textarea.ltext').value") == "Erste Zeile\nZweite Zeile"
        await p.screenshot(path=str(OUT / "custom_reedit.png"))
        await p.evaluate(f"{sheet}.querySelector('[data-a=lyr-delete]').click()")
        await p.clock.run_for(30000)                        # danach wird wieder gesucht
        assert "kein Liedtext" in await p.evaluate(f"{box}.innerText")
        assert not await p.evaluate(f"{add}.hidden")
        await b.close()
    assert not errors, errors
    print("ok")


if __name__ == "__main__":
    asyncio.run(main())
