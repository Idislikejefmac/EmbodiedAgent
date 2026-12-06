"""Card P2-03: the pinned voice-activity model store (brain/voice/vadmodel.py) and its fetch tool
(tools/fetch_vad_model.py). No model, no network: the downloader and pip are replaced by fakes."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from brain.limits import VAD_LOCK_MAX_BYTES, VAD_MODEL_MAX_BYTES, VAD_WHEEL_MAX_BYTES
from brain.voice import vadmodel as vm
from brain.voice.vad import SileroVad, VadUnavailable

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from tools import fetch_vad_model as tool  # noqa: E402


def fake_install(root: Path, *, model: bytes = b"x" * 10, lock: dict[str, object] | None = None) -> Path:
    folder = root / vm.FOLDER
    folder.mkdir(parents=True)
    (folder / vm.MODEL_FILE).write_bytes(model)
    (folder / vm.LICENCE_FILE).write_bytes(b"MIT License\n")
    (root / vm.LOCK_NAME).write_text(json.dumps(lock if lock is not None else vm.lock_record("2026-12-06T00:00:00Z")),
                                     encoding="utf-8")
    return folder


def test_the_pins_are_the_reviewed_silero_6_3_files():
    assert (vm.PACKAGE, vm.VERSION) == ("silero-vad", "6.3")
    assert vm.PINNED[vm.MODEL_FILE][1:] == (2_204_103, "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31")
    assert vm.LICENCE.startswith("MIT")
    assert all(size < VAD_MODEL_MAX_BYTES for _m, size, _s in vm.PINNED.values())


def test_a_missing_model_says_how_to_fetch_it(tmp_path: Path):
    with pytest.raises(vm.VadModelError, match="fetch_vad_model"):
        vm.load_verified_model(tmp_path)
    with pytest.raises(VadUnavailable, match="fetch_vad_model"):
        SileroVad(tmp_path)


def test_a_changed_model_is_refused_before_it_is_loaded(tmp_path: Path):
    fake_install(tmp_path)
    with pytest.raises(vm.VadModelError, match="pin says"):
        vm.load_verified_model(tmp_path)


def test_an_extra_file_or_a_wrong_lock_is_refused(tmp_path: Path):
    folder = fake_install(tmp_path / "a")
    (folder / "model.pt").write_bytes(b"\x80\x04")
    with pytest.raises(vm.VadModelError, match="exactly"):
        vm.load_verified_model(tmp_path / "a")
    bad = vm.lock_record()
    bad["wheel_sha256"] = "0" * 64
    fake_install(tmp_path / "b", lock=bad)
    with pytest.raises(vm.VadModelError, match="different package"):
        vm.load_verified_model(tmp_path / "b")


def test_size_caps_are_checked_before_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_install(tmp_path)
    monkeypatch.setattr(vm, "VAD_LOCK_MAX_BYTES", 10)
    with pytest.raises(vm.VadModelError, match="more than 10"):
        vm.read_lock(tmp_path)
    monkeypatch.setattr(vm, "VAD_LOCK_MAX_BYTES", VAD_LOCK_MAX_BYTES)
    monkeypatch.setattr(vm, "VAD_MODEL_MAX_BYTES", 5)
    with pytest.raises(vm.VadModelError, match="more than 5"):
        vm.load_verified_model(tmp_path)


def make_wheel(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(vm.PINNED[vm.MODEL_FILE][0], b"not the model")
        z.writestr("silero_vad/__init__.py", "raise SystemExit('never run')")
    return path


def test_a_wheel_that_is_not_the_pinned_one_is_refused_and_nothing_is_extracted(tmp_path: Path,
                                                                               monkeypatch: pytest.MonkeyPatch):
    wheel = make_wheel(tmp_path / vm.WHEEL_NAME)
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(vm.VadModelError, match="SHA-256"):
        vm.extract_from_wheel(wheel, dest)
    assert list(dest.iterdir()) == []
    monkeypatch.setattr(vm, "VAD_WHEEL_MAX_BYTES", 16)
    with pytest.raises(vm.VadModelError, match="more than 16"):
        vm.extract_from_wheel(wheel, dest)
    assert VAD_WHEEL_MAX_BYTES > 7_169_709  # the real wheel fits


def test_the_tool_installs_nothing_when_the_download_is_wrong(tmp_path: Path):
    root = tmp_path / "vad"

    def download(folder: Path) -> Path:
        return make_wheel(folder / vm.WHEEL_NAME)

    with pytest.raises(vm.VadModelError):
        tool.fetch(root, force=False, download=download, out=lambda s: None)
    assert list(root.iterdir()) == []  # no model folder, no lock, no temporary folder left behind
    assert tool.main(["--list", "--dest", str(root)]) == 1


def test_the_tool_asks_pip_for_the_one_pinned_wheel_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        (tmp_path / vm.WHEEL_NAME).write_bytes(b"w")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    assert tool.pip_download(tmp_path) == tmp_path / vm.WHEEL_NAME
    (cmd,) = seen
    assert cmd[1:4] == ["-m", "pip", "download"] and "--no-deps" in cmd and "--only-binary=:all:" in cmd
    assert cmd[-1] == "silero-vad==6.3"
    (tmp_path / "extra.whl").write_bytes(b"w")
    with pytest.raises(vm.VadModelError, match="not exactly"):
        tool.pip_download(tmp_path)
