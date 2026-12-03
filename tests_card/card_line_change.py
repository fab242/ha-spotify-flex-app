"""Sample the lyrics panel across a line change: ball path and scrolling must be continuous.

python3 tests_card/card_line_change.py [OUTDIR]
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
FRAME_MS = 1000 / 60
MAX_BALL_STEP_PX = 40      # Grundlinie 14–17 px je Bild
MAX_SCROLL_STEP_PX = 20    # Grundlinie höchstens 4 px je Bild


def serve() -> int:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    port = serve()
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page(viewport={"width": 1400, "height": 660})
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        # 40 lines, 3 s apart -> the panel has to scroll at every change
        lines = "\n".join(f"[00:{i * 3:02d}.00]Zeile {i} mit ein paar Worten zum Mitsingen" for i in range(20))
        await p.add_init_script(f"window.__longLrc = {lines!r};")
        await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html?pos=28.6")
        await p.wait_for_function("window.__card?.shadowRoot?.querySelector('.lyrics-panel .lyric-line')")
        samples = await p.evaluate("""async () => {
          const box = window.__card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
          const ball = box.querySelector('.ball');
          const out = [];
          const t0 = performance.now();
          while (performance.now() - t0 < 3200) {
            await new Promise((r) => requestAnimationFrame(r));
            const m = /translate\\(([-\\d.]+)px, ([-\\d.]+)px\\)/.exec(ball.style.transform) || [];
            out.push({ t: Math.round(performance.now() - t0), x: +m[1], y: +m[2], s: box.scrollTop,
                       cur: box.dataset.cur, on: ball.classList.contains('on') });
          }
          return out;
        }""")
        await p.screenshot(path=str(OUT / "line_change_end.png"))
        await b.close()
    samples = [x for x in samples if x["t"] > 150]  # nach dem Einschwingen
    jumps = [(a["t"], round(((b["x"] - a["x"]) ** 2 + ((b["y"] - b["s"]) - (a["y"] - a["s"])) ** 2) ** 0.5))
             for a, b in zip(samples, samples[1:])]
    # je Bild auf 60 Hz umgerechnet: ein ruckelnder (langsamer) Rechner macht größere Schritte, aber keinen Sprung
    per_frame = [j * FRAME_MS / max(FRAME_MS, b["t"] - a["t"]) for (_t, j), a, b in zip(jumps, samples, samples[1:])]
    scroll_steps = [round(b["s"] - a["s"], 1) for a, b in zip(samples, samples[1:]) if b["s"] != a["s"]]
    change = next((s["t"] for a, s in zip(samples, samples[1:]) if s["cur"] != a["cur"]), None)
    visible = all(s["on"] for s in samples)
    print("line change at ms:", change, "| ball always visible:", visible)
    print("largest ball step on screen per frame (px):", max(j for _t, j in jumps),
          "| normalised to 60 Hz:", round(max(per_frame), 1))
    print("top steps:", sorted(jumps, key=lambda x: -x[1])[:4], "line change", change)
    print("scroll frames:", len(scroll_steps), "max step:", max(scroll_steps, default=0))
    print("errors:", errors or "none")

    assert not errors, errors
    assert len(samples) > 20, f"zu wenige Bilder: {len(samples)}"
    assert change is not None, "kein Zeilenwechsel im Messfenster"
    assert visible, "Punkt war zwischendurch unsichtbar"
    # Grundlinie: höchstens ~17 px je Bild; ein Sprung zur nächsten Zeile wäre eine Zeilenhöhe und mehr
    assert max(per_frame) < MAX_BALL_STEP_PX, f"Punkt springt: {max(per_frame):.1f} px je Bild"
    # weiches Scrollen über mehrere Bilder (Grundlinie ~22 Bilder, je höchstens 4 px), kein Sprung
    assert len(scroll_steps) >= 5, f"Scrollen nicht weich: {len(scroll_steps)} Bilder"
    assert max(abs(x) for x in scroll_steps) < MAX_SCROLL_STEP_PX, scroll_steps
    print("ok: Zeilenwechsel stetig")

asyncio.run(main())
