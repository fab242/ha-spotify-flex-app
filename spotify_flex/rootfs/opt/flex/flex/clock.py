"""Eine Uhr für die hörbare Position.

Soloist meldet Position und Zeitstempel (Unix-ms). Die Uhr rechnet den Zeitstempel einmal je Meldung
auf die monotone Uhr um und läuft danach nur noch monoton weiter: ein Sprung der Wanduhr (NTP, Zeitzone)
verschiebt die Position nicht. Daraus entstehen Anker (Position zu einem Zeitpunkt), die an Oberflächen
und HA weitergegeben werden; dort wird nur noch extrapoliert.

Zwei Zeitachsen:
- Quelle (Spotify): Position laut Soloist, ohne Latenz und ohne Versatz (`source_ms_at`).
- hörbar: Quelle − gemessene Latenz (OwnTone/AirPlay) + Nutzerversatz (`now_heard_ms`).
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Callable

PERIODIC_ANCHOR_S = 5.0     # spätestens alle 5 s ein neuer Anker
DEVIATION_MS = 250          # Abweichung zur Vorhersage, ab der neu verankert wird
NS_PER_MS = 1_000_000


def wall_to_mono(wall_ms: int, ref: tuple[int, int]) -> int:
    """Soloist-Zeitstempel (Unix-ms) in CLOCK_MONOTONIC-ns umrechnen; ref = (time_ns(), monotonic_ns()) gleichzeitig."""
    wall_ref, mono_ref = ref
    return mono_ref + (wall_ms * 1_000_000 - wall_ref)


@dataclass(frozen=True)
class Anchor:
    track_uri: str | None
    heard_ms: int | None     # hörbare Position zum Zeitpunkt mono_ns
    mono_ns: int
    wall_ms: int             # Wanduhr zum Zeitpunkt mono_ns (nur zur Anzeige/Weitergabe)
    playing: bool
    seq: int
    offset_ms: int

    def as_dict(self) -> dict:
        return asdict(self)


class Clock:
    def __init__(self, latency: Callable[[], float | None], offset_ms: Callable[[], int],
                 mono: Callable[[], int] = time.monotonic_ns, wall: Callable[[], int] = time.time_ns) -> None:
        self._latency, self._offset = latency, offset_ms
        self._mono, self._wall = mono, wall
        self.anchor: Anchor | None = None
        self._seq = 0
        # Quelle: (uri, Position in ms zum Zeitpunkt mono_ns, mono_ns, Geschwindigkeit)
        self._src: tuple[str | None, int, int, float] | None = None
        self._report: tuple | None = None     # zuletzt eingearbeitete Soloist-Meldung (Cache-Schlüssel)
        self.updated_ns: int | None = None    # monotoner Zeitpunkt der letzten Meldung (für Alterswächter)

    # ------------------------------------------------------------ Quelle
    @property
    def source_uri(self) -> str | None:
        return self._src[0] if self._src else None

    def source_ms_at(self, mono_ns: int) -> int | None:
        """Spotify-Position (Quelle) zum monotonen Zeitpunkt – ohne Latenz, ohne Nutzerversatz."""
        if self._src is None:
            return None
        _, pos, at_ns, speed = self._src
        return round(pos + (mono_ns - at_ns) / NS_PER_MS * speed)

    # ------------------------------------------------------------ Anker
    def _predict(self, mono_ns: int) -> int | None:
        a = self.anchor
        if a is None or a.heard_ms is None:
            return None
        if not a.playing:
            return a.heard_ms
        return a.heard_ms + round((mono_ns - a.mono_ns) / NS_PER_MS)

    def update(self, uri: str | None, position_ms: int | None, timestamp_ms: int | None,
               speed: float) -> Anchor | None:
        """Neue Soloist-Meldung einarbeiten; gibt einen Anker zurück, wenn ein neuer fällig ist."""
        now = self._mono()
        playing = bool(uri) and position_ms is not None and speed > 0
        self.updated_ns = now
        report = (uri, position_ms, timestamp_ms, speed)
        if uri is None or position_ms is None:
            self._src, self._report = None, report
        elif report == self._report and self._src is not None:
            pass    # dieselbe Meldung: Umrechnung nicht mit neuer Wanduhr-Referenz wiederholen (NTP-Sprung)
        else:
            self._report = report
            ref = (self._wall(), now)
            at = wall_to_mono(timestamp_ms, ref) if timestamp_ms is not None else now
            self._src = (uri, int(position_ms), min(at, now), float(speed) if playing else 0.0)
        src = self.source_ms_at(now)
        latency = self._latency()
        offset = int(self._offset() or 0)
        heard = None if src is None else round(src - (latency or 0) + offset)

        a = self.anchor
        reason = (
            a is None
            or a.track_uri != uri
            or a.playing != playing
            or a.offset_ms != offset
            or (now - a.mono_ns) / 1e9 >= PERIODIC_ANCHOR_S
            or (heard is None) != (a.heard_ms is None)
        )
        if not reason and heard is not None:
            pred = self._predict(now)
            reason = pred is None or abs(heard - pred) > DEVIATION_MS
        if not reason:
            return None
        self._seq += 1
        self.anchor = Anchor(uri, heard, now, self._wall() // NS_PER_MS, playing, self._seq, offset)
        return self.anchor

    def now_heard_ms(self) -> int | None:
        """Hörbare Position jetzt – rein monoton vom letzten Anker weitergerechnet."""
        return self._predict(self._mono())

    def now(self) -> tuple[int | None, int]:
        """(hörbare Position, Wanduhr in ms) zum selben Zeitpunkt – für `position_ms`/`position_at`."""
        mono = self._mono()
        return self._predict(mono), self._wall() // NS_PER_MS
