"""Export-Kriterien: prueft VOR dem Export, ob jeder Track die Pipeline
durchlaufen hat. Pro Kriterium ein Schalter in den Einstellungen (Default:
alle an):

  genre    Genre-Modul erledigt: Genre-Tag gesetzt, kein Marker (Unknown /
           UNUSUAL / CONFLICT), als Library-Ordner brauchbar, Artist-/Titel-Tag
           passen zum Dateinamen — also alles, was auch Exporter.scan verlangt —
           und bestätigt (Marker TXXX:MUSICAUTOMATE_GENRE für genau dieses Genre)
  cover    Cover-Status "ok" wie im Cover-Modul (vorhanden, kein bekanntes
           Platzhalter-Cover, nicht korrupt)
  mp3gain  das MP3Gain-Modul hat den Track verarbeitet (MP3Gain.gain_applied)

Erfuellt ein Track ein aktives Kriterium nicht, startet die Export-Page den
Export nicht und listet die Tracks mit ihren offenen Kriterien auf. Fehlt beim
Genre NUR die Bestaetigung (Code "unconfirmed"), laesst sie sich in dieser
Liste nachholen: confirm_genre().

Geprueft wird genau, was der Export anfasst: mit Dump JEDE Audio-Datei direkt
im Quellordner (auch Tracks ohne Export-Aktion landen im Dump, Exporter.execute
Phase 2), ohne Dump nur die Dateien des Plans (filenames). Das Ergebnis nennt
die gepruefte Menge; der Dump wird danach auf sie begrenzt.

precheck() buendelt das mit einem FRISCHEN Export-Plan: exportiert wird, was
im selben Durchgang gescannt und geprueft wurde — nicht der evtl. veraltete
Plan der Export-Tabelle.

Liest Tags und Cover jeder Datei; der Quellordner liegt ggf. auf einem Cloud-Laufwerk — nur aus
einem Worker-Thread rufen (ExportCriteriaWorker), nie auf dem GUI-Thread.
"""

import os
from pathlib import Path

from musicautomate.core.cover_fetcher import CoverArtFetcher
from musicautomate.core.exporter import Exporter
from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.i18n import t
from musicautomate.core.mp3gain import MP3Gain


# Reihenfolge = Reihenfolge in Einstellungen, Dialog und Log.
CRITERIA = ("genre", "cover", "mp3gain")

CONFIG_KEYS = {
    "genre": "export_require_genre",
    "cover": "export_require_cover",
    "mp3gain": "export_require_mp3gain",
}

# Anzeige-Namen (laufen beim Anzeigen durch t()).
LABELS = {"genre": "Genre", "cover": "Cover", "mp3gain": "MP3Gain"}

# Platzhalter des Genre-Scans fuer "nicht eindeutig erkannt" — stehen als
# Genre-Tag in der Datei, sind aber kein Genre (der Export legte sonst einen
# Library-Ordner "CONFLICT" an). Vergleich ohne Gross-/Kleinschreibung.
GENRE_MARKERS = ("Unknown", "UNUSUAL", "CONFLICT")
_MARKERS_FOLDED = frozenset(m.casefold() for m in GENRE_MARKERS)


def enabled_criteria(cfg) -> list[str]:
    """Die in der Config aktivierten Kriterien (fehlender Key = aktiv)."""
    return [c for c in CRITERIA if cfg.get(CONFIG_KEYS[c], True)]


def _failure(criterion: str, code: str, text: str, **extra) -> dict:
    return {"criterion": criterion, "code": code, "text": text, **extra}


def _check_genre(filepath: str) -> dict | None:
    genre, artist_tag, title_tag, confirmed = Exporter._read_tags(filepath)
    if not genre:
        return _failure("genre", "missing", t("fehlt"))
    if genre.casefold() in _MARKERS_FOLDED:
        return _failure("genre", "marker", t("ungültig: {genre}").format(genre=genre))
    # Die beiden Gates aus Exporter.scan: solche Tracks exportiert scan nicht
    # in die Library (roter Hinweis) — im Dump landeten sie trotzdem.
    if Exporter.library_folder(genre)[1] is None:
        return _failure("genre", "invalid_path", t("ungültig: {genre}").format(genre=genre))
    stem = os.path.splitext(os.path.basename(filepath))[0]
    expected = GenreDetector.expected_filename_tags(stem)
    if expected is not None and (artist_tag, title_tag) != expected:
        return _failure("genre", "tags_mismatch", t("Genre-Scan nötig"))
    # Zuletzt: nur ein vom Genre-Modul bestaetigtes Genre (Marker passt zum
    # Genre-Tag, siehe GenreDetector._confirmed_source) gilt als erledigt.
    if confirmed is None:
        # Das Genre mitgeben: der Dialog "Export nicht möglich" zeigt es an
        # und kann genau dieses bestaetigen (confirm_genre).
        return _failure("genre", "unconfirmed", t("nicht bestätigt"), genre=genre)
    return None


def confirm_genre(filepath: str, expected_genre: str | None = None) -> dict | None:
    """Bestaetigt das vorhandene Genre eines Tracks — derselbe Schreibvorgang
    wie Enter im Genre-Modul (GenrePage._confirm_unchanged): Genre-Tag samt
    Marker, Quelle 'manual', Genre kapitalisiert wie dort.

    Geschrieben wird NUR, wenn das Genre-Kriterium an nichts anderem scheitert
    als an der fehlenden Bestaetigung; ein fehlendes/ungueltiges Genre oder
    Tags, die nicht zum Dateinamen passen, bleiben Sache des Genre-Moduls.
    Danach wird NEU geprueft. Rueckgabe wie _check_genre: None = Kriterium
    erfuellt, sonst der (verbleibende) Befund — auch wenn der Write scheiterte.

    expected_genre: das Genre, das der Nutzer gesehen und bestaetigt hat. Steht
    inzwischen ein anderes in der Datei (anderes Programm, Sync von einem
    anderen Rechner), wird NICHT geschrieben — bestaetigt wird nie etwas, das
    er nicht gesehen hat; zurueck kommt der frische Befund mit dem neuen Genre.

    Schreibt in den Quellordner (Cloud-Laufwerk): nur aus einem Worker-Thread rufen."""
    failure = _check_genre(filepath)
    if failure is None or failure["code"] != "unconfirmed":
        return failure
    genre = failure["genre"]
    if expected_genre is not None and genre != expected_genre:
        return failure
    value = GenreDetector._capitalize_genre(genre) or genre
    GenreDetector.bare()._write_genre_tag(Path(filepath), value, source="manual")
    return _check_genre(filepath)


def _check_cover(filepath: str) -> dict | None:
    try:
        status = CoverArtFetcher._get_status(filepath)
    except Exception:
        return _failure("cover", "unreadable", t("nicht lesbar"))
    if status == "ok":
        return None
    texts = {"missing": t("fehlt"), "bad": t("Platzhalter-Cover"), "corrupt": t("beschädigt")}
    return _failure("cover", status, texts.get(status, status))


def _check_mp3gain(filepath: str, analyzed_index: dict) -> dict | None:
    if not filepath.lower().endswith(".mp3"):
        # WAV/FLAC/AIFF konvertiert erst das Cover-Modul zu MP3.
        # Das MP3Gain-Modul listet sie gar nicht — der Hinweis zeigt dorthin,
        # wo sie zu MP3 werden.
        return _failure("mp3gain", "not_mp3", t("keine MP3 – erst Cover-Modul"))
    if MP3Gain.gain_applied(filepath, analyzed_index):
        return None
    return _failure("mp3gain", "pending", t("nicht ausgeführt"))


def check_track(filepath: str, criteria, analyzed_index: dict) -> list[dict]:
    """Die NICHT erfuellten Kriterien eines Tracks, in CRITERIA-Reihenfolge —
    je {"criterion", "code", "text"}. Leere Liste = alles erfuellt."""
    failed = []
    for criterion in CRITERIA:
        if criterion not in criteria:
            continue
        if criterion == "genre":
            failure = _check_genre(filepath)
        elif criterion == "cover":
            failure = _check_cover(filepath)
        else:
            failure = _check_mp3gain(filepath, analyzed_index)
        if failure is not None:
            failed.append(failure)
    return failed


def check_directory(base_dir: str, criteria, filenames=None,
                    progress_cb=None, cancel_check=None) -> dict | None:
    """Prueft die Audio-Dateien direkt in base_dir — alle, oder nur die in
    filenames genannten (Export ohne Dump: nur der Plan).

    Rueckgabe {"checked": Anzahl, "filenames": gepruefte Dateinamen,
    "violations": [{"filename", "failed"}, ...]} — beides nach Dateiname
    sortiert, violations nur Tracks mit offenen Kriterien. None bei Abbruch
    ueber cancel_check.
    """
    wanted = None if filenames is None else set(filenames)
    names = sorted(
        (
            f for f in os.listdir(base_dir)
            if f.lower().endswith(Exporter.SUPPORTED_EXTS)
            and (wanted is None or f in wanted)
            and os.path.isfile(os.path.join(base_dir, f))
        ),
        key=str.lower,
    )
    analyzed_index = MP3Gain._load_analyzed() if "mp3gain" in criteria else {}
    total = len(names)
    violations = []
    for i, filename in enumerate(names, 1):
        if cancel_check and cancel_check():
            return None
        failed = check_track(os.path.join(base_dir, filename), criteria, analyzed_index)
        if failed:
            violations.append({"filename": filename, "failed": failed})
        if progress_cb:
            progress_cb(i, total)
    if cancel_check and cancel_check():
        # Abbruch waehrend der letzten Datei: auch dann kein Ergebnis (die
        # Page, die es bekaeme, wird gerade abgebaut).
        return None
    return {"checked": total, "filenames": names, "violations": violations}


def precheck(exporter, criteria, copy_to_dump: bool,
             progress_cb=None, cancel_check=None) -> dict | None:
    """Alles, was vor dem Export geprueft wird, in EINEM Durchgang (Worker):

    1. Frischer Plan ueber exporter.scan(). Die Tabelle der Export-Page kann
       veraltet sein: ein in-place Tag-Edit (Genre im Genre-Modul korrigiert)
       loest keinen Verzeichniswaechter aus. Wuerde der alte Plan exportiert,
       landete der korrigierte Track im alten Genre-Ordner (z.B. CONFLICT).
    2. Kriterien-Check genau der Dateien, die der Export anfasst.

    Rueckgabe: das Ergebnis von check_directory plus "planned" (nur Aktionen,
    deren Datei auch geprueft wurde) und "errors" (scan-Hinweise). None bei
    Abbruch.
    """
    planned, errors = exporter.scan()
    if cancel_check and cancel_check():
        return None
    filenames = None if copy_to_dump else [a["filename"] for a in planned]
    result = check_directory(exporter._base_dir, criteria, filenames, progress_cb, cancel_check)
    if result is None:
        return None
    # Zwischen Scan und Check verschwunden (Cloud-Laufwerk): nie ungeprueft exportieren.
    checked = set(result["filenames"])
    result["planned"] = [a for a in planned if a["filename"] in checked]
    result["errors"] = errors
    return result


def describe(violation: dict) -> str:
    """Eine Logzeile pro Track: 'Datei: Genre: fehlt · MP3Gain: nicht ausgeführt'."""
    parts = [f"{t(LABELS[f['criterion']])}: {f['text']}" for f in violation["failed"]]
    return f"{violation['filename']}: " + " · ".join(parts)
