"""Serato-Tags einer MP3 lesen (core/serato_tags, 30.11.2026).

Anlass: Im Modul Auto-Cue soll eine Tabellenzelle
die Waveform des Tracks zeigen, mit Markierungen, wo die Cues gesetzt wurden.

* parse_overview: "Serato Overview" (01 05 + n x 16 Byte) -> Spalten; falscher
  Kopf, krumme Laenge oder keine Spalte -> None; die Spaltenzahl bleibt, wie
  sie ist (nicht auf 240 festgenagelt).
* parse_markers2: "Serato Markers2" (01 01 + base64) -> Cues nach Index; COLOR,
  BPMLOCK, LOOP, FLIP und Unbekanntes werden ueber die Laenge uebersprungen;
  der Serato-Sonderfall base64-Laenge 4n+1; Kaputtes ergibt die Cues bis
  dahin plus einen problems-Code, nie eine Ausnahme; doppelter Index: der
  letzte gewinnt.
* read_serato an Dateien: voll analysiert, nicht analysiert, nur Markers_,
  mit grossem Cover, ID3 ohne MPEG-Frames, Nullbytes; fehlende bzw.
  gesperrte Datei -> OSError (nicht mutagens MutagenError).
* cue_x: Grenzen.
* Leicht: der Import zieht mutagen NICHT nach (frischer Interpreter).

Herkunft der Testdaten: Echte, von Serato analysierte Dateien lagen beim
Schreiben dieser Tests NICHT vor. Alle Bytes sind nach der
oeffentlichen Formatbeschreibung erzeugt
(https://github.com/Holzhaus/serato-tags, docs/serato_overview.md und
docs/serato_markers2.md, dazu scripts/serato_markers2.py fuer den
base64-Rahmen). Die Probedateien entstehen in tmp_path aus echten MPEG1-
Layer-3-Frames (128 kbit/s, 44,1 kHz, stumm) plus ID3v2.3-GEOB ueber mutagen.
Ob Serato selbst genau so schreibt, belegen diese Tests nicht.

Lauf: python -m pytest tests/test_serato_tags.py
"""

import base64
import builtins
import json
import math
import os
import site
import struct
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import serato_tags
from musicautomate.core.serato_tags import Cue, SeratoInfo, cue_x, parse_markers2, parse_overview, read_serato

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# MPEG1 Layer III, 128 kbit/s, 44,1 kHz, ohne Padding: 417 Byte je Frame, 1152 Samples.
FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413
SECONDS = 60


# ---------------------------------------------------------------------------
# Bytes nach Formatbeschreibung bauen (auch von tests/test_autocue_waveforms benutzt)
# ---------------------------------------------------------------------------

def overview_bytes(cols=240):
    """01 05 + cols Spalten zu 16 Byte; Spalte c, Zeile r hat den Wert (c * 7 + r * 13) % 256."""
    body = b"".join(bytes((c * 7 + r * 13) % 256 for r in range(16)) for c in range(cols))
    return b"\x01\x05" + body


def entry(name, data):
    return name.encode("ascii") + b"\x00" + struct.pack(">I", len(data)) + data


def cue(index, ms, rgb, name=""):
    return entry("CUE", b"\x00" + bytes([index]) + struct.pack(">I", ms) + b"\x00" + bytes(rgb)
                 + b"\x00\x00" + name.encode("utf-8") + b"\x00")


def loop(index, start, end, name=""):
    return entry("LOOP", b"\x00" + bytes([index]) + struct.pack(">II", start, end) + b"\xff" * 4
                 + b"\x00\x27\xaa\xe1" + b"\x00" + b"\x01" + name.encode("utf-8") + b"\x00")


COLOR = entry("COLOR", b"\x00\xff\xff\xff")
BPMLOCK = entry("BPMLOCK", b"\x01")
FLIP = entry("FLIP", b"\x00\x01\x00\x00\x00\x00x\x00")


def markers2_bytes(entries, quirk=False):
    """Rahmen wie Holzhaus dump(): 01 01 + base64 ('=' -> 'A', alle 72 Zeichen
    ein Zeilenumbruch) + Nullbytes bis 470 Byte. quirk: Laenge 4n+1 wie Serato."""
    inner = b"\x01\x01" + b"".join(entries) + b"\x00"
    if quirk:
        while len(inner) % 3:
            inner += b"\x00"
        b64 = base64.b64encode(inner) + b"A"
        assert len(b64) % 4 == 1
    else:
        b64 = base64.b64encode(inner).replace(b"=", b"A")
    lines = b"\n".join(b64[i:i + 72] for i in range(0, len(b64), 72))
    data = b"\x01\x01" + lines
    return data + b"\x00" * max(0, 470 - len(data))


def raw_markers2(inner):
    """Wie markers2_bytes, aber mit beliebigem dekodiertem Inhalt (fuer Kaputtes)."""
    b64 = base64.b64encode(inner)
    return b"\x01\x01" + b64 + b"\x00" * 8


CUES = [cue(0, 0, (0xCC, 0x00, 0x00)), cue(1, 30000, (0xCC, 0x88, 0x00), "Drop"),
        cue(2, 45000, (0x00, 0x00, 0xCC)), cue(4, 59000, (0x88, 0x00, 0xCC), "Outro ü")]


def build_mp3(path, frames=(), seconds=SECONDS, audio=True):
    """MP3 aus echten MPEG-Frames (audio=False: ohne) + ID3v2.3 mit frames."""
    from mutagen.id3 import ID3, TIT2

    n = int(math.ceil(seconds * 44100 / 1152)) if audio else 0
    with open(path, "wb") as fh:
        fh.write(FRAME * n)
    if frames:
        tags = ID3()
        tags.add(TIT2(encoding=3, text=os.path.basename(str(path))))
        for f in frames:
            tags.add(f)
        tags.save(str(path), v2_version=3)
    return str(path)


def geob(desc, data):
    from mutagen.id3 import GEOB

    return GEOB(encoding=0, mime="application/octet-stream", desc=desc, data=data)


def analysed_mp3(path, cues=CUES, seconds=SECONDS):
    return build_mp3(path, [geob("Serato Overview", overview_bytes()),
                            geob("Serato Markers2", markers2_bytes([COLOR] + list(cues) + [BPMLOCK]))],
                     seconds=seconds)


# ---------------------------------------------------------------------------
# parse_overview
# ---------------------------------------------------------------------------

def test_parse_overview_240_columns_of_16_bytes():
    cols = parse_overview(overview_bytes())
    assert cols is not None and len(cols) == 240
    assert all(isinstance(c, bytes) and len(c) == 16 for c in cols)
    assert cols[0] == bytes((r * 13) % 256 for r in range(16))
    assert cols[239] == bytes((239 * 7 + r * 13) % 256 for r in range(16))


def test_parse_overview_keeps_another_column_count():
    cols = parse_overview(overview_bytes(cols=17))
    assert cols is not None and len(cols) == 17
    assert parse_overview(overview_bytes(cols=1)) == (bytes((r * 13) % 256 for r in range(16)),)


@pytest.mark.parametrize("data", [
    b"\x01\x04" + b"\x00" * 3840,        # falscher Kopf (Version)
    b"\x02\x05" + b"\x00" * 3840,
    overview_bytes()[:-1],               # krumme Laenge
    overview_bytes() + b"\x00",
    b"\x01\x05",                         # keine Spalte
    b"\x01",
    b"",
])
def test_parse_overview_rejects_wrong_header_or_length(data):
    assert parse_overview(data) is None


# ---------------------------------------------------------------------------
# parse_markers2
# ---------------------------------------------------------------------------

def test_parse_markers2_cues_with_color_and_name_between_other_entries():
    data = markers2_bytes([COLOR, CUES[2], BPMLOCK, CUES[0], loop(0, 20000, 27500, "L1"),
                           CUES[3], FLIP, CUES[1], entry("UNBEKANNT", b"\x09" * 33)])
    cues, problems = parse_markers2(data)
    assert problems == ()
    assert [c.index for c in cues] == [0, 1, 2, 4]          # nach Index sortiert
    first = cues[0]
    assert (first.index, first.slot, first.ms, first.rgb, first.name) == (0, 1, 0, (0xCC, 0, 0), "")
    assert (cues[1].slot, cues[1].ms, cues[1].rgb, cues[1].name) == (2, 30000, (0xCC, 0x88, 0), "Drop")
    assert (cues[3].slot, cues[3].ms, cues[3].name) == (5, 59000, "Outro ü")
    assert all(isinstance(c, Cue) for c in cues)


def test_parse_markers2_base64_length_4n_plus_1():
    data = markers2_bytes(CUES[:2], quirk=True)
    b64 = data[2:data.index(b"\x00", 2)].replace(b"\n", b"")
    assert len(b64) % 4 == 1
    cues, problems = parse_markers2(data)
    assert problems == ()
    assert [(c.index, c.ms) for c in cues] == [(0, 0), (1, 30000)]


def test_parse_markers2_duplicate_index_last_wins():
    cues, problems = parse_markers2(markers2_bytes([cue(3, 1000, (1, 2, 3), "alt"),
                                                    cue(3, 2000, (4, 5, 6), "neu")]))
    assert problems == ()
    assert [(c.index, c.ms, c.rgb, c.name) for c in cues] == [(3, 2000, (4, 5, 6), "neu")]


def test_parse_markers2_invalid_utf8_name_is_replaced():
    bad = entry("CUE", b"\x00\x00" + struct.pack(">I", 5) + b"\x00\x01\x02\x03\x00\x00" + b"A\xffB\x00")
    cues, problems = parse_markers2(markers2_bytes([bad]))
    assert problems == ()
    assert cues[0].name == "A�B"


def test_parse_markers2_empty_list_is_no_problem():
    assert parse_markers2(markers2_bytes([])) == ((), ())


def test_parse_markers2_broken_base64_gives_problem_not_exception():
    cues, problems = parse_markers2(b"\x01\x01!!!!*\x00")
    assert (cues, problems) == ((), ("markers2_base64",))


@pytest.mark.parametrize("data", [
    b"\x01\x02" + markers2_bytes(CUES)[2:],                 # aeusserer Kopf falsch
    raw_markers2(b"\x02\x01" + b"".join(CUES) + b"\x00"),   # innerer Kopf falsch
    b"",
    b"\x01",
])
def test_parse_markers2_wrong_header_gives_problem(data):
    cues, problems = parse_markers2(data)
    assert (cues, problems) == ((), ("markers2_header",))


def test_parse_markers2_truncated_entry_keeps_the_cues_read_so_far():
    inner = b"\x01\x01" + CUES[0] + CUES[1] + CUES[2][:-5]   # dritter Cue abgeschnitten
    cues, problems = parse_markers2(raw_markers2(inner))
    assert [c.ms for c in cues] == [0, 30000]
    assert problems == ("markers2_entry",)


def test_parse_markers2_length_beyond_the_end_keeps_the_cues_read_so_far():
    inner = (b"\x01\x01" + CUES[1] + b"LOOP\x00" + struct.pack(">I", 10_000) + b"\x00" * 20)
    cues, problems = parse_markers2(raw_markers2(inner))
    assert [c.ms for c in cues] == [30000]
    assert problems == ("markers2_entry",)


def test_parse_markers2_cut_inside_the_length_field():
    inner = b"\x01\x01" + CUES[0] + b"CUE\x00\x00\x00"
    cues, problems = parse_markers2(raw_markers2(inner))
    assert [c.index for c in cues] == [0]
    assert problems == ("markers2_entry",)


def test_parse_markers2_too_short_cue_is_skipped_with_problem():
    short = entry("CUE", b"\x00\x05\x00\x00")
    cues, problems = parse_markers2(markers2_bytes([short, CUES[1]]))
    assert [c.index for c in cues] == [1]
    assert problems == ("markers2_entry",)


def test_parse_markers2_never_raises_on_garbage():
    for blob in (b"\x01\x01" + bytes(range(256)), b"\x01\x01\n\n\n", os.urandom(600),
                 b"\x01\x01" + base64.b64encode(os.urandom(300))):
        cues, problems = parse_markers2(blob)
        assert isinstance(cues, tuple) and isinstance(problems, tuple)


# ---------------------------------------------------------------------------
# read_serato an Dateien
# ---------------------------------------------------------------------------

def test_read_serato_fully_analysed(tmp_path):
    info = read_serato(analysed_mp3(tmp_path / "voll.mp3"))
    assert isinstance(info, SeratoInfo)
    assert info.problems == ()
    assert info.length_s is not None and abs(info.length_s - SECONDS) < 1.0
    assert info.overview is not None and len(info.overview) == 240
    assert info.overview == parse_overview(overview_bytes())
    assert [(c.slot, c.ms, c.name) for c in info.cues] == [(1, 0, ""), (2, 30000, "Drop"), (3, 45000, ""),
                                                          (5, 59000, "Outro ü")]


def test_read_serato_not_analysed(tmp_path):
    info = read_serato(build_mp3(tmp_path / "roh.mp3", [geob("Anderes", b"x")]))
    assert (info.overview, info.cues) == (None, ())
    assert info.problems == ("no_overview", "no_markers2")
    assert info.length_s is not None and info.length_s > 0


def test_read_serato_without_any_id3(tmp_path):
    info = read_serato(build_mp3(tmp_path / "ohne_id3.mp3"))
    assert (info.overview, info.cues) == (None, ())
    assert info.problems == ("no_overview", "no_markers2")
    assert info.length_s is not None and info.length_s > 0


def test_read_serato_only_markers_v1(tmp_path):
    path = build_mp3(tmp_path / "alt.mp3", [geob("Serato Overview", overview_bytes()),
                                            geob("Serato Markers_", b"\x02\x05" + b"\x00" * 300)])
    info = read_serato(path)
    assert info.cues == ()
    assert info.overview is not None
    assert info.problems == ("nur_markers_v1",)


def test_read_serato_broken_tags(tmp_path):
    path = build_mp3(tmp_path / "kaputt.mp3", [geob("Serato Overview", b"\x01\x05" + b"\x00" * 17),
                                               geob("Serato Markers2", b"\x01\x01!!!!\x00")])
    info = read_serato(path)
    assert (info.overview, info.cues) == (None, ())
    assert info.problems == ("overview_format", "markers2_base64")


def test_read_serato_with_a_large_cover(tmp_path):
    from mutagen.id3 import APIC

    path = build_mp3(tmp_path / "cover.mp3", [
        APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=os.urandom(500_000)),
        geob("Serato Overview", overview_bytes()), geob("Serato Markers2", markers2_bytes(CUES))])
    info = read_serato(path)
    assert info.problems == ()
    assert len(info.overview) == 240
    assert [c.index for c in info.cues] == [0, 1, 2, 4]


def test_read_serato_id3_without_mpeg_frames_still_reads_the_tags(tmp_path):
    path = build_mp3(tmp_path / "nur_tags.mp3", [geob("Serato Overview", overview_bytes()),
                                                 geob("Serato Markers2", markers2_bytes(CUES[:1]))],
                     audio=False)
    info = read_serato(path)
    assert info.length_s is None
    assert info.problems == ("mp3:HeaderNotFoundError",)
    assert info.overview is not None and [c.index for c in info.cues] == [0]


def test_read_serato_null_bytes_is_no_oserror(tmp_path):
    path = tmp_path / "null.mp3"
    path.write_bytes(b"\x00" * 5000)
    info = read_serato(str(path))
    assert info.length_s is None and info.overview is None and info.cues == ()
    assert any(p.startswith("mp3:") for p in info.problems)
    assert "mp3:HeaderNotFoundError" in info.problems


def test_read_serato_missing_file_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_serato(str(tmp_path / "fehlt.mp3"))


def test_read_serato_locked_file_on_open_raises_permission_error(tmp_path):
    path = analysed_mp3(tmp_path / "gesperrt.mp3")
    read_serato(path)  # mutagen ist geladen; ab hier zaehlt nur das Oeffnen
    real_open = builtins.open

    def locked_open(file, *args, **kwargs):
        if os.fspath(file) == path:
            raise PermissionError(13, "Permission denied", path)
        return real_open(file, *args, **kwargs)

    with mock.patch("builtins.open", locked_open):
        with pytest.raises(OSError) as exc:
            read_serato(path)
    assert isinstance(exc.value, PermissionError)


def test_read_serato_unwraps_mutagen_errors_with_an_os_cause(tmp_path):
    """mutagen verpackt OSError in MutagenError (raise MutagenError(e) from e)."""
    from mutagen import MutagenError

    path = analysed_mp3(tmp_path / "x.mp3")
    for cause in (PermissionError(13, "Permission denied"), FileNotFoundError(2, "No such file")):
        def boom(*args, _cause=cause, **kwargs):
            raise MutagenError(_cause) from _cause

        with mock.patch("mutagen.mp3.MP3", boom):
            with pytest.raises(type(cause)):
                read_serato(path)


# ---------------------------------------------------------------------------
# cue_x
# ---------------------------------------------------------------------------

def test_cue_x_bounds():
    assert cue_x(0, 200.0, 120) == 0
    assert cue_x(200_000, 200.0, 120) == 119
    assert cue_x(100_000, 200.0, 121) == 60
    assert cue_x(100_000, 200.0, 1) == 0
    assert 0 <= cue_x(199_999, 200.0, 120) <= 119


@pytest.mark.parametrize("ms, length_s, width", [
    (200_001, 200.0, 120),    # hinter dem Ende
    (-1, 200.0, 120),         # negativ
    (0, None, 120),           # Laenge unbekannt
    (0, 0.0, 120),
    (0, -5.0, 120),
    (0, 200.0, 0),            # keine Breite
    (0, 200.0, -3),
])
def test_cue_x_none_outside(ms, length_s, width):
    assert cue_x(ms, length_s, width) is None


# ---------------------------------------------------------------------------
# Leicht: der Import zieht mutagen nicht nach
# ---------------------------------------------------------------------------

def test_import_does_not_load_mutagen_or_qt_in_a_fresh_interpreter():
    code = (
        "import json, sys\n"
        "before = set(sys.modules)\n"
        "import musicautomate.core.serato_tags\n"
        "new = sorted(set(sys.modules) - before)\n"
        "third = sorted({n.split('.')[0] for n in new\n"
        "                if 'site-packages' in (getattr(sys.modules[n], '__file__', None) or '').replace('\\\\', '/').lower()})\n"
        "print(json.dumps({'new': new, 'third': third}))\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PROJECT_ROOT), site.getusersitepackages(),
                                                    env.get("PYTHONPATH", "")) if p)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=str(PROJECT_ROOT), env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert out.returncode == 0, out.stderr
    loaded = json.loads(out.stdout.strip().splitlines()[-1])
    assert loaded["third"] == []
    assert [n for n in loaded["new"] if n.split(".")[0] in ("mutagen", "PySide6", "shiboken6")] == []
    assert [n for n in loaded["new"] if n.startswith("musicautomate.gui")] == []
    assert serato_tags.__name__ in loaded["new"]
