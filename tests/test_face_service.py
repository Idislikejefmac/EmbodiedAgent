"""The face service (card P3-02: brain/vision/faceservice.py, opencvface.py, facesheet.py, `face-sheet`, [faces] config).
Synthetic images only (noise and flat arrays), never a real face, never the network. The real-model tests are skipped
with a reason when OpenCV or the models are absent."""

from __future__ import annotations

import dataclasses
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from brain import __main__ as cli
from brain.config import FACE_BACKENDS, ConfigError, parse_config
from brain.limits import (FACES_PER_IMAGE_MAX, FACE_BLUR_MIN, FACE_BRIGHTNESS_MAX, FACE_BRIGHTNESS_MIN,
                          FACE_DETECT_COARSE_EDGE_LARGE_PX, FACE_DETECT_COARSE_EDGE_SMALL_PX,
                          FACE_DETECT_ONE_PASS_EDGE_PX, FACE_DETECT_TRUSTED_MAX_PX, FACE_EMBED_MEDIAN_MAX_MS,
                          FACE_EMBED_NORM_MIN, FACE_FRONTAL_MIN, FACE_IMAGE_FILE_MAX_BYTES, FACE_IMAGE_MAX_PIXELS,
                          FACE_LANDMARK_MARGIN, FACE_MERGE_CONTAINED, FACE_MERGE_IOU, FACE_MIN_WIDTH_PX,
                          FACE_QUALITY_CROP_PX, FACE_ROTATION_COS_MIN, FACE_ROTATION_TEST_DEG, FACE_SHEET_COLUMNS,
                          FACE_SHEET_MAX_IMAGES, FACE_SHEET_TILE_PX, FACE_YAW_OFFSET_MAX_RATIO)
from brain.vision import faceservice as fs
from brain.vision import facesheet as sheet
from brain.vision import opencvface as ocv
from brain.vision.faceservice import (ERROR, LOW_QUALITY, OK, TOO_SMALL, FakeBackend, FaceBackend, FaceBox,
                                      FaceDetection, FaceService, FaceServiceError, frontal_landmarks)

REPO = Path(__file__).resolve().parent.parent
MODELS = REPO / "data" / "models" / "face"
rng = np.random.default_rng(7)


def noise(h: int = 480, w: int = 640, lo: int = 0, hi: int = 256) -> np.ndarray:
    return rng.integers(lo, hi, (h, w, 3), dtype=np.uint8)


def blocks(h: int = 480, w: int = 640, lo: int = 0, hi: int = 256, size: int = 6) -> np.ndarray:
    """Random flat squares: sharp detail that is not pixel noise (which the blur measure takes out)."""
    small = rng.integers(lo, hi, (h // size + 1, w // size + 1, 3), dtype=np.uint8)
    return np.asarray(small.repeat(size, 0).repeat(size, 1)[:h, :w])


def box_blur(img: np.ndarray, k: int) -> np.ndarray:
    """A k x k mean blur by shifting and averaging (numpy only)."""
    out = np.zeros(img.shape, dtype=np.float32)
    pad = np.pad(img.astype(np.float32), ((k, k), (k, k), (0, 0)), mode="edge")
    for dy in range(k):
        for dx in range(k):
            out += pad[dy:dy + img.shape[0], dx:dx + img.shape[1]]
    return np.asarray(out / (k * k), dtype=np.uint8)


def det(w: int = 100, h: int = 120, x: int = 200, y: int = 100, score: float = 0.9, marks: Any = None) -> FaceDetection:
    return FaceDetection(FaceBox(x, y, w, h), marks if marks is not None else frontal_landmarks(x, y, w, h), score)


def service(*dets: FaceDetection, **kw: Any) -> tuple[FaceService, FakeBackend]:
    backend = FakeBackend(list(dets), **kw)
    return FaceService(backend), backend


# ---- the interface and the fake -----------------------------------------------------------------------------------

def test_the_fake_backend_meets_the_interface_and_a_clear_face_gets_a_unit_embedding():
    svc, backend = service(det())
    assert isinstance(backend, FaceBackend)
    a = svc.analyse(blocks())
    assert (len(a.faces), a.extra, a.invalid) == (1, 0, 0)
    f = a.faces[0]
    assert f.status == OK and f.reason == "" and f.embedding is not None
    assert f.embedding.dtype == np.float32 and f.embedding.shape == (128,)
    assert abs(float(np.linalg.norm(f.embedding)) - 1.0) < 1e-5
    assert f.box == FaceBox(200, 100, 100, 120) and len(f.landmarks) == 5 and f.quality.score > 0.5
    assert backend.embed_calls == 1


def test_the_service_is_deterministic_for_one_input():
    svc, _ = service(det(), vectors=[np.arange(1, 129, dtype=np.float32)])
    img = blocks()
    a, b = svc.analyse(img).faces[0], svc.analyse(img).faces[0]
    assert a.embedding is not None and b.embedding is not None and np.array_equal(a.embedding, b.embedding)
    assert a.quality == b.quality


def test_bad_images_are_refused():
    svc, _ = service(det())
    for bad in (None, b"bytes", np.zeros((10, 10), np.uint8), np.zeros((10, 10, 3), np.float32),
                np.zeros((0, 10, 3), np.uint8), np.zeros((10, 10, 4), np.uint8)):
        with pytest.raises(FaceServiceError):
            svc.analyse(bad)  # type: ignore[arg-type]


# ---- the size floor (step 5) --------------------------------------------------------------------------------------

def test_a_face_one_pixel_under_the_minimum_width_is_too_small_and_at_the_limit_it_is_embedded():
    svc, backend = service(det(w=FACE_MIN_WIDTH_PX - 1, h=120))
    f = svc.analyse(blocks()).faces[0]
    assert f.status == TOO_SMALL and f.embedding is None and str(FACE_MIN_WIDTH_PX) in f.reason and backend.embed_calls == 0
    svc2, _ = service(det(w=FACE_MIN_WIDTH_PX, h=120))
    f2 = svc2.analyse(blocks()).faces[0]
    assert f2.status == OK and f2.embedding is not None


# ---- the quality floor (step 4) -----------------------------------------------------------------------------------

def test_a_blurred_face_is_low_quality_with_no_embedding():
    svc, backend = service(det())
    f = svc.analyse(box_blur(blocks(), 15)).faces[0]
    assert f.status == LOW_QUALITY and f.reason == "blurred" and f.embedding is None and f.quality.blur < FACE_BLUR_MIN
    assert backend.embed_calls == 0


def test_quality_falls_as_the_blur_grows_and_the_light_goes():
    d = det()
    base = blocks()
    scores = [fs.measure_quality(box_blur(base, k) if k > 1 else base, d).score for k in (1, 2, 3, 5, 15)]
    assert scores == sorted(scores, reverse=True) and scores[0] > 0.8 and scores[-1] < 0.1
    blurs = [fs.measure_quality(box_blur(base, k) if k > 1 else base, d).blur for k in (1, 2, 3, 5, 15)]
    assert blurs == sorted(blurs, reverse=True)
    dark = [fs.measure_quality((base // m).astype(np.uint8), d).score for m in (1, 2, 4, 8)]
    assert dark == sorted(dark, reverse=True)


def test_too_dark_and_too_bright_faces_are_refused():
    svc, _ = service(det())
    dark = svc.analyse(blocks(lo=0, hi=int(2 * FACE_BRIGHTNESS_MIN) - 20)).faces[0]
    assert dark.status == LOW_QUALITY and dark.reason == "too dark" and dark.embedding is None
    bright = svc.analyse(blocks(lo=int(2 * FACE_BRIGHTNESS_MAX) - 256 + 20, hi=256)).faces[0]
    assert bright.status == LOW_QUALITY and bright.reason == "too bright" and bright.embedding is None
    assert FACE_BRIGHTNESS_MIN < 128 < FACE_BRIGHTNESS_MAX


def test_a_turned_or_upside_down_face_is_refused_and_a_frontal_one_scores_high():
    x, y, w, h = 200, 100, 100, 120
    front = frontal_landmarks(x, y, w, h)
    assert fs.frontalness(front) > 0.95
    turned = list(front)
    turned[2] = (x + 0.85 * w, y + 0.58 * h)  # the nose far off the eye line's middle
    turned[3], turned[4] = (x + 0.70 * w, y + 0.78 * h), (x + 0.95 * w, y + 0.78 * h)
    assert fs.frontalness(tuple(turned)) < FACE_FRONTAL_MIN
    svc, _ = service(det(marks=tuple(turned)))
    f = svc.analyse(blocks()).faces[0]
    assert f.status == LOW_QUALITY and f.reason == "turned away" and f.embedding is None
    flipped = tuple((px, 2 * (y + h / 2) - py) for px, py in front)
    assert fs.frontalness(flipped) == 0.0
    assert FACE_YAW_OFFSET_MAX_RATIO > 0 and FACE_QUALITY_CROP_PX == 112


def test_laplacian_variance_is_zero_for_a_flat_picture_and_ignores_tiny_ones():
    assert fs.laplacian_variance(np.full((20, 20), 90.0, np.float32)) == 0.0
    assert fs.laplacian_variance(np.zeros((2, 2), np.float32)) == 0.0
    assert fs.laplacian_variance(rng.random((20, 20)).astype(np.float32) * 255) > 1000


# ---- what the backend says is not trusted -------------------------------------------------------------------------

def test_invalid_detections_are_dropped_and_counted_never_embedded():
    good = det()
    nan_box = FaceDetection(FaceBox(10, 10, 80, 80), ((float("nan"), 1.0),) + frontal_landmarks(10, 10, 80, 80)[1:], 0.9)
    bad = [FaceDetection(FaceBox(10, 10, -5, 80), frontal_landmarks(10, 10, 80, 80), 0.9),
           FaceDetection(FaceBox(600, 10, 80, 80), frontal_landmarks(600, 10, 80, 80), 0.9),  # outside a 640 wide image
           FaceDetection(FaceBox(10, 10, 80, 80), frontal_landmarks(10, 10, 80, 80), 1.5),
           FaceDetection(FaceBox(10, 10, 80, 80), frontal_landmarks(10, 10, 80, 80), float("nan")),
           FaceDetection(FaceBox(10, 10, 80, 80), frontal_landmarks(10, 10, 80, 80)[:4], 0.9),
           FaceDetection(FaceBox(10, 10, 80, 80), ((5000.0, 5000.0),) * 5, 0.9),  # landmarks far from the box
           nan_box]
    svc, backend = service(good, *bad)
    a = svc.analyse(blocks())
    assert len(a.faces) == 1 and a.invalid == len(bad) and backend.embed_calls == 1
    assert FACE_LANDMARK_MARGIN > 0


def test_many_faces_are_cut_to_the_cap_most_confident_first_and_counted():
    dets = [det(w=80, h=100, x=(i % 7) * 85, y=(i // 7) * 110, score=0.5 + i / 1000) for i in range(FACES_PER_IMAGE_MAX + 7)]
    svc, _ = service(*dets)
    a = svc.analyse(blocks())
    assert len(a.faces) == FACES_PER_IMAGE_MAX and a.extra == 7
    scores = [f.detect_score for f in a.faces]
    assert scores == sorted(scores, reverse=True) and scores[0] == pytest.approx(0.5 + (FACES_PER_IMAGE_MAX + 6) / 1000)


@pytest.mark.parametrize("vector", [np.full(128, np.nan), np.full(128, np.inf), np.zeros(128), np.full(128, FACE_EMBED_NORM_MIN / 1000),
                                    np.ones(127), np.ones(129), "abc", None])
def test_a_bad_embedding_gives_an_error_result_not_a_vector(vector):
    svc, _ = service(det(), vectors=[vector])
    f = svc.analyse(blocks()).faces[0]
    assert f.status == ERROR and f.embedding is None and f.reason


def test_embeddings_of_any_length_norm_or_dtype_are_made_unit_length():
    for raw in (np.full(128, 0.5), np.full(128, 7, dtype=np.int64), np.full(128, 1e-2, np.float32)):
        v = fs.clean_embedding(raw, 128)
        assert v.dtype == np.float32 and abs(float(np.linalg.norm(v)) - 1.0) < 1e-5


def test_a_backend_that_raises_is_one_line_for_the_detector_and_one_bad_face_for_the_embedder():
    class Broken(FakeBackend):
        def detect(self, image: np.ndarray) -> list[FaceDetection]:
            raise RuntimeError("secret pixels")

    with pytest.raises(FaceServiceError) as e:
        FaceService(Broken()).analyse(blocks())
    assert "RuntimeError" in str(e.value) and "secret" not in str(e.value)

    class BadEmbed(FakeBackend):
        def embed(self, image: np.ndarray, face: FaceDetection) -> np.ndarray:
            raise RuntimeError("secret pixels")

    f = FaceService(BadEmbed([det()])).analyse(blocks()).faces[0]
    assert f.status == ERROR and "secret" not in f.reason and f.embedding is None


def test_the_service_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    service(det())[0].analyse(blocks())
    assert list(tmp_path.iterdir()) == []


# ---- config and the backend choice --------------------------------------------------------------------------------

def test_the_backend_defaults_to_opencv_and_anything_else_stops_the_brain():
    assert FACE_BACKENDS == ("opencv",)
    assert parse_config({}, source="t").faces.backend == "opencv"
    assert parse_config({"faces": {"backend": "opencv"}}, source="t").faces.backend == "opencv"
    for bad in ({"faces": {"backend": "insightface"}}, {"faces": {"backend": "OpenCV"}}, {"faces": {"engine": "opencv"}},
                {"faces": {"backend": 1}}, {"face": {"backend": "opencv"}}):
        with pytest.raises(ConfigError):
            parse_config(bad, source="t")
    with pytest.raises(FaceServiceError, match="only 'opencv'"):
        ocv.load_backend("insightface", MODELS)


def test_missing_models_and_a_missing_opencv_are_clear_errors(tmp_path, monkeypatch):
    with pytest.raises(FaceServiceError, match="fetch_face_models"):
        ocv.OpenCvBackend(tmp_path / "nothing")
    monkeypatch.setattr(ocv, "verify_folder", lambda folder: {})
    monkeypatch.setitem(__import__("sys").modules, "cv2", None)
    with pytest.raises(FaceServiceError, match="vision"):
        ocv.OpenCvBackend(tmp_path)


# ---- reading pictures ---------------------------------------------------------------------------------------------

def png_header(w: int, h: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


def jpeg_header(w: int, h: int) -> bytes:
    return b"\xff\xd8" + b"\xff\xe0\x00\x04ab" + b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 3) + b"\x00" * 3


def test_sizes_are_read_from_headers_and_oversize_or_odd_pictures_are_refused_before_decoding():
    assert ocv.header_size(png_header(640, 480)) == (640, 480)
    assert ocv.header_size(jpeg_header(1280, 720)) == (1280, 720)
    for bomb in (png_header(20000, 20000), jpeg_header(20000, 20000)):
        with pytest.raises(FaceServiceError, match="pixel limit"):
            ocv.decode_image(bomb)
    with pytest.raises(FaceServiceError):
        ocv.header_size(b"")
    with pytest.raises(FaceServiceError):
        ocv.header_size(b"GIF89a....")
    with pytest.raises(FaceServiceError, match="byte limit"):
        ocv.decode_image(b"\xff\xd8" + b"\0" * FACE_IMAGE_FILE_MAX_BYTES)
    assert FACE_IMAGE_MAX_PIXELS >= 12_000_000


def test_a_truncated_picture_is_one_line():
    pytest.importorskip("cv2")
    with pytest.raises(FaceServiceError):
        ocv.decode_image(jpeg_header(64, 64))


# ---- the contact sheet --------------------------------------------------------------------------------------------

def write_png(path: Path, img: np.ndarray) -> None:
    import cv2

    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())


def test_the_sheet_reads_a_folder_in_place_and_writes_one_jpeg_into_a_new_folder(tmp_path):
    pytest.importorskip("cv2")
    pics = tmp_path / "pics"
    pics.mkdir()
    for i in range(7):
        write_png(pics / f"p{i}.png", blocks(120, 160))
    (pics / "notes.txt").write_text("x")
    (pics / "sub").mkdir()
    before = {p.name: p.read_bytes() for p in pics.iterdir() if p.is_file()}
    svc = FaceService(FakeBackend([det(w=60, h=70, x=20, y=10)]))
    lines: list[str] = []
    report = sheet.make_sheet(svc, pics, tmp_path / "data", out=lines.append)
    assert (report.pictures, report.skipped, report.faces, report.with_face) == (7, 2, 7, 7)
    assert report.sheet is not None and report.sheet.parent.parent == tmp_path / "data" and report.sheet.name == "contact_sheet.jpg"
    assert [p.name for p in report.sheet.parent.iterdir()] == ["contact_sheet.jpg"]
    assert {p.name: p.read_bytes() for p in pics.iterdir() if p.is_file()} == before  # the pictures were only read
    assert len(lines) == 7 and all("1 face(s): ok" in line for line in lines)
    import cv2

    img = cv2.imdecode(np.fromfile(report.sheet, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape == (2 * (FACE_SHEET_TILE_PX + 28), FACE_SHEET_COLUMNS * FACE_SHEET_TILE_PX, 3)
    text = "\n".join(sheet.summary_lines(report))
    assert "delete" in text and str(report.sheet) in text and "7 faces" in text


def test_the_sheet_refuses_an_empty_or_missing_folder_and_skips_unreadable_pictures(tmp_path):
    pytest.importorskip("cv2")
    svc = FaceService(FakeBackend([]))
    with pytest.raises(FaceServiceError, match="missing"):
        sheet.make_sheet(svc, tmp_path / "nope", tmp_path / "data")
    (tmp_path / "empty").mkdir()
    with pytest.raises(FaceServiceError, match="no JPEG or PNG"):
        sheet.make_sheet(svc, tmp_path / "empty", tmp_path / "data")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "a.jpg").write_bytes(b"not a picture")
    with pytest.raises(FaceServiceError, match="no picture could be used"):
        sheet.make_sheet(svc, bad, tmp_path / "data")
    assert not (tmp_path / "data").exists()  # nothing written when nothing was usable
    write_png(bad / "b.png", noise(60, 80))
    lines: list[str] = []
    report = sheet.make_sheet(svc, bad, tmp_path / "data", out=lines.append)
    assert (report.pictures, report.unreadable, report.faces) == (1, 1, 0) and any("not used" in x for x in lines)


def test_the_sheet_lists_at_most_the_cap_and_skips_links(tmp_path):
    pics = tmp_path / "pics"
    pics.mkdir()
    for i in range(FACE_SHEET_MAX_IMAGES + 3):
        (pics / f"{i:04d}.jpg").write_bytes(b"x")
    listed, skipped = sheet.list_pictures(pics)
    assert len(listed) == FACE_SHEET_MAX_IMAGES and skipped == 3
    try:
        (tmp_path / "link").symlink_to(pics, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links cannot be made here")
    with pytest.raises(FaceServiceError, match="link"):
        sheet.list_pictures(tmp_path / "link")


def cli_config(tmp_path: Path) -> Any:
    from brain.config import load_config

    cfg = load_config()
    return dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, data_dir=tmp_path))


def test_the_face_sheet_command_refuses_a_missing_folder_or_models_in_one_line(tmp_path, capsys):
    cfg = cli_config(tmp_path)
    parser = cli.build_parser(cfg)
    with pytest.raises(SystemExit):
        parser.parse_args(["face-sheet"])
    capsys.readouterr()
    args = parser.parse_args(["face-sheet", "--folder", str(tmp_path / "nope")])
    assert cli.face_sheet(args, cfg) == cli.EXIT_REFUSED
    out = capsys.readouterr().out
    assert out.startswith("face-sheet: ") and len(out.strip().splitlines()) == 1


# ---- the real models (skipped when OpenCV or the models are absent) -----------------------------------------------

needs_models = pytest.mark.skipif(not MODELS.is_dir(), reason="the face models are not installed on this machine")


def fabricated(box: FaceBox) -> FaceDetection:
    marks = frontal_landmarks(box.x, box.y, box.w, box.h)
    row = np.array([box.x, box.y, box.w, box.h, *[v for p in marks for v in p], 0.99], dtype=np.float32)
    return FaceDetection(box, marks, 0.99, row)


def smooth_texture() -> np.ndarray:
    import cv2

    img = cv2.GaussianBlur(noise(), (0, 0), 3)
    return np.asarray(cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX), dtype=np.uint8)


@needs_models
def test_the_real_backend_loads_finds_no_face_in_noise_and_embeds_128_unit_floats():
    pytest.importorskip("cv2")
    backend = ocv.load_backend("opencv", MODELS)
    assert isinstance(backend, FaceBackend) and backend.name == "opencv" and backend.embed_dim == 128
    svc = FaceService(backend)
    a = svc.analyse(smooth_texture())
    assert a.faces == [] and a.invalid == 0
    vec = fs.clean_embedding(backend.embed(smooth_texture(), fabricated(FaceBox(220, 120, 160, 200))), 128)
    assert vec.shape == (128,) and abs(float(np.linalg.norm(vec)) - 1.0) < 1e-5


@needs_models
def test_the_same_picture_twice_gives_the_same_embedding_and_a_slight_rotation_stays_close():
    pytest.importorskip("cv2")
    backend = ocv.load_backend("opencv", MODELS)
    img = smooth_texture()
    d = fabricated(FaceBox(220, 120, 160, 200))
    e0 = fs.clean_embedding(backend.embed(img, d), 128)
    assert float(e0 @ fs.clean_embedding(backend.embed(img, d), 128)) > 0.9999
    for deg in (-FACE_ROTATION_TEST_DEG, FACE_ROTATION_TEST_DEG / 2, FACE_ROTATION_TEST_DEG):
        c = ocv.rotation_cosine(backend, img, d, deg)
        assert c >= FACE_ROTATION_COS_MIN and ocv.rotation_ok(c)
    assert not ocv.rotation_ok(FACE_ROTATION_COS_MIN - 0.01)


@needs_models
def test_time_per_640x480_image_is_under_the_plan_limit():
    import time

    pytest.importorskip("cv2")
    backend = ocv.load_backend("opencv", MODELS)
    svc = FaceService(backend)
    img = smooth_texture()
    d = fabricated(FaceBox(220, 120, 160, 200))
    svc.analyse(img)
    backend.embed(img, d)  # warm up
    times = []
    for _ in range(15):
        t0 = time.perf_counter()
        svc.analyse(img)  # detection and quality
        backend.embed(img, d)  # plus one face's alignment and embedding
        times.append((time.perf_counter() - t0) * 1000)
    median = sorted(times)[len(times) // 2]
    print(f"face service, 640x480: median {median:.1f} ms, worst {max(times):.1f} ms")
    assert median <= FACE_EMBED_MEDIAN_MAX_MS


@needs_models
def test_a_changed_model_file_is_refused(tmp_path):
    pytest.importorskip("cv2")
    import shutil

    copy = tmp_path / "face"
    shutil.copytree(MODELS, copy)
    victim = copy / "face_detection_yunet_2023mar.onnx"
    victim.write_bytes(victim.read_bytes()[:-1] + b"\x00")
    with pytest.raises(FaceServiceError, match="pin|SHA-256"):
        ocv.OpenCvBackend(copy)


# ---- blur with noise (audit M4) -----------------------------------------------------------------------------------

def drawn_face(width: int, blur: float = 0.0, noise_sd: float = 0.0, soften: float = 6.0) -> np.ndarray:
    """A synthetic cartoon face `width` px wide on a plain ground (no real face), with a margin of width / 8."""
    cv2 = pytest.importorskip("cv2")
    img = np.full((800, 600, 3), (90, 110, 100), np.uint8)
    cv2.ellipse(img, (300, 400), (230, 300), 0, 0, 360, (140, 170, 215), -1)
    cv2.ellipse(img, (300, 190), (250, 140), 0, 180, 360, (30, 40, 60), -1)
    for x in (205, 395):
        cv2.ellipse(img, (x, 340), (55, 28), 0, 0, 360, (225, 225, 230), -1)
        cv2.circle(img, (x, 340), 24, (60, 50, 40), -1)
        cv2.circle(img, (x, 340), 11, (10, 10, 10), -1)
        cv2.ellipse(img, (x, 295), (70, 22), 0, 190, 350, (40, 55, 80), 14)
    cv2.line(img, (300, 350), (280, 470), (100, 130, 180), 10)
    cv2.ellipse(img, (300, 475), (45, 20), 0, 0, 180, (90, 115, 165), 9)
    cv2.ellipse(img, (300, 560), (95, 32), 0, 0, 360, (90, 90, 180), -1)
    cv2.line(img, (210, 560), (390, 560), (50, 50, 110), 7)
    img = cv2.GaussianBlur(img, (0, 0), soften)
    s = width / 460.0
    img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    out = img.astype(np.float32)
    if blur:
        out = cv2.GaussianBlur(out, (0, 0), blur)
    if noise_sd:
        out = out + np.random.default_rng(5).normal(0, noise_sd, out.shape)
    return np.asarray(np.clip(out, 0, 255), dtype=np.uint8)


@pytest.mark.parametrize("width", [60, 112, 200, 400, 900])
@pytest.mark.parametrize("noise_sd", [0.0, 4.0, 8.0, 12.0])
def test_a_heavily_blurred_face_is_refused_however_noisy_and_a_sharp_one_is_not(width, noise_sd):
    def blur_of(img: np.ndarray) -> float:
        g = fs._grey(img)
        h, w = g.shape
        return fs.blur_measure(g[int(h * 0.12):int(h * 0.88), int(w * 0.2):int(w * 0.8)])

    assert blur_of(drawn_face(width, blur=width / 35, noise_sd=noise_sd, soften=1)) < FACE_BLUR_MIN
    assert blur_of(drawn_face(width, noise_sd=noise_sd, soften=1)) >= FACE_BLUR_MIN


def test_pixel_noise_alone_is_not_sharpness_and_shrinking_averages():
    flat = np.full((600, 600), 128.0, np.float32)
    for sd in (4.0, 8.0, 16.0):
        noisy = flat + np.random.default_rng(1).normal(0, sd, flat.shape).astype(np.float32)
        assert fs.blur_measure(noisy) < FACE_BLUR_MIN / 2 and fs.blur_measure(noisy[:80, :80]) < FACE_BLUR_MIN
    stripes = np.tile(np.array([0.0, 100.0], np.float32), (224, 112))
    assert np.allclose(fs._resize_square(stripes, 112), 50.0)
    assert fs._resize_square(np.ones((301, 157), np.float32), 112) == pytest.approx(1.0)


# ---- large pictures (audit L5) ------------------------------------------------------------------------------------

def placed(width: int, canvas_w: int, canvas_h: int) -> tuple[np.ndarray, tuple[int, int]]:
    """A drawn face in the middle of a plain canvas, and the face's middle."""
    face = drawn_face(width)
    out = np.full((canvas_h, canvas_w, 3), (90, 110, 100), np.uint8)
    fh, fw = face.shape[:2]
    x, y = (canvas_w - fw) // 2, (canvas_h - fh) // 2
    sx, sy = max(0, -x), max(0, -y)
    cut = face[sy:sy + canvas_h - max(0, y), sx:sx + canvas_w - max(0, x)]
    out[max(0, y):max(0, y) + cut.shape[0], max(0, x):max(0, x) + cut.shape[1]] = cut
    return out, (canvas_w // 2, canvas_h // 2)


@needs_models
@pytest.mark.parametrize("width", [60, 150, 450, 600, 900, 1300, 2400])
def test_the_real_detector_finds_one_right_box_for_small_and_large_faces_in_a_large_picture(width):
    pytest.importorskip("cv2")
    backend = ocv.load_backend("opencv", MODELS)
    img, (cx, cy) = placed(width, 4000, 3000)
    found = backend.detect(img)
    assert len(found) == 1
    d = found[0]
    assert 0.85 * width <= d.box.w <= 1.15 * width
    assert abs(d.box.x + d.box.w / 2 - cx) < 0.1 * width and abs(d.box.y + d.box.h / 2 - cy) < 0.2 * width
    assert all(d.box.x <= x <= d.box.x + d.box.w and d.box.y <= y <= d.box.y + d.box.h for x, y in d.landmarks)
    assert d.native is not None and tuple(d.native[4:6]) == pytest.approx(d.landmarks[0])
    assert fs.clean_embedding(backend.embed(img, d), 128).shape == (128,)


@needs_models
def test_a_phone_sized_still_gets_exactly_the_single_full_size_pass():
    cv2 = pytest.importorskip("cv2")
    backend = ocv.load_backend("opencv", MODELS)
    for w, h in ((480, 640), (640, 480)):
        img, _ = placed(150, w, h)
        backend._det.setInputSize((w, h))  # type: ignore[attr-defined]
        _, raw = backend._det.detect(img)  # type: ignore[attr-defined]
        rows = ocv.detect_rows(cv2, backend._det, img)  # type: ignore[attr-defined]
        assert raw is not None and len(rows) == len(raw) == 1 and np.array_equal(np.stack(rows), raw)


def test_the_passes_are_merged_in_original_pixels_without_duplicates():
    def row(x: float, y: float, w: float, h: float, score: float) -> list[float]:
        return [x, y, w, h, *([x + w / 2, y + h / 2] * 5), score]

    class Det:
        def setInputSize(self, size: tuple[int, int]) -> None:
            self.size = size

        def detect(self, image: Any) -> tuple[int, Any]:
            return 1, np.array(by_width[self.size[0]], np.float32)

    by_width = {2000: [row(600, 400, 500, 600, 0.95), row(20, 20, 60, 70, 0.9)],  # a wrong box in a face; a small face
                1000: [row(250, 150, 450, 550, 0.9)],                             # too wide here to be trusted
                400: [row(100, 60, 180, 220, 0.8)]}                               # the large face, right
    cv2 = type("Cv2", (), {"INTER_AREA": 3, "resize": staticmethod(lambda img, size, interpolation: img)})
    rows = ocv.detect_rows(cv2, Det(), np.zeros((1000, 2000, 3), np.uint8))
    assert [tuple(r[:4]) for r in rows] == [(20, 20, 60, 70), (500, 300, 900, 1100)]
    assert tuple(rows[1][4:6]) == (950, 850)


class SizeDet:
    """A detector that remembers the size of each pass and finds the box given for it."""

    def __init__(self, boxes: dict[int, list[float]] | None = None) -> None:
        self.widths: list[int] = []
        self.boxes = boxes or {}

    def setInputSize(self, size: tuple[int, int]) -> None:
        self.widths.append(size[0])

    def detect(self, image: Any) -> tuple[int, Any]:
        box = self.boxes.get(self.widths[-1])
        return 1, None if box is None else np.array([box], np.float32)


NO_RESIZE = type("Cv2", (), {"INTER_AREA": 3, "resize": staticmethod(lambda img, size, interpolation: img)})


@pytest.mark.parametrize("long_edge, passes", [
    (FACE_DETECT_ONE_PASS_EDGE_PX, []),
    (FACE_DETECT_ONE_PASS_EDGE_PX + 1, [FACE_DETECT_COARSE_EDGE_SMALL_PX]),
    (FACE_DETECT_COARSE_EDGE_LARGE_PX, [FACE_DETECT_COARSE_EDGE_SMALL_PX]),  # a copy of the same size is not made
    (FACE_DETECT_COARSE_EDGE_LARGE_PX + 1, [FACE_DETECT_COARSE_EDGE_LARGE_PX, FACE_DETECT_COARSE_EDGE_SMALL_PX])])
def test_the_picture_size_decides_the_shrunk_passes(long_edge, passes):
    found = SizeDet()
    assert ocv.detect_rows(NO_RESIZE, found, np.zeros((10, long_edge, 3), np.uint8)) == []
    assert found.widths == [long_edge, *passes]


@pytest.mark.parametrize("width, wins", [(FACE_DETECT_TRUSTED_MAX_PX, True), (FACE_DETECT_TRUSTED_MAX_PX + 1, False)])
def test_a_box_at_the_trusted_width_is_preferred_to_a_better_scored_wide_one(width, wins):
    marks = [0.0] * 10
    full = 2 * FACE_DETECT_COARSE_EDGE_LARGE_PX
    boxes = {full: [0, 0, 660, 660, *marks, 0.95], FACE_DETECT_COARSE_EDGE_LARGE_PX: [0, 0, width, width, *marks, 0.7]}
    rows = ocv.detect_rows(NO_RESIZE, SizeDet(boxes), np.zeros((10, full, 3), np.uint8))
    assert [int(r[2]) for r in rows] == [2 * width if wins else 660]


def test_two_boxes_are_one_face_only_above_each_overlap_limit():
    def beside(shared: float) -> tuple[np.ndarray, np.ndarray]:  # equal squares sharing this fraction of their width
        return np.array([0, 0, 1000, 1000]), np.array([1000 * (1 - shared), 0, 1000, 1000])

    at = 2 * FACE_MERGE_IOU / (1 + FACE_MERGE_IOU)  # the shared fraction whose intersection over union is the limit
    assert ocv._same_face(*beside(at + 0.01), True) and not ocv._same_face(*beside(at - 0.01), True)

    def inside(shared: float) -> tuple[np.ndarray, np.ndarray]:  # a small box with this share of it in a large one
        return np.array([0, 0, 1000, 1000]), np.array([1000 - 100 * shared, 0, 100, 100])

    assert ocv._same_face(*inside(FACE_MERGE_CONTAINED + 0.01), False)
    assert not ocv._same_face(*inside(FACE_MERGE_CONTAINED - 0.01), False)
    assert not ocv._same_face(*inside(1.0), True)  # a trusted small box in a large one is a face of its own


def test_the_limits_this_card_adds_are_sane():
    assert 0 < FACE_BLUR_MIN and 0 < FACE_MIN_WIDTH_PX < 200 and 0 < FACE_FRONTAL_MIN < 1 and 0 < FACE_ROTATION_COS_MIN <= 1
    assert FACE_SHEET_COLUMNS >= 1 and FACE_SHEET_TILE_PX >= 64
