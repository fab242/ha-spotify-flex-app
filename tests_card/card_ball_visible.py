"""Mitsing-Punkt bleibt während des Titels sichtbar; Zeilen bleiben in Textreihenfolge.

python3 tests_card/card_ball_visible.py
"""
import asyncio
import functools
import http.server
import sys
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent

SETUP = """async () => {
  const { appLines } = await import('/spotify_flex/rootfs/opt/flex/integration/spotify_flex_app/www/spotify-flex-flow-card.js');
  window.__appLines = appLines;
  const card = window.__card;
  const w = (s, e) => ({ w: 'x', s, e });
  const lines = appLines([
    { t: 10000, text: 'Erste lange Zeile', words: [w(10250, 10700), w(10800, 11300), w(11400, 12000)] },
    { t: 30000, text: 'Zweite lange Zeile', words: [w(30250, 30700), w(30800, 31300), w(31400, 32000)] },
  ]);
  const L = { lines, text: '', analysis: 'done', app: true };
  card._s.lyrics = L; card._paintLyrics();
  cancelAnimationFrame(card._raf); card._raf = null; card._ballLoop = () => {}; card._lyricTick = () => {};
  const box = card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
  window.__ball = (ms, playing) => {
    let li = -1;
    for (let i = 0; i < L.lines.length; i++) { if (L.lines[i].t <= ms) li = i; else break; }
    box._ballMotion = null;
    card._placeBall(box, L, li, ms, playing);
    const ball = box.querySelector('.ball');
    const [, x, y] = /translate\\(([-\\d.]+)px, ([-\\d.]+)px\\)/.exec(ball.style.transform) || [0, NaN, NaN];
    const centre = (row, k) => {
      const r = box.querySelectorAll('.lyric-line')[row].querySelectorAll('.w')[k].getBoundingClientRect();
      return r.left - box.getBoundingClientRect().left + box.scrollLeft + r.width / 2 - 5;
    };
    return { on: ball.classList.contains('on'), x: +x, y: +y, first: centre(0, 0), last0: centre(0, 2),
      last1: centre(1, 2), sung: box.querySelectorAll('.w.sung').length };
  };
}"""


# Viele Zeilen, Text bis zur Mitte gescrollt, Punkt in einer langen Gesangspause (ohne Hüpfer):
# Abstand Punkt-Mitte zu Wort-Mitte in Bildschirm-Pixeln. Erwartet: waagerecht 0, senkrecht
# Punkt-Oberkante 13 Layout-Pixel über der Wort-Oberkante (mal Zoom).
ZOOMED = """async (zoom) => {
  const card = window.__card;
  card.style.zoom = zoom === 'scale' ? '' : zoom;
  card.style.transform = zoom === 'scale' ? 'scale(0.6)' : '';
  card.style.transformOrigin = '0 0';
  const z = zoom === 'scale' ? 0.6 : Number(zoom);
  const w = (s, e) => ({ w: 'Wort', s, e });
  const raw = [];
  for (let i = 0; i < 30; i++) { const t = 10000 + i * 6000;
    raw.push({ t, text: `Eins Zwei Drei${i}`, words: [w(t + 200, t + 700), w(t + 800, t + 1300), w(t + 1400, t + 1900)] }); }
  const L = { lines: window.__appLines(raw), text: '', analysis: 'done', app: true };
  card._s.lyrics = L; card._paintLyrics();
  cancelAnimationFrame(card._raf); card._raf = null;
  const box = card.shadowRoot.querySelector('.lyrics-panel .lyrics-copy');
  const li = 15, row = box.querySelectorAll('.lyric-line')[li];
  box.scrollTop = row.offsetTop - box.clientHeight / 2;
  box._ballMotion = null;
  card._placeBall(box, L, li, L.lines[li].t + 4000, false);
  const ball = box.querySelector('.ball').getBoundingClientRect();
  const word = row.querySelectorAll('.w')[2].getBoundingClientRect();
  const out = { scroll: box.scrollTop,
    dx: (ball.left + ball.width / 2) - (word.left + word.width / 2),
    dy: (ball.top - word.top) + 13 * z };
  card.style.zoom = ''; card.style.transform = '';
  return out;
}"""


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def main():
    server = serve()
    base = f"http://127.0.0.1:{server.server_address[1]}/tests_card/card_harness.html"
    errors, failed = [], []

    def check(name, ok, info=""):
        if not ok:
            failed.append(f"{name}: {info}")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 660})
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(base + "?pos=1")
        await page.wait_for_function("window.__card?.shadowRoot?.querySelector('.lyrics-panel .ball')")
        await page.evaluate(SETUP)
        ball = lambda ms, playing: page.evaluate("([m, p]) => window.__ball(m, p)", [ms, playing])

        # ── Vorspiel: wartet auf dem ersten Wort, noch nichts als gesungen markiert ──
        for playing in (True, False):
            r = await ball(2000, playing)
            check(f"Vorspiel sichtbar (playing={playing})", r["on"], r)
            check(f"Vorspiel auf erstem Wort (playing={playing})", r["on"] and abs(r["x"] - r["first"]) < 1, r)
            check(f"Vorspiel ohne Markierung (playing={playing})", r["sung"] == 0, r)
        # ── lange Gesangspause: wartet auf dem letzten Wort ──
        for playing in (True, False):
            r = await ball(20000, playing)
            check(f"Pause sichtbar (playing={playing})", r["on"] and abs(r["x"] - r["last0"]) < 1, r)
        # ── nach der letzten Zeile ──
        for playing in (True, False):
            r = await ball(60000, playing)
            check(f"Nach letzter Zeile sichtbar (playing={playing})", r["on"] and abs(r["x"] - r["last1"]) < 1, r)
        # ── pausiert steht der Punkt still, beim Abspielen hüpft er ──
        for name, a, b in (("Vorspiel", 2000, 2175), ("Pause", 20000, 20175), ("Ende", 60000, 60175)):
            still = [(await ball(ms, False))["y"] for ms in (a, b)]
            moving = [(await ball(ms, True))["y"] for ms in (a, b)]
            check(f"{name}: pausiert ruhig", abs(still[0] - still[1]) < 0.5, still)
            check(f"{name}: spielend hüpft", abs(moving[0] - moving[1]) > 1, moving)

        # ── Punkt sitzt auch senkrecht auf dem Wort: gescrollt, ohne und mit Zoom (card_mod `zoom:0.6`) ──
        for zoom in ("1", "0.6", "scale"):
            r = await page.evaluate(ZOOMED, zoom)
            check(f"senkrecht auf dem Wort (zoom={zoom})", abs(r["dy"]) < 1.5, r)
            check(f"waagerecht auf dem Wort (zoom={zoom})", abs(r["dx"]) < 1.5, r)
            check(f"Text gescrollt (zoom={zoom})", r["scroll"] > 100, r)

        # ── ältere App: exakte Zeiten liegen 6,2 s hinter den übrigen -> Textreihenfolge bleibt ──
        order = await page.evaluate("""() => window.__appLines([
          { t: 10000, text: 'zeile0', words: [{ w: 'zeile0', s: 16200, e: 17000 }] },
          { t: 15000, text: 'zeile1' },
          { t: 20000, text: 'zeile2', words: [{ w: 'zeile2', s: 26600, e: 27400 }] },
          { t: 25000, text: 'zeile3' },
          { t: 40000, text: 'zeile4' },
          { t: 41000, text: 'zeile5', words: [{ w: 'zeile5', s: 33000, e: 34000 }] },
        ]).map((l) => ({ text: l.text, t: l.t, end: l.end, words: l.words.map((x) => x.t) }))""")
        texts, times = [l["text"] for l in order], [l["t"] for l in order]
        check("Textreihenfolge", texts == [f"zeile{i}" for i in range(6)], texts)
        check("Zeiten streng steigend", all(a < b for a, b in zip(times, times[1:])), times)
        check("exakte Zeiten unverändert", times[0] == 15950 and times[2] == 26350 and times[5] == 32750, times)
        check("Wörter nicht vor Zeilenbeginn", all(l["words"][0] >= l["t"] for l in order), order)
        check("Zeilenende nach Beginn", all(l["end"] >= l["t"] for l in order), order)

        # ── Worttrennung wie im Aligner: reine Satzzeichen zählen nicht ──
        tok = await page.evaluate("""() => {
          const mk = (text, n) => window.__appLines([{ t: 1000, text,
            words: Array.from({ length: n }, (_, k) => ({ w: 'x', s: 1500 + k * 500, e: 1800 + k * 500 })) }])[0];
          return [['– Hallo du', 2], ['♪ … Hallo – du ♪', 2], ['Hallo\\u00a0du\\tda', 3], ['♪', 0]]
            .map(([t, n]) => { const l = mk(t, n); return { exact: !!l.exact, words: l.words.map((x) => x.w) }; });
        }""")
        check("führender Gedankenstrich", tok[0] == {"exact": True, "words": ["– Hallo", "du"]}, tok[0])
        check("mehrere Zeichen", tok[1] == {"exact": True, "words": ["♪ … Hallo –", "du ♪"]}, tok[1])
        check("geschütztes Leerzeichen und Tab", tok[2] == {"exact": True, "words": ["Hallo", "du", "da"]}, tok[2])
        check("nur Notenzeichen", tok[3]["words"] == ["♪"], tok[3])
        await browser.close()
    server.shutdown()
    for line in failed + errors:
        print("FEHLER", line)
    if failed or errors:
        sys.exit(f"{len(failed)} Prüfungen fehlgeschlagen")
    print("ok")


asyncio.run(main())
