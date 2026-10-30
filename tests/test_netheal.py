import json

from flex import netheal

DEAD = "35.186.224.28"
GW4 = "gew4-spclient.spotify.com"


def _setup(tmp_path, monkeypatch, hosts_text, dns, latency, apresolve=(GW4, "gew1-spclient.spotify.com")):
    """latency: {ip: seconds or None}; unknown IPs answer in 0.05 s."""
    hosts = tmp_path / "hosts"
    hosts.write_text(hosts_text)
    monkeypatch.setattr(netheal, "HOSTS_FILE", hosts)
    monkeypatch.setattr(netheal, "REPORT_FILE", tmp_path / "r.json")
    monkeypatch.setattr(netheal, "_apresolve_hosts", lambda: list(apresolve))
    monkeypatch.setattr(netheal, "_resolve_v4", lambda h: dns.get(h, []))
    monkeypatch.setattr(netheal, "_probe", lambda ip, host, port=443: latency.get(ip, 0.05))
    return hosts


def test_dead_ip_is_pinned_to_working_frontend(tmp_path, monkeypatch):
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.26"], "api.spotify.com": ["35.186.224.24"]}
    hosts = _setup(tmp_path, monkeypatch,
                   "127.0.0.1 localhost\n1.2.3.4 old.spotify.com # spotify-flex-netheal\n", dns, {DEAD: None})
    report = netheal.heal()
    assert report["overrides"] == {GW4: "35.186.224.26"}
    text = hosts.read_text()
    assert "35.186.224.26 gew4-spclient.spotify.com" in text
    assert "old.spotify.com" not in text and "localhost" in text


def test_nothing_changes_when_all_reachable(tmp_path, monkeypatch):
    hosts = _setup(tmp_path, monkeypatch, "127.0.0.1 localhost\n",
                   {"gew1-spclient.spotify.com": ["35.186.224.26"]}, {}, apresolve=("gew1-spclient.spotify.com",))
    monkeypatch.setattr(netheal, "_resolve_v4", lambda h: ["35.186.224.26"])
    assert netheal.heal()["overrides"] == {}
    assert hosts.read_text() == "127.0.0.1 localhost\n"


def test_existing_pin_is_kept_while_it_answers(tmp_path, monkeypatch):
    # .9 comes first in the good list; the old code would switch the pin to it
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.9"], "api.spotify.com": ["35.186.224.31"]}
    hosts = _setup(tmp_path, monkeypatch, f"127.0.0.1 localhost\n35.186.224.31 {GW4} {netheal.MARK}\n",
                   dns, {DEAD: None})
    assert netheal.heal()["overrides"] == {GW4: "35.186.224.31"}
    assert f"35.186.224.31 {GW4}" in hosts.read_text()


def test_pin_is_replaced_only_after_repeated_failures(tmp_path, monkeypatch):
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.9"]}
    hosts = _setup(tmp_path, monkeypatch, f"127.0.0.1 localhost\n35.186.224.31 {GW4} {netheal.MARK}\n",
                   dns, {DEAD: None, "35.186.224.31": None})
    first = netheal.heal()
    assert first["overrides"] == {GW4: "35.186.224.31"}
    assert first["fail_streak"] == {GW4: 1}
    second = netheal.heal()
    assert second["overrides"] == {GW4: "35.186.224.9"}
    assert second["fail_streak"] == {}
    assert f"35.186.224.9 {GW4}" in hosts.read_text()


def test_slow_ip_counts_as_unreachable_and_fastest_candidate_wins(tmp_path, monkeypatch):
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.26"], "api.spotify.com": ["35.186.224.9"],
           "gew3-spclient.spotify.com": ["35.186.224.40"]}
    _setup(tmp_path, monkeypatch, "127.0.0.1 localhost\n", dns,
           {DEAD: None, "35.186.224.26": 1.5, "35.186.224.9": 0.1, "35.186.224.40": netheal.SLOW + 1},
           apresolve=(GW4, "gew1-spclient.spotify.com", "gew3-spclient.spotify.com"))
    report = netheal.heal()
    assert report["overrides"][GW4] == "35.186.224.9"          # fastest, not the first in the list
    assert "gew3-spclient.spotify.com" in {u["host"] for u in report["unreachable"]}


def test_network_down_keeps_hosts_file(tmp_path, monkeypatch):
    before = f"127.0.0.1 localhost\n35.186.224.31 {GW4} {netheal.MARK}\n"
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.26"], "api.spotify.com": ["35.186.224.24"]}
    hosts = _setup(tmp_path, monkeypatch, before, dns, {})
    monkeypatch.setattr(netheal, "_probe", lambda ip, host, port=443: None)
    report = netheal.heal()
    assert report["skipped"] == "network"
    assert report["overrides"] == {GW4: "35.186.224.31"}
    assert hosts.read_text() == before


def test_corrupt_report_is_ignored(tmp_path, monkeypatch):
    dns = {GW4: [DEAD], "gew1-spclient.spotify.com": ["35.186.224.26"]}
    _setup(tmp_path, monkeypatch, "127.0.0.1 localhost\n", dns, {DEAD: None})
    (tmp_path / "r.json").write_text("{kaputt")
    assert netheal.heal()["overrides"] == {GW4: "35.186.224.26"}


class _FakeSock:
    def __init__(self, reply=b"", fail=None):
        self.reply, self.fail, self.sent = reply, fail, b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def settimeout(self, _t):
        pass

    def sendall(self, data):
        self.sent += data

    def recv(self, _n):
        if self.fail:
            raise self.fail
        return self.reply


class _FakeCtx:
    def __init__(self, tls):
        self.tls = tls

    def wrap_socket(self, raw, server_hostname):
        self.tls.server_hostname = server_hostname
        return self.tls


def _patch_net(monkeypatch, tls):
    monkeypatch.setattr(netheal.socket, "create_connection", lambda addr, timeout: _FakeSock())
    monkeypatch.setattr(netheal.ssl, "create_default_context", lambda: _FakeCtx(tls))


def test_probe_accepts_any_http_status(monkeypatch):
    tls = _FakeSock(reply=b"HTTP/1.1 404 Not")
    _patch_net(monkeypatch, tls)
    assert netheal._probe("1.2.3.4", GW4) is not None
    assert tls.server_hostname == GW4
    assert f"Host: {GW4}".encode() in tls.sent


def test_probe_rejects_timeout_and_garbage(monkeypatch):
    _patch_net(monkeypatch, _FakeSock(fail=TimeoutError()))
    assert netheal._probe("1.2.3.4", GW4) is None
    _patch_net(monkeypatch, _FakeSock(reply=b"\x15\x03\x03"))
    assert netheal._probe("1.2.3.4", GW4) is None


def test_access_points_are_never_pinned(tmp_path, monkeypatch):
    import io
    hosts = tmp_path / "hosts"
    hosts.write_text("")
    monkeypatch.setattr(netheal, "HOSTS_FILE", hosts)
    monkeypatch.setattr(netheal, "REPORT_FILE", tmp_path / "r.json")
    payload = {"spclient": ["gew4-spclient.spotify.com:443"], "dealer": ["gew4-dealer.spotify.com:443"],
               "accesspoint": ["ap-gew4.spotify.com:443"]}

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(netheal.urllib.request, "urlopen", lambda url, timeout=0: Resp(json.dumps(payload).encode()))
    found = netheal._apresolve_hosts()
    assert found == ["gew4-spclient.spotify.com", "gew4-dealer.spotify.com"]
