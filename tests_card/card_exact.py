"""Genaue Wortzeiten aus der App: Übernahme, Nachladen, Status, Abdeckung in Playlists.

python3 tests_card/card_exact.py OUTDIR
"""
import asyncio
import functools
import http.server
import json
import sys
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")


def serve() -> int:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    port = serve()
    errors = []
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page(viewport={"width": 1400, "height": 700})
        p.on("pageerror", lambda e: errors.append(str(e)))
        await p.clock.install()
        await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html?exact=1&pos=4")
        await p.clock.run_for(1500)
        await p.wait_for_function("window.__card?.shadowRoot?.querySelector('.surface.ready')")
        await p.clock.run_for(1500)
        L = json.loads(await p.evaluate("JSON.stringify(window.__card._s.lyrics)"))
        lines = L["lines"]
        first = next(l for l in lines if l["text"] == "Erste Zeile im Takt")
        assert first.get("exact") and first["t"] == 5310 - 250, first
        assert [w["t"] for w in first["words"]] == [5310, 5700, 6150, 6400] and first["end"] == 7200
        refrain = next(l for l in lines if l["text"].startswith("Refrain"))
        assert refrain.get("exact") and refrain["words"][0]["w"] == "Refrain –" and refrain["words"][0]["t"] == 20480 and len(refrain["words"]) == 4
        third = next(l for l in lines if l["text"] == "Dritte Zeile")
        assert not third.get("exact") and len(third["words"]) == 2      # noch geschätzt
        src = await p.evaluate("window.__card.shadowRoot.querySelector('.lsrc').textContent")
        assert src == "Analyse 2/6", src
        # nach 20 s: neue Wortzeiten werden nachgeladen
        await p.clock.run_for(21000)
        await p.wait_for_timeout(300)
        L = json.loads(await p.evaluate("JSON.stringify(window.__card._s.lyrics)"))
        third = next(l for l in L["lines"] if l["text"] == "Dritte Zeile")
        assert third.get("exact") and third["words"][0]["t"] == 15200, third
        assert await p.evaluate("window.__card.shadowRoot.querySelector('.lsrc').textContent") == "Analyse 3/6"
        await p.screenshot(path=str(OUT / "exact_lyrics.png"))
        # Playlist öffnen: Abdeckung
        await p.evaluate("window.__card.shadowRoot.querySelector('.transport [data-a=\"browse\"]').click()")
        await p.clock.run_for(800)
        await p.evaluate("window.__card.shadowRoot.querySelectorAll('.lib-body .item-main')[0].click()")
        await p.clock.run_for(800)
        await p.wait_for_timeout(300)
        cov = await p.evaluate("(window.__card.shadowRoot.querySelector('.cov') || {}).textContent || ''")
        assert cov.startswith("Liedtext exakt: 15 von 24 Titeln"), cov   # Zahlen der ganzen Playlist
        btn = await p.evaluate("""(() => { const b = window.__card.shadowRoot.querySelector('[data-a="play-pending"]');
          return b ? { hidden: b.hidden, text: b.textContent.trim(), ctx: b.dataset.ctx } : null; })()""")
        assert btn and not btn["hidden"] and btn["text"] == "Noch nicht exakte abspielen (7)" and btn["ctx"].startswith("spotify:playlist:"), btn
        await p.screenshot(path=str(OUT / "exact_coverage.png"))
        await p.evaluate("window.__card.shadowRoot.querySelector('[data-a=\"play-pending\"]').click()")
        await p.clock.run_for(400)
        await p.wait_for_timeout(200)
        call = await p.evaluate("JSON.stringify(window.__calls.filter(c => c[1] === 'call_service' && c[2].service === 'lyrics_play_pending').pop()[2].service_data)")
        assert json.loads(call) == {"context_uri": btn["ctx"]}, call
        toast = await p.evaluate("window.__card.shadowRoot.querySelector('.toast').textContent")
        assert toast.startswith("Spielt 7 Titel ohne exakten Liedtext"), toast
        await b.close()
    print("errors:", errors or "none")
    assert not errors


asyncio.run(main())
