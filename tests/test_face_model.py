"""The pinned face model store (brain/vision/facemodel.py) and its fetch tool (tools/fetch_face_models.py).
No network and no model: the downloader is replaced by a fake that serves stand-in bytes under swapped pins."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from brain.limits import FACE_LOCK_MAX_BYTES, FACE_MODEL_MAX_BYTES
from brain.vision import facemodel as fm

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from tools import fetch_face_models as tool  # noqa: E402

FAKE = {name: f"bytes of {name}".encode() for name in fm.PINNED}


@pytest.fixture
def fake_pins(monkeypatch: pytest.MonkeyPatch) -> None:
    pins = {n: (p, len(FAKE[n]), fm.sha256(FAKE[n]), lic) for n, (p, _s, _d, lic) in fm.PINNED.items()}
    monkeypatch.setattr(fm, "PINNED", pins)
    monkeypatch.setattr(tool, "PINNED", pins)


def fake_download(url: str, cap: int) -> bytes:
    for name in fm.PINNED:
        if url.endswith(fm.PINNED[name][0]):
            return FAKE[name]
    raise AssertionError(url)


def test_the_pins_are_the_reviewed_opencv_zoo_files():
    assert fm.PINNED[fm.DETECTOR_FILE][1:3] == (232_589, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")
    assert fm.PINNED[fm.RECOGNIZER_FILE][1:3] == (
        38_696_353, "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79")
    assert all(size < FACE_MODEL_MAX_BYTES for _p, size, _d, _l in fm.PINNED.values())
    assert fm.EMBEDDING_LENGTH == 128
    assert FACE_LOCK_MAX_BYTES > 0


def test_urls_are_https_and_onnx_files_use_the_lfs_media_host():
    assert fm.source_url(fm.DETECTOR_FILE).startswith("https://media.githubusercontent.com/media/opencv/opencv_zoo/")
    assert fm.source_url("LICENSE.sface").startswith("https://raw.githubusercontent.com/opencv/opencv_zoo/")


def test_fetch_installs_then_reports_already_installed(tmp_path: Path, fake_pins: None):
    lines: list[str] = []
    assert tool.fetch(tmp_path, force=False, download=fake_download, out=lines.append) == "installed"
    assert fm.verify_folder(tmp_path / "face").keys() == fm.PINNED.keys()
    assert tool.fetch(tmp_path, force=False, download=fake_download, out=lines.append) == "already installed"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["face"]  # no staging folders left behind


def test_a_download_that_does_not_match_its_pin_installs_nothing(tmp_path: Path, fake_pins: None):
    def bad(url: str, cap: int) -> bytes:
        return b"tampered" if url.endswith("sface_2021dec.onnx") else fake_download(url, cap)

    with pytest.raises(fm.FaceModelError, match="pin says|SHA-256"):
        tool.fetch(tmp_path, force=False, download=bad, out=lambda _m: None)
    assert list(tmp_path.iterdir()) == []


def test_a_changed_file_is_refused_and_force_repairs_it(tmp_path: Path, fake_pins: None):
    tool.fetch(tmp_path, force=False, download=fake_download, out=lambda _m: None)
    (tmp_path / "face" / fm.DETECTOR_FILE).write_bytes(b"edited")
    with pytest.raises(fm.FaceModelError, match="pin says"):
        fm.verify_folder(tmp_path / "face")
    with pytest.raises(fm.FaceModelError, match="--force"):
        tool.fetch(tmp_path, force=False, download=fake_download, out=lambda _m: None)
    assert tool.fetch(tmp_path, force=True, download=fake_download, out=lambda _m: None) == "installed"
    fm.verify_folder(tmp_path / "face")


def test_an_extra_file_or_a_missing_one_is_refused(tmp_path: Path, fake_pins: None):
    tool.fetch(tmp_path, force=False, download=fake_download, out=lambda _m: None)
    folder = tmp_path / "face"
    (folder / "extra.onnx").write_bytes(b"x")
    with pytest.raises(fm.FaceModelError, match="must hold exactly"):
        fm.verify_folder(folder)
    (folder / "extra.onnx").unlink()
    (folder / "LICENSE.yunet").unlink()
    with pytest.raises(fm.FaceModelError, match="must hold exactly"):
        fm.verify_folder(folder)


def test_a_lock_that_disagrees_with_the_pins_is_refused(tmp_path: Path, fake_pins: None):
    tool.fetch(tmp_path, force=False, download=fake_download, out=lambda _m: None)
    lock = tmp_path / "face" / fm.LOCK_NAME
    rec = json.loads(lock.read_text(encoding="utf-8"))
    rec["files"][fm.DETECTOR_FILE]["sha256"] = "0" * 64
    lock.write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(fm.FaceModelError, match="other files or hashes"):
        fm.verify_folder(tmp_path / "face")
    lock.write_text("not json", encoding="utf-8")
    with pytest.raises(fm.FaceModelError, match="not valid JSON"):
        fm.verify_folder(tmp_path / "face")


def test_missing_install_says_how_to_fetch_and_list_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    with pytest.raises(fm.FaceModelError, match="fetch_face_models"):
        fm.verify_folder(tmp_path / "face")
    assert tool.main(["--list", "--dest", str(tmp_path)]) == 1
    assert "not installed" in capsys.readouterr().out


def test_list_succeeds_on_a_good_install(tmp_path: Path, fake_pins: None, capsys: pytest.CaptureFixture[str]):
    tool.fetch(tmp_path, force=False, download=fake_download, out=lambda _m: None)
    assert tool.main(["--list", "--dest", str(tmp_path)]) == 0
    assert "every pinned hash matches" in capsys.readouterr().out


def test_the_http_downloader_refuses_a_non_https_url():
    with pytest.raises(fm.FaceModelError, match="https"):
        tool.http_download("http://example.invalid/x", 10)
