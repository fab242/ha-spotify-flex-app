"""Regressionstest für die geglättete Bewegung des Mitsing-Punkts.

Aufruf: python3 tests_card/card_ball_motion.py [OUTDIR]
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
            page = await browser.new_page(viewport={"width": 1400, "height": 660})
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(base + "?pos=28.6")
            await page.wait_for_function(
                "window.__card?.shadowRoot?.querySelector('.lyrics-panel .ball')"
            )
            checks = await page.evaluate("""() => {
              const card = window.__card;
              const box = { scrollTop: 0 };
              const dot = { style: {} };
              const move = (x, y, ms, playing = true) =>
                card._moveBall(box, dot, x, y, 0, ms, playing);
              const result = {};
              move(0, 10, 1000);
              result.first = box._ballMotion.x === 0 && box._ballMotion.y === 10;
              box._ballMotion.time -= 16;  // simuliertes 60-Hz-Bild
              move(100, 10, 1016);
              result.smoothed = box._ballMotion.x > 0 && box._ballMotion.x < 100;
              box._ballMotion.time -= 16;
              box.scrollTop = 40;
              move(100, 50, 1032);
              result.scrollStable = Math.abs(box._ballMotion.y - 10) < 0.01;
              box._ballMotion.time -= 16;
              move(120, 50, 3032);  // Positionssprung um zwei Sekunden
              result.seekSnap = box._ballMotion.x === 120;
              box._ballMotion.time -= 16;
              const second = { style: {} };  // z.B. neu gerenderter Liedtext
              card._moveBall(box, second, 150, 50, 0, 3048, true);
              result.newElementSnap = box._ballMotion.x === 150;
              box._ballMotion.time -= 16;
              const oldUri = card._s.trackUri;
              card._s.trackUri = 'spotify:track:TEST2';
              card._moveBall(box, second, 60, 50, 0, 3064, true);
              result.trackSnap = box._ballMotion.x === 60;
              card._s.trackUri = oldUri;
              box._ballMotion.time -= 350;  // verstecktes Tab / ausfallende Frames
              card._moveBall(box, second, 42, 50, 0, 3414, true);
              result.inactiveTabSnap = box._ballMotion.x === 42;
              return result;
            }""")
            assert all(checks.values()), checks

            # Normaler Animationsbetrieb: die Karte hält den Punkt beim Zeilenwechsel sichtbar.
            await page.wait_for_function(
                "window.__card?.shadowRoot?.querySelector('.lyrics-panel .lyric-line')"
            )
            samples = await page.evaluate("""async () => {
              const box = window.__card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
              const ball = box.querySelector('.ball');
              const samples = [];
              const t0 = performance.now();
              while (performance.now() - t0 < 3100) {
                await new Promise(resolve => requestAnimationFrame(resolve));
                samples.push({
                  t: performance.now() - t0,
                  line: box.dataset.cur,
                  visible: ball.classList.contains('on'),
                  transformed: !!ball.style.transform
                });
              }
              return samples;
            }""")
            assert len(samples) > 15, "Zu wenige Animationsframes"
            assert all(s["transformed"] for s in samples), "Punkt hat keine Position"
            assert all(s["visible"] for s in samples), "Punkt bei Zeilenwechsel verschwunden"
            await page.screenshot(path=str(OUT / "smooth_ball_wide.png"))
            await page.close()

            # In der schmalen Ansicht wird dieselbe Bewegung im Liedtextfenster genutzt.
            page = await browser.new_page(viewport={"width": 500, "height": 750})
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(base + "?cw=500")
            await page.wait_for_function("window.__card?._s?.lyrics?.lines?.length")
            await page.evaluate(
                """window.__card.shadowRoot.querySelector(
                  '.transport [data-a="lyrics"]').click()"""
            )
            await page.wait_for_function(
                """() => !!window.__card.shadowRoot.querySelector(
                  '.sheet .lyrics-copy .ball')?.style.transform"""
            )
            await page.screenshot(path=str(OUT / "smooth_ball_mobile.png"))
            await page.close()
            await browser.close()
    finally:
        server.shutdown()
    assert not errors, errors
    print("ok: 7 gezielte Bewegungsprüfungen, Live-Animation und mobiles Liedtextfenster")


if __name__ == "__main__":
    asyncio.run(main())
