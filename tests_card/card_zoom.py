"""Kartenoption `zoom` (2.0.0-b8): Die Karte verkleinert sich selbst, statt sich auf card_mod (`:host { zoom }`)
zu verlassen. card_mod-Stile gehen beim Neuaufbau der Karte zeitweise verloren; dann sprang die Karte in die
große, einspaltige Ansicht und der Punkt landete beim Umbau neben der Zeile.

Geprüft:
- ohne Option bei 780 px Platz: einspaltig (Grundlinie, wie bisher)
- mit `zoom: 0.6` bei 780 px Platz: verkleinert (≈ 780 px sichtbar breit) und breite Ansicht mit Liedtext
- der Zoom bleibt nach erneutem setConfig (Neuaufbau des Shadow-DOM) erhalten
- ungültige Werte werden begrenzt (0.3 … 1.5), 1 setzt keinen Zoom
- Editor bietet das Feld an und schreibt den Standard 1 nicht in die Konfiguration
"""
import asyncio
import functools
import http.server
import json
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent

MEASURE = """() => {
  const c = window.__card, s = c.shadowRoot.querySelector('.surface');
  return { zoom: c.style.zoom, wide: s.classList.contains('wide'), visible: Math.round(c.getBoundingClientRect().width),
           client: c.clientWidth, panel: getComputedStyle(c.shadowRoot.querySelector('.lyrics-panel')).display };
}"""

FAKE_FORM = """() => {
  if (!customElements.get('ha-form')) customElements.define('ha-form', class extends HTMLElement {
    set schema(v) { window.__formSchema = v; } set data(v) { window.__formData = v; }
    set hass(v) {} set computeLabel(f) {} set computeHelper(f) {}
  });
}"""


def serve() -> int:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


async def open_card(b, port: int, extra: dict):
    p = await b.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    await p.add_init_script(f"window.__extraConfig = {json.dumps(extra)};")
    await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html?cw=780")
    await p.wait_for_function("window.__card?.shadowRoot?.querySelector('.surface.ready')")
    await p.wait_for_timeout(300)
    return p, errors


async def main() -> None:
    port = serve()
    async with async_playwright() as pw:
        b = await pw.chromium.launch()

        p, errors = await open_card(b, port, {})
        base = await p.evaluate(MEASURE)
        print("ohne zoom:", base)
        assert base["zoom"] == "" and not base["wide"], base
        assert not errors, errors
        await p.close()

        p, errors = await open_card(b, port, {"zoom": 0.6})
        z = await p.evaluate(MEASURE)
        print("zoom 0.6:", z)
        assert z["zoom"] == "0.6", z
        assert abs(z["visible"] - 780) <= 2, z               # sichtbar so breit wie der Platz
        assert z["client"] >= 1290 and z["wide"], z           # eigene Breite 780 / 0.6 = 1300 → breite Ansicht
        assert z["panel"] != "none", z                        # Liedtext neben dem Player

        # Neuaufbau (setConfig baut das Shadow-DOM neu) behält den Zoom
        again = await p.evaluate("""async () => {
          const c = window.__card;
          c.setConfig({ ...c._config, type: 'custom:spotify-flex-flow-card' });
          c.hass = c._hass;
          await new Promise((r) => setTimeout(r, 300));
          return (""" + MEASURE + """)();
        }""")
        print("nach setConfig:", again)
        assert again["zoom"] == "0.6" and again["wide"], again

        # Grenzen und Standard
        bounds = await p.evaluate("""async () => {
          const c = window.__card, out = {};
          for (const v of [0.1, 2, 1, 'abc']) {
            c.setConfig({ ...c._config, zoom: v });
            out[String(v)] = c.style.zoom;
          }
          return out;
        }""")
        print("Grenzen:", bounds)
        assert bounds == {"0.1": "0.3", "2": "1.5", "1": "", "abc": ""}, bounds

        # Editor
        await p.evaluate(FAKE_FORM)
        ed = await p.evaluate("""async () => {
          const ed = customElements.get('spotify-flex-flow-card').getConfigElement();
          document.body.appendChild(ed);
          ed.setConfig({ type: 'custom:spotify-flex-flow-card', entity: 'media_player.spotify_flex_player' });
          ed.hass = window.__card._hass;
          await new Promise((r) => setTimeout(r, 50));
          const names = []; const walk = (s) => s.forEach((x) => { if (x.schema) walk(x.schema); else names.push(x.name); });
          walk(window.__formSchema);
          let got = null;
          ed.addEventListener('config-changed', (e) => { got = e.detail.config; });
          ed.querySelector('ha-form').dispatchEvent(new CustomEvent('value-changed', { detail: { value: { ...window.__formData, width: 80 } } }));
          return { names, zoomShown: window.__formData.zoom, got };
        }""")
        print("Editor:", ed)
        assert "zoom" in ed["names"] and ed["zoomShown"] == 1, ed
        assert "zoom" not in ed["got"], ed                    # Standard wird nicht geschrieben
        assert not errors, errors
        await b.close()
    print("errors: none")


asyncio.run(main())
