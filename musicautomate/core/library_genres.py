"""Genres der eigenen Library je Artist und Remixer: eine Stimme fuer die
Genre-Abstimmung (core/genre_vote) und die Beispiele des Klang-Modells.

Quelle ist die Serato-Datenbank ('_Serato_/database V2'), wenn sie Tracks des
Library-Ordners kennt: eine Datei, einmal je Lauf gelesen, statt tausender
Tag-Lesungen auf einem Netzlaufwerk. Ohne Serato bleibt die Zaehlung, die der
letzte Bau des Klang-Modells mitgespeichert hat (to_counts/from_counts).

Nur Standardbibliothek beim Import (der Klang-Prozess und reine Tests laden
das Modul); mutagen erst in read_tags.

Messung 15.12.2026 (an einer Stichprobe, nur aeltere Tracks derselben Artists als
Stimmen): antwortet bei 48 %, davon 63 % richtig; ab 67 % Einigkeit.
"""

from __future__ import annotations

import os
import re
import struct
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Mapping

from musicautomate.core.audio_formats import AUDIO_EXTENSIONS as _APP_AUDIO_EXTENSIONS
from musicautomate.core.genre_rules import genre_key

AUDIO_EXTENSIONS = tuple(_APP_AUDIO_EXTENSIONS)

COUNTS_VERSION = 1

# Platzhalter des Genre-Laufs und gesperrte Namen (genre_list.EXCLUDED_GENRES):
# sie sagen nichts ueber das Genre eines Artists.
_NOT_GENRES = frozenset({"unusual", "conflict", "unknown", "hard"})
# Was als Library-Ordner nicht taugt (wie Exporter.library_folder), etwa der
# rohe Beatport-Sammelwert 'Hard Dance / Hardcore / Neo Rave'.
_BAD_FOLDER_CHARS_RE = re.compile(r'[\\/:*?"<>|]')

# Wie library_index.split_artist_names; hier kopiert, weil library_index ueber
# i18n PySide6 laedt (Gleichheit prueft tests/test_library_genres.py).
_ARTIST_SPLIT_RE = re.compile(
    r"\s*[,;&]\s*"
    r"|\s+(?:feat\.?|ft\.?|featuring|vs\.?)\s+"
    r"|\s+(?-i:X)\s+(?!\s*(?:[,;&]|(?:feat\.?|ft\.?|featuring|vs\.?)\s))"
    r"|\s+(?-i:x)\s+",
    re.IGNORECASE,
)
# Mix-Woerter vor 'Edit'/'Remix': sie gehoeren nicht zum Namen des Remixers. Nur
# diese Liste, kein beliebiges Wort: sonst wird aus 'Paul Kalkbrenner Remix' der
# Remixer 'Paul' und teilt sich die Stimmen mit jedem anderen Paul (Audit 16.12.2026).
# 'hard techno' steht nicht als Paar da: 'hard' und 'techno' decken es schon ab, und
# zwei Lesarten je Wortpaar liessen die Suche bei langen Titeln explodieren.
# Grenze: ein Name, der auf ein Mix-Wort endet ('Dr. Bounce'), wird gekuerzt.
_MIX_WORDS = (
    "extended", "radio", "original", "club", "vip", "short", "live", "festival", "official", "unofficial",
    "hard", "hard-techno", "hardtechno", "hard dance", "hardcore", "hardstyle", "hypertechno", "schranz", "techno",
    "bounce", "big room", "mainstage", "trance", "house", "tech house", "deep house", "uptempo", "frenchcore",
)
_MIX_WORD_PATTERN = "|".join(re.escape(w).replace(r"\ ", r"[\s-]?") for w in sorted(_MIX_WORDS, key=len, reverse=True))
# Remixer im Titel: 'Song (R Remix)', 'Song [R & Q Edit]', "Song (R's Bootleg)", 'Song (R Extended Remix)'.
_REMIX_RE = re.compile(
    r"[(\[]([^()\[\]]+?)(?:['’]s?)?\s+(?:(?:" + _MIX_WORD_PATTERN + r"|\d{4})\s+)*"
    r"(?:remix|rmx|edit|bootleg|flip|rework|mashup)\b",
    re.IGNORECASE)
_GENERIC_REMIXERS = frozenset({re.sub(r"[\s-]", "", w) for w in _MIX_WORDS} | {"dj"})
_PAREN_RE = re.compile(r"\(.*?\)")
_NON_WORD_RE = re.compile(r"[\W_]+")
# Buchstaben, die Unicode nicht in Grundbuchstabe und Zeichen zerlegt.
_LETTER_MAP = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})


@dataclass(frozen=True)
class LibraryTrack:
    path: str
    artist: str
    title: str
    genre: str
    added: float | None = None


def usable_genre(genre: str | None) -> bool:
    """Taugt der Tag als Genre-Stimme: nicht leer, kein Platzhalter, als
    Library-Ordner brauchbar."""
    name = (genre or "").strip() if isinstance(genre, str) else ""
    if not name or name.casefold() in _NOT_GENRES:
        return False
    return not _BAD_FOLDER_CHARS_RE.search(name) and not any(ord(c) < 32 for c in name)


def split_artist_names(artist: str) -> tuple[str, ...]:
    return tuple(p.strip() for p in _ARTIST_SPLIT_RE.split(artist or "") if p.strip())


def _fold(text: str) -> str:
    """Kleinschreibung ohne Akzente und Satzzeichen. Nicht-lateinische Buchstaben
    bleiben: sonst waere 'ДЕТИ RAVE' derselbe Name wie 'Rave' und ein rein
    kyrillischer Artist haette gar keinen Schluessel."""
    text = unicodedata.normalize("NFKD", (text or "").casefold().translate(_LETTER_MAP))
    return _NON_WORD_RE.sub("", "".join(c for c in text if not unicodedata.combining(c)))


def name_key(name: str) -> str:
    """'AMØN' = 'Amon', 'DJ Ruffneck (NL)' = 'dj ruffneck'."""
    return _fold(_PAREN_RE.sub("", name or "")) or _fold(name)


def _names(artist: str, title: str) -> tuple[list[str], list[str]]:
    """(Remixer aus dem Titel, Artists) als Schluessel."""
    remixers: list[str] = []
    m = _REMIX_RE.search(title or "")
    if m:
        for n in split_artist_names(m.group(1)):
            k = name_key(n)
            if k and k not in _GENERIC_REMIXERS and not k.isdigit() and k not in remixers:
                remixers.append(k)
    artists: list[str] = []
    for n in split_artist_names(artist or ""):
        k = name_key(n)
        if k and k not in artists:
            artists.append(k)
    return remixers, artists


def _track_key(artist: str, title: str) -> str:
    # Titel samt Klammern: ein Remix oder eine andere Fassung ist ein anderer Track.
    return name_key(artist) + "|" + _fold(title)


# ---------------------------------------------------------------------------
# Serato
# ---------------------------------------------------------------------------

def _chunks(data: bytes):
    """(Tag, Inhalt) der Serato-Bloecke; ein abgeschnittener Block endet still."""
    i, n = 0, len(data)
    while i + 8 <= n:
        tag = data[i:i + 4]
        size = struct.unpack(">I", data[i + 4:i + 8])[0]
        if i + 8 + size > n:
            return
        yield tag, data[i + 8:i + 8 + size]
        i += 8 + size


def _serato_tracks(data: bytes) -> list[dict]:
    if not data.startswith(b"vrsn"):
        return []
    out = []
    for tag, body in _chunks(data):
        if tag != b"otrk":
            continue
        fields: dict = {}
        for ftag, value in _chunks(body):
            name = ftag.decode("latin1")
            if name in ("pfil", "tart", "tsng", "tgen"):
                fields[name] = value.decode("utf-16-be", "replace")
            elif name == "uadd" and len(value) == 4:
                fields[name] = struct.unpack(">I", value)[0]
        if fields.get("pfil"):
            out.append(fields)
    return out


def _map_path(pfil: str, database: Path, library_dir: Path) -> Path | None:
    """Pfad eines Serato-Eintrags im Library-Ordner, sonst None.

    Serato speichert Pfade ohne Laufwerk, relativ zum Laufwerk der Datenbank.
    Liegt die Datenbank als Kopie woanders (Sicherung, anderer Rechner),
    zaehlt der Teil hinter dem letzten Ordner mit dem Namen des Library-
    Ordners."""
    parts = [p for p in PurePosixPath(pfil.replace("\\", "/")).parts if p not in ("/", "")]
    if not parts:
        return None
    direct = Path(database.anchor or "/").joinpath(*parts)
    try:
        return library_dir / direct.relative_to(library_dir)
    except ValueError:
        pass
    want = library_dir.name.casefold()
    if not want:
        return None
    for i in range(len(parts) - 2, -1, -1):
        if parts[i].casefold() == want:
            return library_dir.joinpath(*parts[i + 1:])
    return None


def _filename_artist_title(path: Path) -> tuple[str, str]:
    stem = path.stem
    artist, sep, title = stem.partition(" - ")
    if sep:
        return artist.strip(), title.strip()
    return "", stem.strip()


def read_serato(database: Path, library_dir: str) -> list[LibraryTrack]:
    """Tracks des Library-Ordners aus der Serato-Datenbank (nur lesend).

    Leer, wenn die Datei fehlt, kaputt ist oder zu einem anderen Ordner
    gehoert. Zur Probe muss mindestens eine von bis zu fuenf zugeordneten
    Dateien wirklich im Library-Ordner liegen: ein gleichnamiger Ordner eines
    anderen Rechners zaehlt sonst mit."""
    if not library_dir:
        return []
    try:
        data = Path(database).read_bytes()
    except OSError:
        return []
    lib = Path(os.path.abspath(library_dir))
    tracks: list[LibraryTrack] = []
    for fields in _serato_tracks(data):
        path = _map_path(fields["pfil"], Path(database), lib)
        if path is None or not path.name.lower().endswith(AUDIO_EXTENSIONS):
            continue
        artist = (fields.get("tart") or "").strip()
        title = (fields.get("tsng") or "").strip()
        if not artist or not title:
            fa, ft = _filename_artist_title(path)
            artist, title = artist or fa, title or ft
        added = fields.get("uadd")
        tracks.append(LibraryTrack(path=str(path), artist=artist, title=title,
                                   genre=(fields.get("tgen") or "").strip(),
                                   added=float(added) if added else None))
    if not tracks:
        return []
    if not any(os.path.exists(t.path) for t in tracks[:5]):
        return []
    return tracks


def _candidates(library_dir: str) -> list[Path]:
    lib = Path(os.path.abspath(library_dir))
    out = [lib.parent / "_Serato_" / "database V2", Path(lib.anchor) / "_Serato_" / "database V2"]
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if home:
        out.append(Path(home) / "Music" / "_Serato_" / "database V2")
    seen, unique = set(), []
    for p in out:
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            unique.append(p)
    return unique


def _find_serato(library_dir: str) -> tuple[Path | None, list[LibraryTrack]]:
    if not library_dir:
        return None, []
    for db in _candidates(library_dir):
        if not db.is_file():
            continue
        tracks = read_serato(db, library_dir)
        if tracks:
            return db, tracks
    return None, []


def serato_database(library_dir: str) -> Path | None:
    """Die Serato-Datenbank, die Tracks dieses Ordners kennt: neben dem
    Library-Ordner, im Stamm seines Laufwerks oder unter %USERPROFILE%\\Music.
    Liest die Datei: nur im Hintergrund aufrufen."""
    return _find_serato(library_dir)[0]


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------

def _first_text(tags, *keys) -> str:
    for key in keys:
        try:
            value = tags.get(key)
        except Exception:
            value = None
        if value is None:
            continue
        text = getattr(value, "text", value)
        if isinstance(text, (list, tuple)):
            text = text[0] if text else ""
        text = str(text).strip()
        if text:
            return text
    return ""


def _read_one(path: str) -> tuple[str, str, str]:
    # Je Endung wie der Genre-Detektor: ID3 direkt (auch ohne lesbare
    # Audio-Rahmen), ID3-Chunk in WAV/AIFF, Vorbis-Kommentare in FLAC.
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".mp3":
            import mutagen.id3
            tags = mutagen.id3.ID3(path)
        elif ext == ".flac":
            import mutagen.flac
            tags = mutagen.flac.FLAC(path).tags
        else:
            from musicautomate.core.audio_formats import open_id3_chunk_file
            tags = open_id3_chunk_file(path).tags
    except Exception:
        return "", "", ""
    if tags is None:
        return "", "", ""
    return (_first_text(tags, "TPE1", "artist", "ARTIST"),
            _first_text(tags, "TIT2", "title", "TITLE"),
            _first_text(tags, "TCON", "genre", "GENRE"))


def _added_time(st: os.stat_result) -> float:
    # Windows: st_ctime ist der Anlagezeitpunkt; das Taggen aendert ihn nicht.
    birth = getattr(st, "st_birthtime", None)
    if birth:
        return float(birth)
    return float(st.st_ctime if os.name == "nt" else st.st_mtime)


def read_tags(library_dir: str, *, on_progress: Callable[[int, int], None] | None = None,
              cancel_check: Callable[[], bool] | None = None) -> list[LibraryTrack]:
    """Artist, Titel und Genre aller Tracks des Ordners aus den Tags (ohne
    Serato). Fehlen Artist oder Titel, gilt der Dateiname 'Artist - Titel'.
    Abbruch liefert, was bis dahin gelesen ist. Liest jede Datei: nur im
    Hintergrund aufrufen."""
    files: list[str] = []
    if not library_dir or not os.path.isdir(library_dir):
        return []
    for root, _dirs, names in os.walk(library_dir):
        for name in names:
            if name.lower().endswith(AUDIO_EXTENSIONS):
                files.append(os.path.join(root, name))
    files.sort()
    tracks: list[LibraryTrack] = []
    total = len(files)
    for i, path in enumerate(files):
        if cancel_check is not None and cancel_check():
            break
        artist, title, genre = _read_one(path)
        if not artist or not title:
            fa, ft = _filename_artist_title(Path(path))
            artist, title = artist or fa, title or ft
        try:
            added = _added_time(os.stat(path))
        except OSError:
            added = None
        tracks.append(LibraryTrack(path=path, artist=artist, title=title, genre=genre, added=added))
        if on_progress is not None:
            on_progress(i + 1, total)
    return tracks


# ---------------------------------------------------------------------------
# Zaehlung
# ---------------------------------------------------------------------------

class ArtistGenres:
    """Genres je Artist/Remixer. Ein Track zaehlt fuer seine Remixer, ohne
    Remixer fuer seine Artists (Remixe tragen das Genre des Remixers)."""

    def __init__(self):
        self._names: dict[str, Counter] = {}
        self._tracks: dict[str, Counter] = {}
        self._spell: dict[str, Counter] = {}

    def _add(self, artist: str, title: str, genre: str, n: int = 1) -> None:
        remixers, artists = _names(artist, title)
        group = remixers or artists
        if not group:
            return
        for name in group:
            self._names.setdefault(name, Counter())[genre] += n
        self._tracks.setdefault(_track_key(artist, title), Counter())[genre] += n

    def _canonical(self, genre: str) -> str | None:
        genre = (genre or "").strip()
        if not usable_genre(genre):
            return None
        key = genre_key(genre)
        spellings = self._spell.get(key)
        if spellings:
            return max(spellings, key=lambda s: (spellings[s], s))
        return genre

    @classmethod
    def from_tracks(cls, tracks: Iterable[LibraryTrack]) -> "ArtistGenres":
        self = cls()
        usable = [t for t in tracks if usable_genre(t.genre)]
        # Schreibweisen zuerst zaehlen: 'Techno RAW' und 'techno raw' sind ein Genre.
        for t in usable:
            g = t.genre.strip()
            self._spell.setdefault(genre_key(g), Counter())[g] += 1
        for t in usable:
            self._add(t.artist, t.title, self._canonical(t.genre))
        return self

    @classmethod
    def from_counts(cls, doc: Mapping | None) -> "ArtistGenres":
        """Gegenstueck zu to_counts; Unlesbares wird uebersprungen."""
        self = cls()
        if not isinstance(doc, Mapping) or doc.get("v") != COUNTS_VERSION:
            return self
        for attr, key in (("_names", "names"), ("_tracks", "tracks"), ("_spell", "spell")):
            table = doc.get(key)
            if not isinstance(table, Mapping):
                continue
            target = getattr(self, attr)
            for name, counts in table.items():
                if not isinstance(name, str) or not isinstance(counts, Mapping):
                    continue
                c = Counter({g: int(n) for g, n in counts.items()
                             if isinstance(g, str) and isinstance(n, int) and not isinstance(n, bool) and n > 0})
                if c:
                    target[name] = c
        return self

    def to_counts(self) -> dict:
        return {
            "v": COUNTS_VERSION,
            "names": {k: dict(v) for k, v in self._names.items()},
            "tracks": {k: dict(v) for k, v in self._tracks.items()},
            "spell": {k: dict(v) for k, v in self._spell.items()},
        }

    def shares(self, artist: str, title: str) -> dict[str, float]:
        """Genre -> Anteil der Stimmen (Summe 1): erst die Remixer aus dem
        Titel, ohne deren Stimmen die Artists. Der Track selbst (gleicher
        Artist und Titel) zaehlt nicht mit."""
        remixers, artists = _names(artist, title)
        own = self._tracks.get(_track_key(artist, title), Counter())
        # Der Track zaehlte fuer seine Remixer, sonst fuer seine Artists.
        own_group = "remixers" if remixers else "artists"
        for group_name, group in (("remixers", remixers), ("artists", artists)):
            votes: Counter = Counter()
            for name in group:
                votes.update(self._names.get(name, Counter()))
                if group_name == own_group:
                    votes.subtract(own)
            votes = Counter({g: n for g, n in votes.items() if n > 0})
            total = sum(votes.values())
            if total:
                return {g: n / total for g, n in votes.most_common()}
        return {}

    def spell(self, genre: str) -> str:
        """Schreibweise der Library fuer genre, sonst genre unveraendert."""
        spellings = self._spell.get(genre_key(genre or ""))
        if not spellings:
            return genre
        return max(spellings, key=lambda s: (spellings[s], s))


def load(library_dir: str, *, saved_counts: Mapping | None = None) -> tuple[ArtistGenres | None, str]:
    """Zaehlung fuer einen Lauf: ('serato') aus der Serato-Datenbank, sonst
    ('modell') die mit dem Klang-Modell gespeicherte, sonst (None, '').
    Liest die Datenbank: nur im Hintergrund aufrufen."""
    _db, tracks = _find_serato(library_dir)
    if tracks:
        return ArtistGenres.from_tracks(tracks), "serato"
    if saved_counts:
        counts = ArtistGenres.from_counts(saved_counts)
        if counts._names:
            return counts, "modell"
    return None, ""
