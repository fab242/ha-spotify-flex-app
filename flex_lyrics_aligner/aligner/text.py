"""Sprache erkennen und Liedzeilen in Wörter zerlegen."""
from __future__ import annotations

import re

_DE = set("der die das und ist nicht ich du wir ihr sie es ein eine einen dem den mit auf für von zu im in wie was wenn mein dein sich auch noch nur schon dann aber oder doch hab habe bin bist sind war mir dich mich uns kein keine immer nie wieder".split())
_EN = set("the and is not i you we they it a an to of in on for with my your me be are was were this that what when love all just can will so no oh baby yeah do don't i'm it's".split())
WORD = re.compile(r"[^\s]+")


def words(line: str) -> list[str]:
    """Wörter einer Zeile wie sie angezeigt werden (Satzzeichen bleiben am Wort)."""
    return WORD.findall(line or "")


def spoken(word: str) -> str:
    """Nur die Buchstaben/Ziffern eines Worts – leer bei reinen Satzzeichen oder Notenzeichen."""
    return re.sub(r"[^\w']", "", word, flags=re.UNICODE).strip("'_")


def language(lines: list[str]) -> str:
    """ISO 639-3 für das Ausrichtungsmodell: deu oder eng (sonst eng)."""
    toks = [spoken(w).lower() for line in lines for w in words(line)]
    de = sum(t in _DE for t in toks) + 2 * sum(any(c in t for c in "äöüß") for t in toks)
    en = sum(t in _EN for t in toks)
    return "deu" if de > en else "eng"
