"""B3.3: Zeile und Punkt folgen dem Uhr-Anker aus dem WebSocket-Abo; ohne Abo gilt der Zustand.

- Anker mit höherem seq versetzt Zeile und Punkt sofort (auch gegen die Zustandsposition).
- Älterer Anker (kleineres seq) wird ignoriert; Anker eines anderen Titels → Position aus dem Zustand.
- Ein Abo pro Karte, auch wenn hass mehrfach gesetzt wird; Entfernen der Karte meldet es ab.
- ?noanchor=1 (ältere Integration): Karte läuft mit media_position weiter.

Aufruf: python3 tests_card/card_anchor.py [OUTDIR]
"""
import asyncio
import functools
import http.server
import sys
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")

STATE = """() => {
  const c = window.__card, box = c.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
  const ball = box.querySelector('.ball'), row = box.querySelector('.lyric-line.current');
  const br = box.getBoundingClientRect(), bb = ball.getBoundingClientRect();
  const rr = row ? row.getBoundingClientRect() : null;
  return { ms: Math.round(c._heardMs()), cur: box.dataset.cur, on: ball.classList.contains('on'),
           ballOnRow: !!rr && bb.top + bb.height > rr.top - 40 && bb.top < rr.bottom,
           subs: window.__subs.filter((s) => s.active).length, total: window.__subs.length };
}"""


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    server = serve()
    base = f"http://127.0.0.1:{server.server_address[1]}/tests_card/card_harness.html"
    errors = []
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page(viewport={"width": 1400, "height": 700})
            page.on("pageerror", lambda error: errors.append(str(error)))
            # Zustand sagt 21 s (Refrain), pausiert – der Anker entscheidet
            await page.goto(base + "?state=paused&pos=21&nobrowse=1")
            await page.wait_for_function("window.__card?._s?.lyrics?.lines?.length")
            await page.wait_for_function("window.__card._sync?.position(undefined, 'spotify:track:T1') === 21000")
            s = await page.evaluate(STATE)
            assert s["ms"] == 21000 and s["cur"] == "4" and s["subs"] == 1, s

            # neuer Anker (seq 2): Wiedergabe steht bei 5,2 s → Zeile 1 („Erste Zeile im Takt“)
            await page.evaluate("window.__emitAnchor({ seq: 2, heard_ms: 5200, playing: false })")
            await page.wait_for_function("window.__card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy').dataset.cur === '1'")
            await page.wait_for_timeout(300)
            s = await page.evaluate(STATE)
            assert s["ms"] == 5200 and s["cur"] == "1" and s["on"] and s["ballOnRow"], s
            await page.screenshot(path=str(OUT / "anchor_follow.png"))

            # älterer Anker (seq 1) wird ignoriert
            await page.evaluate("window.__emitAnchor({ seq: 1, heard_ms: 30500, playing: false })")
            await page.wait_for_timeout(300)
            s = await page.evaluate(STATE)
            assert s["ms"] == 5200 and s["cur"] == "1", s

            # spielender Anker: Position läuft mit der lokalen Uhr weiter
            await page.evaluate("window.__emitAnchor({ seq: 3, heard_ms: 14000, playing: true, wall_ms: Date.now() })")
            await page.wait_for_function("window.__card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy').dataset.cur === '3'",
                                         timeout=4000)
            s = await page.evaluate(STATE)
            assert 15000 <= s["ms"] < 18000 and s["on"], s

            # Anker eines anderen Titels: zurück zur Zustandsposition (21 s, pausiert)
            await page.evaluate("window.__emitAnchor({ seq: 1, track_uri: 'spotify:track:OTHER', heard_ms: 1000, playing: false })")
            await page.wait_for_timeout(300)
            s = await page.evaluate(STATE)
            assert s["ms"] == 21000 and s["cur"] == "4", s

            # hass mehrfach setzen: kein zweites Abo; Karte entfernen meldet ab, wieder einhängen abonniert neu
            await page.evaluate("for (let i = 0; i < 5; i++) window.__card.hass = { ...window.__hass }")
            s = await page.evaluate(STATE)
            assert s["subs"] == 1 and s["total"] == 1, s
            subs = await page.evaluate("""async () => {
              const c = window.__card, wrap = c.parentNode;
              c.remove(); await new Promise((r) => setTimeout(r, 50));
              const off = window.__subs.filter((s) => s.active).length;
              wrap.append(c); await new Promise((r) => setTimeout(r, 50));
              return { off, on: window.__subs.filter((s) => s.active).length };
            }""")
            assert subs == {"off": 0, "on": 1}, subs
            await page.close()

            # Rückfall: ältere Integration ohne Abo – Position aus media_position
            page = await browser.new_page(viewport={"width": 1400, "height": 700})
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(base + "?state=paused&pos=21&nobrowse=1&noanchor=1")
            await page.wait_for_function("window.__card?._s?.lyrics?.lines?.length")
            await page.wait_for_function("window.__card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy').dataset.cur === '4'")
            s = await page.evaluate(STATE)
            assert s["ms"] == 21000 and s["subs"] == 0, s
            # spielend: Hochrechnung über media_position_updated_at (Harness: vor 1 s bei 21 s)
            await page.goto(base + "?pos=21&nobrowse=1&noanchor=1")
            await page.wait_for_function("window.__card?._s?.lyrics?.lines?.length")
            s = await page.evaluate(STATE)
            assert 21900 <= s["ms"] < 25000, s
            await page.close()
            await browser.close()
    finally:
        server.shutdown()
    assert not errors, errors
    print("ok: Anker übernommen, älterer ignoriert, laufender Anker, anderer Titel, ein Abo, Rückfall")


if __name__ == "__main__":
    asyncio.run(main())
