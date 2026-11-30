"""Zurücksetzen: gespeicherte Ergebnisse löschen, nur mit genauer Bestätigung."""
import pytest

from aligner.service import AlignError, Service, Store
from test_logic import DUR, BurstAligner, lrc, song
from test_sessions import listen, work_off


def _stored(svc: Service, tid: str) -> None:
    listen(svc, tid, song())
    work_off(svc)
    assert svc.store.get(tid)


def test_reset_needs_exact_confirmation(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    _stored(svc, "TRESET0001")
    for bad in (None, "", "reset", "RESET "):
        with pytest.raises(AlignError) as err:
            svc.reset(["TRESET0001"], bad)
        assert err.value.status == 400
    assert svc.store.get("TRESET0001")                        # nichts gelöscht


def test_reset_deletes_stored_result_and_counts_missing(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    _stored(svc, "TRESET0002")
    res = svc.reset(["TRESET0002", "TNIEGEHOERT"], "RESET")
    assert res == {"deleted": 1, "missing": 1, "sessions": 0}
    assert svc.store.get("TRESET0002") is None


def test_reset_discards_running_session_without_saving_it(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    listen(svc, "TRESET0003", song())                          # Sitzung mit offener Arbeit
    svc.step()
    res = svc.reset(["TRESET0003"], "RESET")
    assert res["sessions"] == 1
    work_off(svc)
    assert "TRESET0003" not in svc.sessions and svc.store.get("TRESET0003") is None


def test_reset_rejects_empty_list_invalid_id_and_more_than_500_ids(tmp_path):
    svc = Service(Store(tmp_path), None, BurstAligner())
    with pytest.raises(AlignError):
        svc.reset([], "RESET")
    with pytest.raises(AlignError):
        svc.reset(["../etc"], "RESET")
    with pytest.raises(AlignError):
        svc.reset([f"T{i:09d}" for i in range(501)], "RESET")


def test_http_reset_without_confirmation_is_400_and_deletes_nothing(tmp_path):
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from aligner.server import build_app

    svc = Service(Store(tmp_path), None, BurstAligner())
    _stored(svc, "TRESET0009")

    async def run():
        async with TestClient(TestServer(build_app(svc))) as c:
            bad = await c.post("/reset", json={"ids": ["TRESET0009"]})
            ok = await c.post("/reset", json={"ids": ["TRESET0009"], "confirm": "RESET"})
            return bad.status, ok.status, await ok.json()

    bad, ok, body = asyncio.run(run())
    assert bad == 400 and ok == 200 and body["deleted"] == 1
