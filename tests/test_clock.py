"""Eine Uhr für die hörbare Position: Anker, Zeitsprünge, Versatz."""
from flex.clock import Anchor, Clock, wall_to_mono

NS = 1_000_000


class Zeit:
    """Steuerbare Uhren: monoton (ns) und Wanduhr (ns), unabhängig voneinander."""

    def __init__(self):
        self.m = 50_000_000_000
        self.w = 1_700_000_000_000 * NS

    def mono(self):
        return self.m

    def wall(self):
        return self.w

    def weiter(self, sek):
        self.m += int(sek * 1e9)
        self.w += int(sek * 1e9)


def bauen(latenz=0.0, offset=0):
    z = Zeit()
    return z, Clock(lambda: latenz, lambda: offset, mono=z.mono, wall=z.wall)


def melden(z, c, uri, pos, speed=1.0):
    return c.update(uri, pos, z.w // NS, speed)


def test_wall_to_mono_ignores_wall_jump():
    ref1 = (1_700_000_000_000_000_000, 50_000_000_000)
    a = wall_to_mono(1_700_000_000_500, ref1) - wall_to_mono(1_700_000_000_000, ref1)
    ref2 = (1_700_000_100_000_000_000, 50_000_000_000)   # Wanduhr um 100 s gesprungen, monoton nicht
    b = wall_to_mono(1_700_000_100_500, ref2) - wall_to_mono(1_700_000_100_000, ref2)
    assert a == b == 500_000_000


def test_anchor_on_pause_seek_track_change():
    z, c = bauen()
    anker = []

    def schritt(uri, pos, speed):
        a = melden(z, c, uri, pos, speed)
        if a:
            anker.append(a)

    schritt("spotify:track:A", 0, 1.0)            # Start
    z.weiter(2)
    schritt("spotify:track:A", 2000, 1.0)         # läuft wie vorhergesagt: kein Anker
    schritt("spotify:track:A", 2000, 0.0)         # Pause
    z.weiter(1)
    schritt("spotify:track:A", 60000, 0.0)        # Spulen auf 60 s
    schritt("spotify:track:B", 0, 0.0)            # neuer Titel
    assert len(anker) == 4
    assert all(isinstance(a, Anchor) for a in anker)
    assert [a.seq for a in anker] == sorted(set(a.seq for a in anker))
    assert anker[0].playing is True
    assert anker[1].playing is False
    assert anker[3].track_uri == "spotify:track:B"
    assert anker[2].heard_ms == 60000


def test_ntp_jump_keeps_position():
    z, c = bauen()
    melden(z, c, "spotify:track:A", 10000)
    vorher = c.now_heard_ms()
    z.w += 3600 * 1_000_000_000      # Wanduhr springt
    z.m += 1_000_000_000             # monoton: 1 s
    assert abs((c.now_heard_ms() - vorher) - 1000) <= 5


def test_periodic_anchor_every_5s():
    z, c = bauen()
    assert melden(z, c, "spotify:track:A", 0) is not None
    z.weiter(4.9)
    assert melden(z, c, "spotify:track:A", 4900) is None
    z.weiter(0.1)
    assert melden(z, c, "spotify:track:A", 5000) is not None


def test_offset_applied_once():
    z, c = bauen(latenz=1000, offset=200)
    a = melden(z, c, "spotify:track:A", 10000)
    assert a.heard_ms == 9200
    assert a.offset_ms == 200
    assert c.now_heard_ms() == 9200
    z.weiter(1)
    assert abs(c.now_heard_ms() - 10200) <= 5


def test_source_ms_without_latency_and_offset():
    z, c = bauen(latenz=1000, offset=200)
    melden(z, c, "spotify:track:A", 10000)
    z.weiter(2)
    assert abs(c.source_ms_at(z.mono()) - 12000) <= 5
    assert abs(c.source_ms_at(z.mono() - 1_000_000_000) - 11000) <= 5   # Vergangenheit
    assert c.now_heard_ms() == c.source_ms_at(z.mono()) - 1000 + 200


def test_paused_position_stands_still_and_as_dict():
    z, c = bauen()
    melden(z, c, "spotify:track:A", 7000, 0.0)
    z.weiter(3)
    assert c.now_heard_ms() == 7000
    d = c.anchor.as_dict()
    assert d["playing"] is False and d["heard_ms"] == 7000 and d["track_uri"] == "spotify:track:A"
    assert set(d) == {"track_uri", "heard_ms", "mono_ns", "wall_ms", "playing", "seq", "offset_ms"}


def test_no_position_gives_none():
    z, c = bauen()
    assert c.now_heard_ms() is None and c.source_ms_at(z.mono()) is None
    melden(z, c, None, None, 0.0)
    assert c.now_heard_ms() is None


def test_soloist_timestamp_in_the_past_is_compensated():
    z, c = bauen()
    c.update("spotify:track:A", 10000, z.w // NS - 500, 1.0)    # Messung war 0,5 s alt
    assert abs(c.source_ms_at(z.mono()) - 10500) <= 5


def _schleife(sprung_s):
    """Echte Schleife: dieselbe Soloist-Meldung (alter Zeitstempel) bei jedem Takt, Wanduhr springt."""
    z, c = bauen()
    ts = z.w // NS
    c.update("spotify:track:A", 10000, ts, 1.0)
    for _ in range(3):
        z.weiter(1)
        assert c.update("spotify:track:A", 10000, ts, 1.0) is None
    vorher, m0 = c.now_heard_ms(), z.m
    z.w += sprung_s * 1_000_000_000      # NTP-Sprung
    z.m += 1_000_000_000
    assert c.update("spotify:track:A", 10000, ts, 1.0) is None, "kein neuer Anker durch Zeitsprung"
    assert abs(c.now_heard_ms() - vorher - 1000) <= 5
    erwartet = 10000 + (z.m - (m0 - 3_000_000_000)) // NS     # nur monotone Zeit seit dem Start
    assert abs(c.source_ms_at(z.m) - erwartet) <= 5


def test_ntp_jump_forward_with_unchanged_report():
    _schleife(3600)


def test_ntp_jump_backward_with_unchanged_report():
    _schleife(-7200)
