"""B3.3 Fix-Runde 1: Abo-Wiederaufnahme der Karte ist je Titel begrenzt.

Der Anker der Harness passt nie zum spielenden Titel (anderes URI-Format, Episode o. Ä.).
Die Karte darf dann höchstens zweimal neu abonnieren und hört danach auf, bis der Titel wechselt.
Die Zeit läuft über page.clock (keine echte Wartezeit).

Aufruf: python3 tests_card/card_sync_watch.py [OUTDIR]
"""
import asyncio
import sys

from playwright.async_api import async_playwright

from card_exact import OUT, serve

MISMATCH = """window.__initialAnchor = { track_uri: 'spotify:episode:NEVER', heard_ms: 1000, mono_ns: 0,
  wall_ms: Date.now(), playing: true, seq: 1, offset_ms: 0 };"""

COUNT = """() => ({ refreshes: window.__refreshes,
  active: window.__subs.filter((s) => s.active).length, total: window.__subs.length })"""


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    port = serve()
    errors = []
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page(viewport={"width": 1400, "height": 700})
        p.on("pageerror", lambda e: errors.append(str(e)))
        await p.clock.install()
        await p.add_init_script(MISMATCH)
        await p.goto(f"http://127.0.0.1:{port}/tests_card/card_harness.html?nobrowse=1")
        await p.clock.run_for(1500)
        await p.wait_for_function("window.__card?._sync?.available === true")
        await p.evaluate("""() => {
          const s = window.__card._sync, orig = s.refresh.bind(s);
          window.__refreshes = 0;
          s.refresh = () => { window.__refreshes += 1; return orig(); };
        }""")

        # 3 Minuten spielen ohne passenden Anker: höchstens 2 Wiederaufnahmen, danach Ruhe
        for _ in range(6):
            await p.clock.run_for(30000)
            c = await p.evaluate(COUNT)
            assert c["refreshes"] <= 2 and c["total"] <= 3 and c["active"] == 1, c
        c = await p.evaluate(COUNT)
        assert c == {"refreshes": 2, "active": 1, "total": 3}, c

        # Titelwechsel (passt wieder nicht): neues Budget von höchstens 2
        await p.evaluate("""() => {
          const h = window.__hass, id = 'media_player.spotify_flex_player', st = h.states[id];
          window.__card.hass = { ...h, states: { ...h.states, [id]: { ...st,
            attributes: { ...st.attributes, media_content_id: 'spotify:track:T2' } } } };
        }""")
        for _ in range(6):
            await p.clock.run_for(30000)
            c = await p.evaluate(COUNT)
            assert c["refreshes"] <= 4 and c["total"] <= 5 and c["active"] == 1, c
        c = await p.evaluate(COUNT)
        assert c == {"refreshes": 4, "active": 1, "total": 5}, c
        await b.close()
    assert not errors, errors
    print("ok: höchstens 2 Wiederaufnahmen je Titel, nach Titelwechsel erneut höchstens 2")


if __name__ == "__main__":
    asyncio.run(main())
