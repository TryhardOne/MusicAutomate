"""Genre-Liste fuer das Autocomplete des Genre-Moduls: Config-Key "genres"
(config.json), eine Liste von Genre-Namen, frei editierbar.

Woher die Liste kommt: EINMALIG aus den Genre-Tags der Library (Ordnername !=
Tag: 'Techno RAW' liegt im Ordner 'Techno', der Tag bleibt) — der Scan laeuft
nur, solange die Liste leer ist (GenrePage.refresh, im Worker; die Library
liegt ggf. auf einem Cloud-Laufwerk). Danach wird nie wieder gescannt: jedes im Genre-Modul
gespeicherte neue Genre haengt add_genre() an die Liste an.
"""

import os

import mutagen.flac
import mutagen.id3
import mutagen.wave

from musicautomate.core.config import Config
from musicautomate.core.audio_formats import ID3_CHUNK_EXTENSIONS, open_id3_chunk_file
from musicautomate.core.genre_detector import SUPPORTED_EXTENSIONS

CONFIG_KEY = "genres"

# Namen, die KEIN Genre sind und nie vorgeschlagen/aufgenommen werden
# (casefold-Vergleich): "Hard" ist ein Tag-Fragment ("Hard Techno",
# "Hardstyle" ...), kein eigenes Genre (Stand 11.10.2026). Es war ueber einen
# Datei-Tag in die Liste geraten; weil add_genre/scan jeden Tag uebernehmen,
# muss die Sperre hier im Code sitzen — ein reines Loeschen aus der
# config.json kaeme beim naechsten Tag mit "Hard" zurueck.
EXCLUDED_GENRES = frozenset({"hard"})

_AUDIO_SUFFIXES = tuple(SUPPORTED_EXTENSIONS)


def is_valid_genre(genre) -> bool:
    """True fuer einen nicht-leeren Genre-Namen, der nicht gesperrt ist."""
    name = str(genre).strip() if genre is not None else ""
    return bool(name) and name.casefold() not in EXCLUDED_GENRES


def load_genres(cfg=None) -> list[str]:
    """Genres aus der Config in gespeicherter Reihenfolge; Leereintraege und
    gesperrte Namen werden ignoriert, Schreibvarianten (Gross/Klein) nur
    einmal genommen."""
    cfg = Config() if cfg is None else cfg
    raw = cfg.get(CONFIG_KEY) or []
    if not isinstance(raw, list):
        return []
    genres: list[str] = []
    seen: set[str] = set()
    for value in raw:
        genre = str(value).strip() if value is not None else ""
        if not is_valid_genre(genre) or genre.casefold() in seen:
            continue
        seen.add(genre.casefold())
        genres.append(genre)
    return genres


def save_genres(genres, cfg=None) -> None:
    """Schreibt die Liste in die Config; gesperrte Namen fallen dabei raus,
    damit sich die config.json beim naechsten Speichern selbst bereinigt."""
    cfg = Config() if cfg is None else cfg
    cfg[CONFIG_KEY] = [g for g in genres if is_valid_genre(g)]
    cfg.save()


def add_genre(genre: str, cfg=None) -> bool:
    """Haengt ein neues Genre an die Liste an (Schreibvariante eines bekannten
    zaehlt als bekannt, gesperrte Namen werden abgelehnt). True, wenn es neu
    war."""
    genre = (genre or "").strip()
    if not is_valid_genre(genre):
        return False
    cfg = Config() if cfg is None else cfg
    known = load_genres(cfg)
    if genre.casefold() in {g.casefold() for g in known}:
        return False
    save_genres(known + [genre], cfg)
    return True


def remove_genre(genre: str, cfg=None) -> bool:
    """Nimmt ein Genre (Schreibweise egal) aus der Liste — Entf im
    Autocomplete-Popup (01.11.2026: ein versehentliches Enter auf ein Tipp-
    Fragment wie "Hardc" landete fuer immer in der Liste). True, wenn es
    drin war. Tags in Dateien bleiben unberuehrt."""
    genre = (genre or "").strip()
    if not genre:
        return False
    cfg = Config() if cfg is None else cfg
    known = load_genres(cfg)
    kept = [g for g in known if g.casefold() != genre.casefold()]
    if len(kept) == len(known):
        return False
    save_genres(kept, cfg)
    return True


def _read_genre(path: str) -> str:
    """Genre-Tag der Datei ("" = keins). Wirft bei Lesefehlern."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp3":
        try:
            frame = mutagen.id3.ID3(path).get("TCON")
        except mutagen.id3.ID3NoHeaderError:
            return ""
    elif ext == ".flac":
        genres = mutagen.flac.FLAC(path).get("genre")
        return genres[0].strip() if genres and genres[0].strip() else ""
    elif ext in ID3_CHUNK_EXTENSIONS:
        tags = open_id3_chunk_file(path).tags
        frame = tags.get("TCON") if tags else None
    else:
        return ""
    return str(frame).strip() if frame and str(frame).strip() else ""


def _audio_files(root: str, cancel_check):
    """Alle Audio-Dateien unter root (rekursiv, ohne Junctions/Symlinks)."""
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = sorted(entries, key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in children:
            if cancel_check and cancel_check():
                return
            try:
                if entry.is_junction() or entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                    continue
            except OSError:
                continue
            if entry.name.lower().endswith(_AUDIO_SUFFIXES):
                yield entry.path


def scan_library_genres(library_dir: str, cancel_check=None) -> list[str] | None:
    """Einmaliger Scan: alle Genre-Tags der Library, haeufigste zuerst,
    Schreibvarianten (Gross/Klein) zur haeufigsten zusammengefasst. None, wenn
    die Library nicht erreichbar ist oder der Scan abgebrochen wurde."""
    if not library_dir or not os.path.isdir(library_dir):
        return None
    counts: dict[str, int] = {}
    for path in _audio_files(library_dir, cancel_check):
        try:
            genre = _read_genre(path)
        except Exception:
            continue  # gesperrt / weg: dieser Track zaehlt eben nicht
        if is_valid_genre(genre):
            counts[genre] = counts.get(genre, 0) + 1
    if cancel_check and cancel_check():
        return None
    by_fold: dict[str, dict[str, int]] = {}
    for genre, n in counts.items():
        by_fold.setdefault(genre.casefold(), {})[genre] = n
    merged = {
        max(variants, key=lambda v: (variants[v], sum(c.islower() for c in v), v)): sum(variants.values())
        for variants in by_fold.values()
    }
    return sorted(merged, key=lambda g: (-merged[g], g.casefold()))
