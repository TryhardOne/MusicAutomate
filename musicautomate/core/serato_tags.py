"""Serato-Tags einer MP3 lesen: Uebersichts-Waveform und Hot-Cues (30.11.2026).

Anlass: Im Modul Auto-Cue soll eine Tabellenzelle
die Waveform des Tracks zeigen, mit Markierungen, wo die Cues gesetzt wurden.

Serato DJ schreibt nach der Analyse in die ID3-GEOB-Frames der MP3:
* "Serato Overview": Kopf 01 05, dann Spalten zu je 16 Byte (bei den
  bekannten Versionen 240 Spalten). Die Spaltenzahl wird genommen, wie sie
  ist. Was die 16 Werte genau bedeuten (Frequenzbaender oder Amplitude), ist
  nicht dokumentiert — die Anzeige deutet sie nur als Graustufen.
* "Serato Markers2": Kopf 01 01, dann base64 (mit Zeilenumbruechen, Ende am
  ersten 00-Byte nach dem Kopf; Sonderfall Laenge 4n+1 -> 'A==' anhaengen).
  Dekodiert: Kopf 01 01, dann Eintraege "Name\\0" + uint32-BE-Laenge + Daten.
  CUE-Daten: 00, Index uint8 (0-basiert: Seratos Pad 1 = Index 0), Position
  uint32 BE in ms, 00, Farbe RGB, 00 00, Name UTF-8 nullterminiert. LOOP,
  COLOR, BPMLOCK, FLIP und Unbekanntes werden ueber die Laenge uebersprungen.
* "Serato Markers_" (aeltere Versionen) wird nicht gelesen, nur gemeldet.
Quelle: https://github.com/Holzhaus/serato-tags (docs/serato_overview.md,
docs/serato_markers2.md, scripts/serato_markers2.py). Gegen echte, von
Serato analysierte Dateien ist das hier noch nicht geprueft.

problems sind Codes, nie Nutzertext: "no_overview", "overview_format",
"no_markers2", "markers2_header", "markers2_base64", "markers2_entry",
"nur_markers_v1", "mp3:<Fehlerklasse>" (mutagen konnte die MPEG-Frames
nicht lesen; die Tags werden trotzdem versucht).

Qt-frei, nur Standardbibliothek beim Import: mutagen wird erst in
read_serato geladen (tests/test_autocue_imports_light.py — Auto-Cue-Module
ziehen beim Import kein Fremdpaket nach).
"""

from __future__ import annotations

import base64
import binascii
import struct
from dataclasses import dataclass

OVERVIEW_HEADER = b"\x01\x05"
MARKERS2_HEADER = b"\x01\x01"
OVERVIEW_COLUMN = 16
_CUE_MIN_LEN = 12  # 00, Index, ms (4), 00, RGB (3), 00 00 — danach der Name

GEOB_OVERVIEW = "Serato Overview"
GEOB_MARKERS2 = "Serato Markers2"
GEOB_MARKERS1 = "Serato Markers_"


@dataclass(frozen=True)
class Cue:
    index: int                      # 0-basiert wie in der Datei (Seratos Pad 1 = Index 0)
    ms: int                         # Position in Millisekunden
    rgb: tuple[int, int, int]
    name: str

    @property
    def slot(self) -> int:
        """Nummer fuer die Anzeige (1-basiert wie Seratos Pads)."""
        return self.index + 1


@dataclass(frozen=True)
class SeratoInfo:
    length_s: float | None                  # Tracklaenge laut mutagen; None = unbekannt
    overview: tuple[bytes, ...] | None      # Spalten zu je 16 Byte; None = keine (lesbare) Overview
    cues: tuple[Cue, ...]                   # nach index sortiert
    problems: tuple[str, ...]               # Codes (siehe Modul-Docstring)
    # Genre-Tag (TCON, erster Wert) aus demselben Lesen — fuer die Spalte
    # "Genre" der Auto-Cue-Tabelle (04.12.2026); None = keiner.
    genre: str | None = None


def parse_overview(data: bytes) -> tuple[bytes, ...] | None:
    """Inhalt von "Serato Overview" -> Spalten zu 16 Byte; None bei falschem
    Kopf, krummer Laenge oder ohne Spalte."""
    data = bytes(data)
    if data[:2] != OVERVIEW_HEADER:
        return None
    body = data[2:]
    if not body or len(body) % OVERVIEW_COLUMN:
        return None
    return tuple(body[i:i + OVERVIEW_COLUMN] for i in range(0, len(body), OVERVIEW_COLUMN))


def _markers2_payload(data: bytes) -> tuple[bytes | None, str | None]:
    """Aeusserer Rahmen -> (dekodierte Bytes, None) bzw. (None, problem)."""
    if data[:2] != MARKERS2_HEADER:
        return None, "markers2_header"
    end = data.find(b"\x00", 2)
    b64 = data[2:] if end == -1 else data[2:end]
    b64 = b64.replace(b"\n", b"").replace(b"\r", b"")
    # Serato-Eigenheit: Laenge 4n+1 -> "A==" anhaengen (Holzhaus parse()).
    pad = b"A==" if len(b64) % 4 == 1 else b"=" * (-len(b64) % 4)
    try:
        return base64.b64decode(b64 + pad, validate=True), None
    except (binascii.Error, ValueError):
        return None, "markers2_base64"


def parse_markers2(data: bytes) -> tuple[tuple[Cue, ...], tuple[str, ...]]:
    """Inhalt von "Serato Markers2" -> (cues nach index, problems). Wirft nie:
    Kaputtes ergibt die bis dahin gelesenen Cues plus einen problems-Code.
    Doppelter Index: der letzte gewinnt."""
    try:
        return _parse_markers2(bytes(data))
    except Exception:  # Schutznetz — darf nie greifen
        return (), ("markers2_entry",)


def _parse_markers2(data: bytes) -> tuple[tuple[Cue, ...], tuple[str, ...]]:
    payload, problem = _markers2_payload(data)
    if payload is None:
        return (), (problem,)
    if payload[:2] != MARKERS2_HEADER:
        return (), ("markers2_header",)
    by_index: dict[int, Cue] = {}
    problems: list[str] = []
    pos = 2
    size = len(payload)
    while pos < size:
        nul = payload.find(b"\x00", pos)
        if nul == pos:                       # leerer Name = Ende der Liste
            break
        if nul == -1:                        # Name ohne Ende
            problems.append("markers2_entry")
            break
        name = payload[pos:nul]
        pos = nul + 1
        if pos + 4 > size:
            problems.append("markers2_entry")
            break
        (length,) = struct.unpack(">I", payload[pos:pos + 4])
        pos += 4
        if pos + length > size:
            problems.append("markers2_entry")
            break
        body = payload[pos:pos + length]
        pos += length
        if name != b"CUE":
            continue                         # LOOP, COLOR, BPMLOCK, FLIP, Unbekanntes
        if length < _CUE_MIN_LEN:
            if "markers2_entry" not in problems:
                problems.append("markers2_entry")
            continue
        index = body[1]
        (ms,) = struct.unpack(">I", body[2:6])
        rgb = (body[7], body[8], body[9])
        label = body[12:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        by_index[index] = Cue(index, ms, rgb, label)
    cues = tuple(by_index[i] for i in sorted(by_index))
    return cues, tuple(problems)


def _unwrap_os_error(exc: BaseException) -> None:
    """mutagen verpackt OSError in MutagenError (raise MutagenError(e) from e):
    die Ursache weiterwerfen, damit fehlt/gesperrt als OSError herauskommt."""
    cause = exc.__cause__
    if isinstance(cause, OSError):
        raise cause from None


def read_serato(path) -> SeratoInfo:
    """Overview, Cues und Laenge einer MP3 (ID3-GEOB). Die Datei ist nur fuer
    die Dauer des Lesens offen (Tag-Bereich + der Anfang der Audiodaten;
    ein Cover zaehlt voll mit, mutagen liest den ganzen ID3-Block).

    Fehlende oder gesperrte Datei: OSError (FileNotFoundError,
    PermissionError, ...). Datei ohne MPEG-Frames oder ohne ID3: KEIN Fehler,
    sondern SeratoInfo mit problems (length_s None, wenn unbekannt)."""
    from mutagen import MutagenError            # lazy: Auto-Cue-Module bleiben leicht
    from mutagen.id3 import ID3
    from mutagen.mp3 import MP3

    problems: list[str] = []
    length_s: float | None = None
    tags = None
    with open(path, "rb") as fh:
        try:
            audio = MP3(fh)
        except MutagenError as exc:
            _unwrap_os_error(exc)
            problems.append(f"mp3:{type(exc).__name__}")
            # MPEG nicht lesbar -> die Tags trotzdem versuchen (gleiches Handle).
            fh.seek(0)
            try:
                tags = ID3(fh)
            except MutagenError as exc2:
                _unwrap_os_error(exc2)
                tags = None
        else:
            info = getattr(audio, "info", None)
            length = getattr(info, "length", None)
            if length and length > 0:
                length_s = float(length)
            tags = audio.tags

    geobs = {}
    if tags is not None:
        for frame in tags.getall("GEOB"):
            geobs.setdefault(frame.desc, frame.data)

    overview = None
    raw_overview = geobs.get(GEOB_OVERVIEW)
    if raw_overview is None:
        problems.append("no_overview")
    else:
        overview = parse_overview(raw_overview)
        if overview is None:
            problems.append("overview_format")

    cues: tuple[Cue, ...] = ()
    raw_markers2 = geobs.get(GEOB_MARKERS2)
    if raw_markers2 is not None:
        cues, marker_problems = parse_markers2(raw_markers2)
        problems.extend(marker_problems)
    elif GEOB_MARKERS1 in geobs:
        problems.append("nur_markers_v1")
    else:
        problems.append("no_markers2")
    return SeratoInfo(length_s, overview, cues, tuple(problems), _genre(tags))


def _genre(tags) -> str | None:
    """Erster TCON-Wert, getrimmt (wie Exporter._read_tags); None ohne."""
    try:
        frame = tags.get("TCON") if tags is not None else None
        if not frame or not frame.text:
            return None
        return str(frame.text[0]).strip() or None
    except Exception:
        return None


def cue_x(ms: int, length_s: float | None, width: int) -> int | None:
    """Position ms -> Pixel-Spalte 0..width-1 in einem Feld der Breite width.
    None, wenn die Laenge fehlt/<= 0, width <= 0, ms < 0 oder ms > Laenge."""
    if length_s is None or not length_s > 0 or width <= 0 or ms < 0:
        return None
    total_ms = length_s * 1000.0
    if ms > total_ms:
        return None
    x = int(round(ms / total_ms * (width - 1)))
    return max(0, min(width - 1, x))


def x_fraction(x: float, width: int) -> float:
    """Umkehrung von cue_x: Pixel-Spalte x in einem Feld der Breite width ->
    Anteil 0..1 der Tracklaenge (geklemmt). Ein Klick auf die Spalte einer
    Cue-Linie landet so am Cue (Auto-Cue-Modul: in der Waveform abspielen,
    01.12.2026)."""
    if width <= 1:
        return 0.0
    return max(0.0, min(1.0, float(x) / (width - 1)))
