"""Podcasts in der Bibliothek: Suche, Abonnieren/Abo beenden, Folgen mit Fortschritt, Weiterhören, Neueste Folge.

python3 tests_card/card_podcasts.py OUTDIR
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
    errors: list[str] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        for name, w, h in (("wide", 1400, 760), ("phone", 390, 844)):
            p = await browser.new_page(viewport={"width": w, "height": h})
            p.on("pageerror", lambda e: errors.append(str(e)))
            await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html")
            await p.wait_for_function("window.__card?.shadowRoot?.querySelector('.surface.ready')")
            q = lambda sel: f"window.__card.shadowRoot.querySelector('{sel}')"

            async def click(sel):
                await p.evaluate(f"{q(sel)}.click()")
                await p.wait_for_timeout(350)

            async def item(n, sub, act="click"):
                # n-ter Eintrag (0-basiert) in der Liste, unabhängig von Überschriften/Knopfzeilen
                return await p.evaluate(f"window.__card.shadowRoot.querySelectorAll('.lib-body .item')[{n}].querySelector('{sub}').{act}")

            async def text(sel):
                return await p.evaluate(f"({q(sel)} || {{}}).textContent || ''")

            await click('.transport [data-a="browse"]')
            await click('[data-a="tab"][data-tab="shows"]')
            await p.wait_for_timeout(300)
            rows = await p.evaluate("[...window.__card.shadowRoot.querySelectorAll('.lib-body .item-t')].map(e => e.textContent)")
            assert rows[:3] == ["Gespeicherte Folgen", "Lage der Nation", "Gemischtes Hack"], rows
            assert "Podcasts suchen" in await p.evaluate(f"{q('.pl-search-in')}.placeholder")
            await p.screenshot(path=str(OUT / f"{name}_podcasts.png"))

            # Suche: abonnierter Podcast mit Herz, anderer mit „Abonnieren“
            await p.evaluate(f"{q('.pl-search-in')}.value = 'lage'")
            await click('[data-a="pl-search"]')
            found = await p.evaluate("""[...window.__card.shadowRoot.querySelectorAll('.lib-body .item')].slice(0, 2)
              .map(e => ({ t: e.querySelector('.item-t').textContent, saved: !!e.querySelector('.saved-badge') }))""")
            assert found == [{"t": "Lage der Nation", "saved": True}, {"t": "Lanz & Precht", "saved": False}], found
            sub = json.loads(await p.evaluate("JSON.stringify(window.__calls.filter(c => c[1] === 'call_service' && c[2].service === 'search').pop()[2].service_data)"))
            assert sub["types"] == ["show"], sub
            await p.screenshot(path=str(OUT / f"{name}_podcast_search.png"))
            await item(1, '.dots', 'click()'); await p.wait_for_timeout(300)
            menu = await text('.menu')
            assert "Abonnieren" in menu, menu
            await click('.menu [data-a="pl-follow"]')
            assert "abonniert" in await text('.toast'), await text('.toast')
            await click('[data-a="pl-clear"]')

            # Abo beenden aus „Meine Podcasts“
            await item(2, '.dots', 'click()'); await p.wait_for_timeout(300)
            assert "Abo beenden" in await text('.menu')
            await click('.menu [data-a="pl-unfollow"]')
            assert "Abo von „Gemischtes Hack“ beendet" in await text('.toast'), await text('.toast')
            last = json.loads(await p.evaluate("JSON.stringify(window.__calls.filter(c => c[1] === 'call_service' && c[2].service === 'like').pop()[2].service_data)"))
            assert last == {"action": "remove", "uri": "spotify:show:S2"}, last

            # Podcast öffnen: Neueste Folge, Alles, Zufällig; Folgen mit Fortschritt
            await item(1, '.item-main', 'click()'); await p.wait_for_timeout(600)
            pills = await p.evaluate("[...window.__card.shadowRoot.querySelectorAll('.play-row .pill')].map(e => e.textContent.trim())")
            assert pills == ["Neueste Folge", "Alles abspielen", "Zufällig abspielen"], pills
            bars = await p.evaluate("[...window.__card.shadowRoot.querySelectorAll('.ep-bar i')].map(e => e.style.width)")
            assert bars == ["16%", "100%"], bars
            assert "noch 1 Std. 7 Min." in await item(1, '.item-s', 'textContent')
            await p.screenshot(path=str(OUT / f"{name}_podcast_show.png"))

            # Weiterhören: Folge mit Fortschritt startet an der gemerkten Stelle
            await item(1, '.item-main', 'click()'); await p.wait_for_timeout(400)
            play = await p.evaluate("window.__calls.filter(c => c[1] === 'play_media').pop()[2].media_content_id")
            assert play == "spotify:episode:E2|spotify:show:S1;t=754000", play
            assert await p.evaluate(f"{q('.sheet-wrap')}.hidden"), "Fenster blieb offen"
            await click('.transport [data-a="browse"]'); await p.wait_for_timeout(600)
            await item(1, '.dots', 'click()'); await p.wait_for_timeout(300)
            menu = await text('.menu')
            assert "Weiterhören" in menu and "Von vorn" in menu and "Folge merken" in menu, menu
            await p.screenshot(path=str(OUT / f"{name}_podcast_menu.png"))
            await click('.menu [data-a="play"]:nth-of-type(2)')
            play = await p.evaluate("window.__calls.filter(c => c[1] === 'play_media').pop()[2].media_content_id")
            assert play == "spotify:episode:E2|spotify:show:S1", play
            assert await p.evaluate(f"{q('.sheet-wrap')}.hidden"), "Fenster blieb offen"
            await click('.transport [data-a="browse"]'); await p.wait_for_timeout(600)
            await click('[data-a="play"].pill')
            play = await p.evaluate("window.__calls.filter(c => c[1] === 'play_media').pop()[2].media_content_id")
            assert play == "spotify:episode:E1|spotify:show:S1", play
            assert await p.evaluate(f"{q('.sheet-wrap')}.hidden"), "Fenster blieb offen"
            await click('.transport [data-a="browse"]'); await p.wait_for_timeout(600)
            await click('[data-a="play-all"][data-shuffle="1"]')
            calls = await p.evaluate("window.__calls.slice(-3).map(c => c[1] + ':' + JSON.stringify(c[2].shuffle ?? c[2].media_content_id))")
            assert any("show:S1" in c for c in calls) and any("shuffle_set:true" in c for c in calls), calls
            assert await p.evaluate(f"{q('.sheet-wrap')}.hidden"), "Fenster blieb offen"
            await click('.transport [data-a="browse"]'); await p.wait_for_timeout(600)

            # Gespeicherte Folgen
            await click('[data-a="lib-back"]')
            await item(0, '.item-main', 'click()'); await p.wait_for_timeout(500)
            assert await text('.lib-head .sh-title') == "Gespeicherte Folgen"
            assert "Lage der Nation · 1. Sept. 2026" in await text('.lib-body .item-s')
            await p.close()
        await browser.close()
    print("errors:", errors or "none")
    assert not errors


asyncio.run(main())
