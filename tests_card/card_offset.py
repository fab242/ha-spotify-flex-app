"""Regressionstest: Liedtext-Feinkorrektur nur bei zeitcodierten, nicht exakten Lyrics.

Aufruf: python3 tests_card/card_offset.py
"""
import asyncio
import functools
import http.server
import threading
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def check(browser, base, query, hidden, mobile=False, custom=False):
    width = 500 if mobile else 1400
    page = await browser.new_page(viewport={"width": width, "height": 750})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    if custom:
        await page.add_init_script("window.__custom = 'Eigener Liedtext ohne Zeitstempel'")
    await page.goto(base + query)
    await page.wait_for_function(
        "window.__card?.shadowRoot?.querySelector('.surface.ready')"
    )
    if "idle=1" not in query:
        await page.wait_for_function(
            "window.__card?._s?.lyrics && !window.__card._s.lyrics.loading"
        )
    if mobile:
        await page.evaluate(
            """window.__card.shadowRoot.querySelector(
              '.transport [data-a="lyrics"]').click()"""
        )
    selector = ".sheet .offset" if mobile else ".lyrics-bar .offset"
    result = await page.evaluate(
        """selector => {
          const element = window.__card.shadowRoot.querySelector(selector);
          return element ? element.hidden : null;
        }""",
        selector,
    )
    assert result is hidden, (
        f"{query} mobile={mobile}: offset.hidden={result}, erwartet {hidden}"
    )
    assert not errors, f"{query}: {errors}"
    await page.close()


async def main():
    server = serve()
    base = f"http://127.0.0.1:{server.server_address[1]}/tests_card/card_harness.html"
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            await check(browser, base, "?nobrowse=1", hidden=False)
            await check(browser, base, "?exact=1", hidden=True)
            await check(browser, base, "?exact=1&nolyrics=1", hidden=True)
            await check(browser, base, "?exact=1&nolyrics=1", hidden=True, custom=True)
            await check(browser, base, "?idle=1&nobrowse=1", hidden=True)
            await check(browser, base, "?nobrowse=1&cw=500", hidden=False, mobile=True)
            await check(browser, base, "?exact=1&cw=500", hidden=True, mobile=True)
            await browser.close()
    finally:
        server.shutdown()
    print("ok: 7 Fälle, inklusive mobilem Liedtextfenster")


if __name__ == "__main__":
    asyncio.run(main())
