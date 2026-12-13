"""Pull the face data of named people out of a COPY of a digiKam catalogue (read-only), into data/faces/digikam_seed/.

It is biometric data of consenting people only: --person is required (no "all" mode), people are matched by exact name,
and nothing about anyone else is written, printed or logged. The databases are opened immutable and read-only, and are
never copied. No photograph is read or copied.

    .venv\\Scripts\\python tools\\digikam_extract.py --source D:\\PS1Folder\\digikam_export --person "Jeff MacDermot" --person "Syd Matchett"

Facts found on a digiKam 9.1.0 catalogue (DBVersion 17, DBFaceVersion 6, SFace): embeddings are 128 little-endian float32,
unit length. FaceMatrices.removeHash is a 40-character hash that matches no column of digikam4.db, so a vector cannot be
tied to one region: regions and embeddings are written as separate lists.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sqlite3
import struct
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
DEFAULT_OUT = DATA_DIR / "faces" / "digikam_seed"

DIGIKAM_VERSION = "9.1.0"
EMBEDDING_DIM = 128
EMBEDDING_BYTES = EMBEDDING_DIM * 4
EMBEDDING_NORM_MIN = 0.99
EMBEDDING_NORM_MAX = 1.01
MAX_PEOPLE = 10
MAX_ROWS_PER_PERSON = 20_000
MAX_NAME_CHARS = 100
HASH_CHUNK_BYTES = 1 << 20
DB_FILES = ("digikam4.db", "recognition.db")

_RECT_RE = re.compile(r"<rect\s+([^>]*?)/?>")
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"(-?\d+)"')


class ExtractError(Exception):
    """A refusal or a problem the user can fix; main() prints it on one line."""


def open_readonly(path: Path) -> sqlite3.Connection:
    """Read-only and immutable: SQLite writes no -wal or -shm next to the source."""
    if not path.is_file():
        raise ExtractError(f"missing source file: {path.name}")
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro&immutable=1", uri=True)


def parse_rect(text: str | None) -> dict[str, int] | None:
    """`<rect x=".." y=".." width=".." height=".."/>` to a dict; None when it is not one."""
    if not isinstance(text, str):
        return None
    m = _RECT_RE.search(text)
    if not m:
        return None
    attrs = {k: int(v) for k, v in _ATTR_RE.findall(m.group(1))}
    if not {"x", "y", "width", "height"} <= attrs.keys():
        return None
    if attrs["width"] <= 0 or attrs["height"] <= 0:
        return None
    return {k: attrs[k] for k in ("x", "y", "width", "height")}


def decode_embedding(blob: bytes) -> list[float]:
    """128 little-endian float32; raises ValueError on a wrong size or a vector that is not about unit length."""
    if not isinstance(blob, (bytes, bytearray)) or len(blob) != EMBEDDING_BYTES:
        raise ValueError("embedding is not 512 bytes")
    values = struct.unpack(f"<{EMBEDDING_DIM}f", blob)
    norm = sum(v * v for v in values) ** 0.5
    if not (EMBEDDING_NORM_MIN <= norm <= EMBEDDING_NORM_MAX):
        raise ValueError("embedding norm is out of range")
    return list(values)


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not s:
        raise ExtractError("a person name has no usable letters")
    return s


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(HASH_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def _setting(con: sqlite3.Connection, table: str, key: str) -> str | None:
    row = con.execute(f"SELECT value FROM {table} WHERE keyword = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def check_out(out: Path) -> Path:
    resolved = out.resolve()
    if not resolved.is_relative_to(DATA_DIR.resolve()) or resolved == DATA_DIR.resolve():
        raise ExtractError("--out must be inside this repo's data/ folder")
    return resolved


def _person_regions(dk: sqlite3.Connection, tag_id: int) -> list[dict[str, Any]]:
    rows = dk.execute(
        "SELECT p.imageid, p.value, i.name, a.relativePath, r.identifier, r.specificPath, "
        "n.width, n.height, n.orientation FROM ImageTagProperties p "
        "JOIN Images i ON i.id = p.imageid LEFT JOIN Albums a ON a.id = i.album "
        "LEFT JOIN AlbumRoots r ON r.id = a.albumRoot LEFT JOIN ImageInformation n ON n.imageid = i.id "
        "WHERE p.tagid = ? AND p.property = 'tagRegion' ORDER BY p.imageid, p.value LIMIT ?",
        (tag_id, MAX_ROWS_PER_PERSON + 1),
    ).fetchall()
    if len(rows) > MAX_ROWS_PER_PERSON:
        raise ExtractError("too many regions for one person")
    out: list[dict[str, Any]] = []
    for imageid, value, name, rel, ident, spec, width, height, orient in rows:
        rect = parse_rect(value)
        if rect is None:
            continue
        out.append(
            {
                "imageid": imageid,
                "photo": {"album_root_identifier": ident, "album_root_path": spec, "relative_path": rel, "name": name},
                "width": width,
                "height": height,
                "orientation": orient,
                "rect": rect,
            }
        )
    return out


def extract_person(dk: sqlite3.Connection, rec: sqlite3.Connection, name: str) -> dict[str, Any]:
    """Everything for one exact-name person; linked tag-to-identity by the digiKam uuid only."""
    tags = dk.execute("SELECT id FROM Tags WHERE name = ?", (name,)).fetchall()
    people = [
        t[0] for t in tags if dk.execute("SELECT 1 FROM TagProperties WHERE tagid = ? AND property = 'person'", (t[0],)).fetchone()
    ]
    if len(people) != 1:
        raise ExtractError(f"{name!r}: expected exactly one person tag, found {len(people)}")
    tag_id = people[0]
    uuids = {
        v for (v,) in dk.execute("SELECT value FROM TagProperties WHERE tagid = ? AND property = 'faceEngineUuid'", (tag_id,))
    }
    if len(uuids) != 1:
        raise ExtractError(f"{name!r}: expected exactly one faceEngineUuid, found {len(uuids)}")
    uuid = uuids.pop()
    idents = [i for (i,) in rec.execute("SELECT id FROM IdentityAttributes WHERE attribute = 'uuid' AND value = ?", (uuid,))]
    if len(idents) != 1:
        raise ExtractError(f"{name!r}: expected exactly one recognition identity for the uuid, found {len(idents)}")
    ident = idents[0]
    blobs = rec.execute("SELECT embedding FROM FaceMatrices WHERE identity = ? ORDER BY id LIMIT ?", (ident, MAX_ROWS_PER_PERSON + 1)).fetchall()
    if len(blobs) > MAX_ROWS_PER_PERSON:
        raise ExtractError(f"{name!r}: too many embeddings")
    embeddings = [base64.b64encode(struct.pack(f"<{EMBEDDING_DIM}f", *decode_embedding(b))).decode("ascii") for (b,) in blobs]
    return {
        "person": name,
        "digikam_uuid": uuid,
        "regions": _person_regions(dk, tag_id),
        "embeddings": {
            "dtype": "float32",
            "byte_order": "little",
            "shape": [len(embeddings), EMBEDDING_DIM],
            "encoding": "base64, one 512-byte vector per entry",
            "vectors": embeddings,
        },
        "note": "FaceMatrices.removeHash matches no column of digikam4.db: vectors cannot be tied to single regions.",
    }


def run(source: Path, people: list[str], out: Path, force: bool) -> dict[str, tuple[int, int]]:
    if not people:
        raise ExtractError("at least one --person is required")
    people = list(dict.fromkeys(people))
    if len(people) > MAX_PEOPLE:
        raise ExtractError("too many --person values")
    for p in people:
        if not p.strip() or len(p) > MAX_NAME_CHARS:
            raise ExtractError("a --person name is empty or too long")
    out = check_out(out)
    targets = {p: out / f"{slug(p)}.json" for p in people}
    if len({t.name for t in targets.values()}) != len(targets):
        raise ExtractError("two names give the same file name")
    manifest_path = out / "manifest.json"
    if not force:
        existing = [t.name for t in [*targets.values(), manifest_path] if t.exists()]
        if existing:
            raise ExtractError(f"output exists ({', '.join(existing)}); use --force to overwrite")
    paths = {n: source / n for n in DB_FILES}
    dk = open_readonly(paths["digikam4.db"])
    rec = open_readonly(paths["recognition.db"])
    try:
        source_info = {
            "digikam_version": DIGIKAM_VERSION,
            "db_version": _setting(dk, "Settings", "DBVersion"),
            "db_face_version": _setting(rec, "Settings", "DBFaceVersion"),
            "extractor_model": _setting(rec, "Settings", "ExtractorModel"),
            "training_version": _setting(rec, "Settings", "TrainingVersion"),
            "sha256": {n: sha256_of(p) for n, p in paths.items()},
        }
        results = {p: extract_person(dk, rec, p) for p in people}
    finally:
        dk.close()
        rec.close()
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, tuple[int, int]] = {}
    files = []
    for p, data in results.items():
        data["source"] = source_info
        targets[p].write_text(json.dumps(data, indent=1), encoding="utf-8")
        counts[p] = (len(data["regions"]), len(data["embeddings"]["vectors"]))
        files.append({"person": p, "file": targets[p].name, "regions": counts[p][0], "embeddings": counts[p][1]})
    manifest_path.write_text(json.dumps({"source": source_info, "files": files}, indent=1), encoding="utf-8")
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", required=True, type=Path, help="folder holding a copy of digikam4.db and recognition.db")
    ap.add_argument("--person", action="append", default=[], required=True, help="exact person name (repeatable)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--force", action="store_true", help="overwrite existing output")
    args = ap.parse_args(argv)
    try:
        counts = run(args.source, args.person, args.out, args.force)
    except (ExtractError, sqlite3.Error, ValueError, OSError) as e:
        print(f"digikam_extract: {type(e).__name__}: {e}" if not isinstance(e, ExtractError) else f"digikam_extract: {e}")
        return 2
    for name, (regions, vectors) in counts.items():
        print(f"{name}: {regions} regions, {vectors} embeddings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
