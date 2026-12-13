"""tools/digikam_extract.py: only the named people are written, the source is opened read-only (synthetic data only)."""

import importlib.util
import json
import sqlite3
import struct

import pytest

from brain.config import REPO_ROOT

_spec = importlib.util.spec_from_file_location("digikam_extract", REPO_ROOT / "tools" / "digikam_extract.py")
assert _spec and _spec.loader
dx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dx)

PEOPLE = {"Ann Smith": (1, "{u-ann}"), "Ann Smithe": (2, "{u-anne}"), "Bob Jones": (3, "{u-bob}")}


def _vec(i, scale=1.0):
    v = [0.0] * 128
    v[i % 128] = scale
    return struct.pack("<128f", *v)


def _make_source(root):
    root.mkdir()
    dk = sqlite3.connect(root / "digikam4.db")
    dk.executescript(
        """
        CREATE TABLE Settings(keyword TEXT, value TEXT);
        CREATE TABLE Tags(id INTEGER PRIMARY KEY, pid INTEGER, name TEXT);
        CREATE TABLE TagProperties(tagid INTEGER, property TEXT, value TEXT);
        CREATE TABLE ImageTagProperties(imageid INTEGER, tagid INTEGER, property TEXT, value TEXT);
        CREATE TABLE Images(id INTEGER PRIMARY KEY, album INTEGER, name TEXT);
        CREATE TABLE Albums(id INTEGER PRIMARY KEY, albumRoot INTEGER, relativePath TEXT);
        CREATE TABLE AlbumRoots(id INTEGER PRIMARY KEY, identifier TEXT, specificPath TEXT);
        CREATE TABLE ImageInformation(imageid INTEGER, width INTEGER, height INTEGER, orientation INTEGER);
        INSERT INTO Settings VALUES ('DBVersion','17');
        INSERT INTO AlbumRoots VALUES (1,'volumeid:?uuid=x','/pics');
        INSERT INTO Albums VALUES (1,1,'/2020');
        """
    )
    rec = sqlite3.connect(root / "recognition.db")
    rec.executescript(
        """
        CREATE TABLE Settings(keyword TEXT, value TEXT);
        CREATE TABLE IdentityAttributes(id INTEGER, attribute TEXT, value TEXT);
        CREATE TABLE FaceMatrices(id INTEGER PRIMARY KEY, identity INTEGER, removeHash TEXT, embedding BLOB);
        INSERT INTO Settings VALUES ('DBFaceVersion','6'),('ExtractorModel','SFace'),('TrainingVersion','8.6.0');
        """
    )
    for n, (name, (tid, uuid)) in enumerate(PEOPLE.items()):
        dk.execute("INSERT INTO Tags VALUES (?,0,?)", (tid, name))
        dk.execute("INSERT INTO TagProperties VALUES (?,'person','')", (tid,))
        dk.execute("INSERT INTO TagProperties VALUES (?,'faceEngineUuid',?)", (tid, uuid))
        dk.execute("INSERT INTO Images VALUES (?,1,?)", (tid, f"p{tid}.jpg"))
        dk.execute("INSERT INTO ImageInformation VALUES (?,4000,3000,1)", (tid,))
        dk.execute(
            "INSERT INTO ImageTagProperties VALUES (?,?,'tagRegion',?)", (tid, tid, f'<rect x="{tid}" y="20" width="30" height="40"/>')
        )
        rec.execute("INSERT INTO IdentityAttributes VALUES (?,'uuid',?)", (tid, uuid))
        rec.execute("INSERT INTO FaceMatrices(identity,removeHash,embedding) VALUES (?,?,?)", (tid, "ab" * 20, _vec(n)))
        rec.execute("INSERT INTO FaceMatrices(identity,removeHash,embedding) VALUES (?,?,?)", (tid, "cd" * 20, _vec(n + 5)))
    dk.commit(); rec.commit(); dk.close(); rec.close()
    return root


@pytest.fixture
def data_out(monkeypatch, tmp_path):
    data = tmp_path / "repo" / "data"
    data.mkdir(parents=True)
    monkeypatch.setattr(dx, "DATA_DIR", data)
    return data / "faces" / "seed"


def test_only_the_requested_people_are_written(tmp_path, data_out):
    src = _make_source(tmp_path / "src")
    counts = dx.run(src, ["Ann Smith"], data_out, False)
    assert counts == {"Ann Smith": (1, 2)}
    assert sorted(p.name for p in data_out.iterdir()) == ["ann_smith.json", "manifest.json"]
    text = "".join(p.read_text() for p in data_out.iterdir())
    for other in ("Ann Smithe", "Bob", "u-anne", "u-bob"):
        assert other not in text
    d = json.loads((data_out / "ann_smith.json").read_text())
    assert d["digikam_uuid"] == "{u-ann}" and d["source"]["extractor_model"] == "SFace" and d["source"]["db_version"] == "17"
    assert d["regions"][0]["photo"]["relative_path"] == "/2020" and d["regions"][0]["width"] == 4000
    assert d["embeddings"]["shape"] == [2, 128]


def test_unknown_person_is_refused_and_writes_nothing(tmp_path, data_out):
    src = _make_source(tmp_path / "src")
    with pytest.raises(dx.ExtractError):
        dx.run(src, ["Ann"], data_out, False)
    assert not data_out.exists()


def test_rect_parsing():
    assert dx.parse_rect('<rect x="1" y="2" width="3" height="4"/>') == {"x": 1, "y": 2, "width": 3, "height": 4}
    for bad in (None, "", "<rect x='1'/>", '<rect x="1" y="2" width="0" height="4"/>', '<rect x="a" y="2" width="3" height="4"/>'):
        assert dx.parse_rect(bad) is None


def test_embedding_decode():
    assert dx.decode_embedding(_vec(3))[3] == 1.0
    for bad in (b"", _vec(0)[:-1], _vec(0, 2.0)):
        with pytest.raises(ValueError):
            dx.decode_embedding(bad)


def test_source_is_opened_read_only_and_unchanged(tmp_path, data_out):
    src = _make_source(tmp_path / "src")
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.iterdir()}
    dx.run(src, ["Ann Smith", "Bob Jones"], data_out, False)
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.iterdir()} == before
    assert sorted(p.name for p in src.iterdir()) == ["digikam4.db", "recognition.db"]
    con = dx.open_readonly(src / "digikam4.db")
    with pytest.raises(sqlite3.OperationalError):
        con.execute("CREATE TABLE x(a)")
    con.close()


def test_refuses_output_outside_data(tmp_path, data_out):
    src = _make_source(tmp_path / "src")
    with pytest.raises(dx.ExtractError):
        dx.run(src, ["Ann Smith"], tmp_path / "elsewhere", False)
    with pytest.raises(dx.ExtractError):
        dx.run(src, ["Ann Smith"], data_out.parent.parent, False)  # data/ itself


def test_refuses_to_overwrite_unless_forced(tmp_path, data_out):
    src = _make_source(tmp_path / "src")
    dx.run(src, ["Ann Smith"], data_out, False)
    with pytest.raises(dx.ExtractError):
        dx.run(src, ["Ann Smith"], data_out, False)
    dx.run(src, ["Ann Smith"], data_out, True)


def test_person_is_required_and_main_prints_only_counts(tmp_path, data_out, capsys):
    src = _make_source(tmp_path / "src")
    with pytest.raises(SystemExit):
        dx.main(["--source", str(src)])
    capsys.readouterr()
    assert dx.main(["--source", str(src), "--person", "Ann Smith", "--out", str(data_out)]) == 0
    out = capsys.readouterr().out
    assert out.strip() == "Ann Smith: 1 regions, 2 embeddings"
