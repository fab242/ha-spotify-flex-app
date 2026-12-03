"""B3.3: Ein Feinregler – nur sync_offset_ms der App (steckt im Anker). Die Karte hat keinen eigenen mehr.

- Eine alte Konfiguration mit ``lyrics_offset: 500`` (und ``karaoke_delay_ms``) lädt ohne Fehler und
  ändert die Punktposition nicht; ebenso ein alter gerätebezogener Wert im localStorage.
- Der Editor zeigt kein Feld dafür, die Karte keine ±-Knöpfe (breit und im mobilen Liedtextfenster).

Aufruf: python3 tests_card/card_offset.py
"""
import asyncio
import functools
import http.server
import json
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent

FAKE_FORM = """
customElements.define('ha-form', class extends HTMLElement {
  set data(d) { this._data = d; window.__formData = d; }
  get data() { return this._data; }
  set schema(s) { window.__formSchema = s; }
});
"""


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def ball(browser, base, query, extra=None, fine=None):
    """Punktposition und gehörte Zeit bei pausierter Wiedergabe (deterministisch)."""
    page = await browser.new_page(viewport={"width": 1400, "height": 700})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    script = f"window.__extraConfig = {json.dumps(extra or {})};"
    if fine is not None:
        script += f"localStorage.setItem('sfflow:media_player.spotify_flex_player:fine', '{fine}');"
    await page.add_init_script(script)
    await page.goto(base + query)
    await page.wait_for_function(
        "() => !!window.__card?.shadowRoot?.querySelector('.lyrics-panel .ball.on')?.style.transform"
    )
    if "noanchor" not in query:
        await page.wait_for_function("window.__card._sync?.position(undefined, 'spotify:track:T1') != null")
    await page.wait_for_timeout(400)   # Glättung eingeschwungen
    out = await page.evaluate("""() => {
      const c = window.__card, box = c.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
      return { ms: Math.round(c._heardMs()), cur: box.dataset.cur,
               transform: box.querySelector('.ball').style.transform,
               offsetCtl: c.shadowRoot.querySelectorAll('.offset, [data-a="off-minus"], [data-a="off-plus"]').length };
    }""")
    assert not errors, f"{query} {extra}: {errors}"
    await page.close()
    return out


async def main():
    server = serve()
    base = f"http://127.0.0.1:{server.server_address[1]}/tests_card/card_harness.html"
    cases = 0
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            for query in ("?state=paused&pos=21&nobrowse=1", "?state=paused&pos=21&nobrowse=1&noanchor=1"):
                plain = await ball(browser, base, query)
                old = await ball(browser, base, query, {"lyrics_offset": 500, "karaoke_delay_ms": 900})
                fine = await ball(browser, base, query, fine=2)
                assert plain["ms"] == 21000, plain
                assert old == plain, f"{query}: lyrics_offset/karaoke_delay_ms wirken noch: {old} != {plain}"
                assert fine == plain, f"{query}: alter Gerätewert wirkt noch: {fine} != {plain}"
                assert plain["offsetCtl"] == 0, f"{query}: Feinkorrektur-Knöpfe noch da"
                cases += 3

            # mobiles Liedtextfenster: ebenfalls keine Knöpfe
            page = await browser.new_page(viewport={"width": 500, "height": 750})
            await page.goto(base + "?nobrowse=1&cw=500")
            await page.wait_for_function("window.__card?._s?.lyrics?.lines?.length")
            await page.evaluate("window.__card.shadowRoot.querySelector('.transport [data-a=\"lyrics\"]').click()")
            await page.wait_for_function("window.__card.shadowRoot.querySelector('.sheet .lyrics-copy')")
            n = await page.evaluate("window.__card.shadowRoot.querySelectorAll('.sheet .offset, .sheet [data-a^=\"off-\"]').length")
            assert n == 0, "Feinkorrektur im mobilen Liedtextfenster noch da"
            await page.close()
            cases += 1

            # Editor: kein Feld für lyrics_offset/karaoke_delay_ms, alte Werte stören nicht
            page = await browser.new_page(viewport={"width": 1400, "height": 700})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(base)
            await page.wait_for_function("window.__card?.shadowRoot?.querySelector('.surface.ready')")
            await page.evaluate(FAKE_FORM)
            names = await page.evaluate("""async () => {
              const ed = customElements.get('spotify-flex-flow-card').getConfigElement();
              document.body.appendChild(ed);
              ed.setConfig({ type: 'custom:spotify-flex-flow-card', entity: 'media_player.spotify_flex_player',
                             lyrics_offset: 1.5, karaoke_delay_ms: 300 });
              ed.hass = window.__card._hass;
              await new Promise((r) => setTimeout(r, 50));
              const names = []; const walk = (s) => s.forEach((x) => { if (x.schema) walk(x.schema); else names.push(x.name); });
              walk(window.__formSchema);
              return names;
            }""")
            assert "lyrics_offset" not in names and "karaoke_delay_ms" not in names, names
            assert "karaoke_ball" in names, names
            assert not errors, errors
            await page.close()
            cases += 1
            await browser.close()
    finally:
        server.shutdown()
    print(f"ok: {cases} Fälle – alte Feinkorrektur wirkungslos (Anker und Rückfall), keine Knöpfe, kein Editorfeld")


if __name__ == "__main__":
    asyncio.run(main())
