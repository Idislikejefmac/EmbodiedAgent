"""`face-sheet --folder PATH`: run the face service on a folder of pictures and write one contact sheet with the boxes
drawn on (card P3-02 step 8: Jeff looks for missed faces). The one place the face service writes anything.

Reads the folder in place (never copies, moves or deletes a picture; links, odd files and anything over the size caps are
skipped and counted), decodes in memory, and writes ONE JPEG into a new folder under data/ (gitignored). That sheet shows
real faces if Jeff points this at real photos, so the command prints where it is and says to delete it after looking.
Nothing is sent anywhere and no model is called. Embeddings are not written; they are dropped after the status is known.
"""

from __future__ import annotations

import datetime
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ..limits import FACE_EMBED_MEDIAN_MAX_MS, FACE_IMAGE_FILE_MAX_BYTES, FACE_SHEET_COLUMNS, FACE_SHEET_MAX_IMAGES, FACE_SHEET_TILE_PX
from ..voice.modelstore import is_link
from .faceservice import ERROR, LOW_QUALITY, OK, TOO_SMALL, FaceAnalysis, FaceService, FaceServiceError
from .opencvface import SUFFIXES, decode_image, import_cv2

COLOURS = {OK: (0, 200, 0), TOO_SMALL: (0, 165, 255), LOW_QUALITY: (0, 0, 255), ERROR: (255, 0, 255)}  # BGR


def list_pictures(folder: Path) -> tuple[list[Path], int]:
    """(the pictures to read, how many entries were skipped), sorted by name, at most FACE_SHEET_MAX_IMAGES."""
    try:
        st = os.lstat(folder)
    except OSError:
        raise FaceServiceError(f"the folder is missing: {folder}") from None
    if is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise FaceServiceError(f"{folder} is not a plain folder (a link or a file); refusing")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        raise FaceServiceError(f"{folder} cannot be listed") from None
    pictures: list[Path] = []
    skipped = 0
    for name in names:
        path = folder / name
        try:
            e = os.lstat(path)
        except OSError:
            skipped += 1
            continue
        if is_link(e) or not stat.S_ISREG(e.st_mode) or path.suffix.lower() not in SUFFIXES or e.st_size > FACE_IMAGE_FILE_MAX_BYTES:
            skipped += 1
            continue
        if len(pictures) >= FACE_SHEET_MAX_IMAGES:
            skipped += 1
            continue
        pictures.append(path)
    return pictures, skipped


def read_capped(path: Path) -> bytes:
    try:
        with open(path, "rb") as f:
            data = f.read(FACE_IMAGE_FILE_MAX_BYTES + 1)
    except OSError as e:
        raise FaceServiceError(f"cannot be read ({e.strerror or type(e).__name__})") from None
    if len(data) > FACE_IMAGE_FILE_MAX_BYTES:
        raise FaceServiceError("grew while it was read")
    return data


def draw_tile(image: np.ndarray, analysis: FaceAnalysis, label: str) -> np.ndarray:
    """The picture shrunk to FACE_SHEET_TILE_PX on its long edge, boxes and landmarks drawn, `label` under it."""
    cv2 = import_cv2()
    h, w = image.shape[:2]
    scale = FACE_SHEET_TILE_PX / max(h, w)
    tile = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    for f in analysis.faces:
        colour = COLOURS[f.status]
        b = f.box
        cv2.rectangle(tile, (round(b.x * scale), round(b.y * scale)), (round((b.x + b.w) * scale), round((b.y + b.h) * scale)), colour, 2)
        for x, y in f.landmarks:
            cv2.circle(tile, (round(x * scale), round(y * scale)), 2, colour, -1)
    canvas = np.full((FACE_SHEET_TILE_PX + 28, FACE_SHEET_TILE_PX, 3), 40, dtype=np.uint8)
    canvas[:tile.shape[0], :tile.shape[1]] = tile
    cv2.putText(canvas, label[:34], (4, FACE_SHEET_TILE_PX + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    return np.asarray(canvas, dtype=np.uint8)


def assemble(tiles: list[np.ndarray]) -> np.ndarray:
    rows = []
    blank = np.full_like(tiles[0], 40)
    for i in range(0, len(tiles), FACE_SHEET_COLUMNS):
        row = tiles[i:i + FACE_SHEET_COLUMNS]
        row += [blank] * (FACE_SHEET_COLUMNS - len(row))
        rows.append(np.concatenate(row, axis=1))
    return np.concatenate(rows, axis=0)


@dataclass
class SheetReport:
    pictures: int = 0
    unreadable: int = 0
    skipped: int = 0
    with_face: int = 0
    faces: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    ms: list[float] = field(default_factory=list)
    sheet: Path | None = None


def make_sheet(service: FaceService, folder: Path, out_root: Path, *, out: Callable[[str], None] = print,
               now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC)) -> SheetReport:
    """Analyse every picture in `folder`, print one line each, and write the sheet into a new folder under `out_root`."""
    pictures, skipped = list_pictures(folder)
    if not pictures:
        raise FaceServiceError(f"no JPEG or PNG pictures (within the size limits) in {folder}")
    cv2 = import_cv2()
    report = SheetReport(skipped=skipped)
    tiles: list[np.ndarray] = []
    for n, path in enumerate(pictures, 1):
        try:
            image = decode_image(read_capped(path))
            t0 = time.perf_counter()
            analysis = service.analyse(image)
            report.ms.append((time.perf_counter() - t0) * 1000)
        except FaceServiceError as e:
            report.unreadable += 1
            out(f"{n:3d}. picture {n}: not used ({str(e)[:80]})")
            continue
        report.pictures += 1
        report.faces += len(analysis.faces)
        report.with_face += bool(analysis.faces)
        parts = []
        for f in analysis.faces:
            report.by_status[f.status] = report.by_status.get(f.status, 0) + 1
            q = f.quality
            parts.append(f"{f.status}{'' if f.status == OK else ' (' + f.reason + ')'} {f.box.w}x{f.box.h} blur {q.blur:.0f} "
                         f"light {q.brightness:.0f} frontal {q.frontal:.2f} quality {q.score:.2f}")
        out(f"{n:3d}. picture {n}: " + ("no face" if not parts else f"{len(parts)} face(s): " + "; ".join(parts)))
        tiles.append(draw_tile(image, analysis, f"{n}: " + ("no face" if not analysis.faces else ", ".join(f.status for f in analysis.faces))))
        del image, analysis  # the embeddings go with them; none is kept
    if not tiles:
        raise FaceServiceError("no picture could be used")
    stamp = now().strftime("%Y%m%d_%H%M%S")
    dest = out_root / f"face_sheet_{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    ok, jpg = cv2.imencode(".jpg", assemble(tiles), [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise FaceServiceError("the contact sheet could not be encoded")
    report.sheet = dest / "contact_sheet.jpg"
    with open(report.sheet, "xb") as fh:
        fh.write(jpg.tobytes())
    return report


def summary_lines(report: SheetReport) -> list[str]:
    ms = sorted(report.ms)
    timing = (f"; time per picture median {ms[len(ms) // 2]:.0f} ms, worst {ms[-1]:.0f} ms (plan limit for the median: "
              f"{FACE_EMBED_MEDIAN_MAX_MS:.0f} ms)") if ms else ""
    return [f"{report.pictures} pictures used, {report.unreadable} not usable, {report.skipped} entries skipped; "
            f"{report.with_face} with a face, {report.faces} faces: "
            + (", ".join(f"{k} {v}" for k, v in sorted(report.by_status.items())) or "none") + timing,
            f"contact sheet: {report.sheet}",
            "Green box = would be embedded; orange = too small; red = quality floor; purple = embedder error.",
            "The sheet shows the faces in your pictures. Look at it, then delete its whole folder: "
            f"{report.sheet.parent if report.sheet else ''}"]
