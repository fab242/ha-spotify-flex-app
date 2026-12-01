"""Logformat: einheitlich HH:MM:SS LEVEL logger: Text."""
import io
import logging
import re

from flex import server


def test_log_line_format():
    stream = io.StringIO()
    root = logging.getLogger()
    alte_handler, altes_level = root.handlers[:], root.level
    root.handlers.clear()
    try:
        server.setup_logging(stream)
        logging.getLogger("flex.lyrics").info("Text für die Zeile")
    finally:
        root.handlers[:] = alte_handler
        root.setLevel(altes_level)
    zeile = stream.getvalue().strip()
    assert re.fullmatch(r"\d\d:\d\d:\d\d INFO flex\.lyrics: Text für die Zeile", zeile), zeile
