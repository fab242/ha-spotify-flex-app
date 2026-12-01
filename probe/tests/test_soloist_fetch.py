import io
import os
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from soloist_fetch import fetch  # noqa: E402


def _tarball(script: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = script.encode()
        info = tarfile.TarInfo("soloist_release/soloist")
        info.size, info.mode = len(data), 0o755
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _opener(payload: bytes):
    return lambda url, timeout=0: io.BytesIO(payload)


def test_new_version_becomes_current(tmp_path):
    res = fetch(tmp_path, "https://example.invalid/s.tgz", opener=_opener(_tarball("#!/bin/sh\necho soloist 1.2.3\n")))
    assert res["error"] is None
    assert res["version"] == "1.2.3"
    assert os.readlink(tmp_path / "current") == "releases/1.2.3/soloist"
    assert (tmp_path / "releases/1.2.3/fetched_at").exists()


def test_broken_download_keeps_previous(tmp_path):
    fetch(tmp_path, "u", opener=_opener(_tarball("#!/bin/sh\necho soloist 1.2.3\n")))
    res = fetch(tmp_path, "u", opener=_opener(_tarball("#!/bin/sh\nexit 1\n")))
    assert res["error"]
    assert res["kept_previous"] is True
    assert os.readlink(tmp_path / "current") == "releases/1.2.3/soloist"


def test_no_secret_in_output(tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("SOLOIST_KEY", "geheim123")
    res = fetch(tmp_path, "u", opener=_opener(_tarball('#!/bin/sh\necho "soloist 2.0.1 $SOLOIST_KEY"\n')))
    out, err = capfd.readouterr()
    assert "geheim123" not in repr(res) + out + err
    assert res["version"] == "2.0.1"
