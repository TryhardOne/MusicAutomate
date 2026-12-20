"""
Genre Detector - fragt Library, Beatport, Spotify und (ohne Einigkeit) das
Klang-Modell, setzt ein Genre nur bei Einigkeit (core/genre_vote) und legt
sonst Vorschlaege in MUSICAUTOMATE_GENRE_SUGGEST ab.
Unterstuetzt MP3, FLAC, WAV und AIFF (.aiff/.aif).
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import mutagen
import mutagen.id3
import mutagen.flac
import mutagen.wave
import requests
from rapidfuzz import fuzz

from musicautomate.core.audio_formats import (
    AUDIO_EXTENSIONS, ID3_CHUNK_EXTENSIONS, open_id3_chunk_file,
)
from musicautomate.core.file_claim import exclusive
from musicautomate.core import genre_rules, genre_vote
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.core.library_index import bracket_version_tail, split_artist_names, split_artist_title
from musicautomate.shops.utils import artist_names_match, base_title_ratio, clean_base_title, normalize


# ---------------------------------------------------------------------------
# Ergebnis-Datenklasse
# ---------------------------------------------------------------------------

@dataclass
class GenreResult:
    filepath: Path
    genre: Optional[str]
    all_genres: list[str]
    # Marker-Quelle ("beatport+library", "beatport+spotify",
    # "beatport+library+spotify"; aus frueheren Laeufen "lastfm",
    # "spotify_artist", "manual"), "suggest" (Platzhalter mit Vorschlaegen),
    # "existing" oder "none".
    source: str
    # Artist-Tag der Datei — von detect_directory nachgetragen (die GUI zeigt
    # ihn in der editierbaren Artist-Spalte des Genre-Moduls).
    artist: Optional[str] = None
    # Urspruenglicher Pfad, wenn detect() die Datei umbenannt hat
    # (_normalize_filename) — die GUI findet so ihre Tabellenzeile wieder.
    original_path: Optional[str] = None
    # True, wenn das Genre durch den Marker bestaetigt ist (Early-Return) oder
    # detect() es eben als echten Einzeltreffer samt Marker geschrieben hat.
    confirmed: bool = False
    # Quellen ('Beatport', 'Spotify', 'Klang-Modell'), deren Abfrage fuer
    # DIESE Datei fehlschlug oder die nach Fehlern abgeschaltet waren, obwohl
    # sie gebraucht wurden. Leer = jede noetige Quelle hat geantwortet.
    failed_sources: tuple = ()
    # Vorschlaege, der beste zuerst (hoechstens drei). Stehen nur in
    # MUSICAUTOMATE_GENRE_SUGGEST, nie im Genre-Tag.
    suggestions: tuple = ()

    def __str__(self) -> str:
        # Steht im Log der Genre-Seite ("  {r}") — darum t() (29.11.2026).
        genre_str = self.genre or "Unknown"
        extra = ""
        if self.suggestions:
            extra = t("  (Vorschläge: {genres})").format(genres=", ".join(self.suggestions))
        elif len(self.all_genres) > 1:
            extra = t("  (weitere: {genres})").format(genres=", ".join(self.all_genres[1:]))
        if self.failed_sources:
            extra += t("  (Abfrage unvollständig: {sources})").format(sources=", ".join(self.failed_sources))
        return f"{self.filepath.name}: {genre_str} [{self.source}]{extra}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["filepath"] = str(self.filepath)
        return d


# ---------------------------------------------------------------------------
# GenreDetector
# ---------------------------------------------------------------------------

# Quelle: core/audio_formats (MP3, FLAC, WAV, AIFF) — set fuer suffix-Vergleiche.
SUPPORTED_EXTENSIONS = set(AUDIO_EXTENSIONS)


class GenreDetector:
    # Anmeldung beim Vorhoer-Player (core.file_claim), bevor der SCAN eine
    # Datei umbenennt oder ihre Tags schreibt (_sync_tags_from_filename,
    # _normalize_title_tag, _write_genre_tag — nur wenn wirklich geschrieben
    # wird; eine fertig verarbeitete Datei liest der Scan nur). Der Tag-Umbau
    # kann die Audio-Bytes der ganzen Datei verschieben (neuer Tag, v2.4->v2.3,
    # zu wenig Padding): das vertraegt keine laufende Wiedergabe. Nur der
    # GenreWorker setzt file_claim; bei bare()-Instanzen (Tag-Tasks des
    # Genre-Moduls, Export-Dialog) bleibt es None — wer von Hand ein Genre
    # bestaetigt, hoert den Track dabei weiter.
    file_claim = None

    # Regeltabellen aus core/genre_rules (eine Quelle fuer Detektor, Abstimmung
    # und Klang-Modell). Als Text-Muster, weil die Aufrufer re.IGNORECASE
    # mitgeben (das geht mit kompilierten Mustern nicht).
    _GENRE_RULES: list[tuple[str, str]] = [(p.pattern, name) for p, name in genre_rules.RULES]

    # Spezielles Genre verdraengt das allgemeine, wenn beide getroffen sind.
    _GENRE_SUBSUMES: dict[str, str] = dict(genre_rules.SUBSUMES)

    # Klang-Nutzung beim GenreSoundService an- und abmelden (setzt der
    # GenreWorker). sound_gate() laeuft vor dem Start des Klang-Prozesses im
    # Worker-Thread und liefert einen Sperrgrund ("installation", "bau") oder
    # None; sound_release() nach dem Schliessen, nur wenn das Tor offen war.
    # None = ohne Dienst (Tests, Skripte): keine Sperre.
    sound_gate = None
    sound_release = None

    # Marker fuer selbst geschriebene Genres (Vorbild: MP3Gain.MARKER_KEY).
    # MP3/WAV/AIFF: ID3-TXXX mit desc GENRE_MARKER_KEY; FLAC: Vorbis-Comment.
    # Wert '1:<quelle>:<genre>' — ein Genre gilt nur als bestaetigt, wenn
    # Version, Quelle UND Genre (exakt) zum aktuellen Genre-Tag passen.
    GENRE_MARKER_KEY = "MUSICAUTOMATE_GENRE"
    GENRE_MARKER_VERSION = "1"
    # 'lastfm' und 'spotify_artist' setzt die App nicht mehr selbst; schon
    # bestaetigte Dateien bleiben damit bestaetigt.
    CONFIRMED_SOURCES = frozenset({
        "lastfm", "spotify_artist", "manual",
        "beatport+library", "beatport+spotify", "beatport+library+spotify",
    })
    # Vorschlaege ohne Einigkeit: JSON {"v":1,"for":<Genre-Tag>,"alt":[...],
    # "asked":[...]} — gilt nur, solange "for" dem Genre-Tag entspricht. Der
    # Genre-Tag behaelt den Platzhalter, damit Export, Kriterien und aeltere
    # App-Versionen die Datei weiter als unentschieden sehen.
    SUGGEST_TAG = "MUSICAUTOMATE_GENRE_SUGGEST"
    SUGGEST_VERSION = 1
    # Platzhalter, die der Lauf selbst schreibt (nie vom User). Nur diese darf
    # ein spaeterer Lookup ersetzen — ein echtes Genre im Tag wird NIE
    # ueberschrieben (Vorfall 07.11.2026: Erstlauf nach dem Marker-Update hat
    # vorbelegte Genres mit Online-Antworten ersetzt).
    PLACEHOLDER_GENRES = frozenset({"UNUSUAL", "CONFLICT", "Unknown"})
    _PLACEHOLDERS_FOLDED = frozenset(g.casefold() for g in PLACEHOLDER_GENRES)

    @classmethod
    def is_placeholder_genre(cls, genre: str | None) -> bool:
        """Platzhalter-Erkennung case-insensitiv (wie export_criteria): ein
        kleingeschriebenes 'unknown' wuerde sonst erst kapitalisiert und im
        naechsten Lauf als Platzhalter per Lookup ersetzt (Review 08.11.2026)."""
        return bool(genre) and genre.strip().casefold() in cls._PLACEHOLDERS_FOLDED

    @classmethod
    def bare(cls, log=None) -> "GenreDetector":
        """Instanz OHNE Config/Netz — nur fuer die Tag-Helfer
        (_sync_tags_from_filename, _write_genre_tag, _write_artist_tag).
        Genutzt von den GUI-Tag-Tasks und vom Cover-Modul nach der
        WAV/FLAC->MP3-Konvertierung."""
        d = cls.__new__(cls)
        d._log = log or (lambda msg: None)
        d.spotify_client_id = None
        d.spotify_client_secret = None
        d.spotify_fallback = False
        d.beatport_login = False
        d.library_dir = None
        d.sound_enabled = False
        d.request_delay = 0
        d._spotify_client = None
        return d

    def __init__(self, log=None):
        cfg = Config()
        self.spotify_client_id = cfg["spotify_client_id"]
        self.spotify_client_secret = cfg["spotify_client_secret"]
        # Konfigurierbare Genre-Quellen (Settings-Page). Der Key heisst noch
        # 'fallback'; Spotify ist heute eine Stimme unter mehreren.
        self.spotify_fallback = bool(cfg.get("genre_spotify_fallback", True))
        # Beatport-Login wie im Finder: ohne beide Angaben ist die Quelle aus.
        self.beatport_login = bool((cfg.get("beatport_username", "") or "").strip()
                                   and (cfg.get("beatport_password", "") or ""))
        self.library_dir = cfg.get("library_dir") or None
        self.sound_enabled = bool(cfg.get("genre_sound_enabled", False))
        self.request_delay = 0.3
        self._spotify_client = None
        self._log = log or (lambda msg: None)

    @staticmethod
    def _capitalize_genre(s: str | None) -> str | None:
        """Stellt sicher, dass ein Genre-String mit Großbuchstaben beginnt.
        Marker-Strings (UNUSUAL/CONFLICT/Unknown) bleiben unveraendert.
        Mehrwortige Genres werden als Title Case zurueckgegeben
        (z.B. 'hard dance' -> 'Hard Dance')."""
        if not s:
            return s
        if s in ("UNUSUAL", "CONFLICT", "Unknown"):
            return s
        # NICHT str.title() verwenden: das wuerde alles ausser dem ersten
        # Buchstaben jedes Wortes kleinschreiben und legitim gesetzte Genres
        # zerstoeren ('EDM'->'Edm', 'DnB'->'Dnb', 'UK Hardcore'->'Uk Hardcore').
        # Stattdessen casing-erhaltend: nur den ersten Buchstaben jedes Wortes
        # gross machen, Rest unangetastet ('hard dance'->'Hard Dance', 'EDM' bleibt).
        return " ".join((w[:1].upper() + w[1:]) for w in s.split(" "))

    @staticmethod
    def collapse_spaces_before_paren(name: str) -> str:
        """Reduziert mehrfache Leerzeichen direkt vor einer '(' auf genau eines
        ('Track  (Extended Mix)' -> 'Track (Extended Mix)').

        Trennt also Titel und Mix-Klammer durch genau ein Leerzeichen. Andere
        Leerzeichen im Namen bleiben unangetastet. Zentrale Regel, damit sie
        ueber das Genre-Modul fuer ALLE Tracks gilt (Scan + manuelles Umbenennen).
        """
        return re.sub(r" {2,}\(", " (", name)

    # "(feat. X)" / "(ft X)" / "(featuring X)" — auch eckige Klammern. "featuring"
    # bewusst zuerst, damit es nicht vorzeitig an "feat" haengen bleibt.
    _FEAT_BRACKET_RE = re.compile(
        r"\s*[(\[]\s*(?:featuring|feat\.?|ft\.?)\s+[^)\]]*[)\]]",
        re.IGNORECASE,
    )

    @classmethod
    def strip_feat_brackets(cls, name: str) -> str:
        """Entfernt Feature-Klammern aus einem Titel:
        'Bring It Back (feat. Jabul) (Original Mix)' -> 'Bring It Back (Original Mix)'.

        Gedacht fuer den Titel-TAG — dort hat die Feature-Angabe nichts verloren.
        Im Dateinamen bleibt sie als Credit erhalten (daher NICHT in
        _normalize_filename). Anschliessend Doppel-Leerzeichen reduzieren + trimmen.
        """
        cleaned = cls._FEAT_BRACKET_RE.sub("", name)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        return cleaned or name

    @classmethod
    def _clean_title_tag_value(cls, s: str) -> str:
        """Bereinigt einen Titel-Tag-Wert (ID3 TIT2 / Vorbis 'title'): entfernt
        Feature-Klammern und reduziert mehrfache Leerzeichen vor '(' auf eines.
        Reine Transformation ohne I/O."""
        return cls.collapse_spaces_before_paren(cls.strip_feat_brackets(s))

    def detect(self, filepath: str | Path) -> GenreResult:
        # True, sobald diese Datei Quellen fragt (detect_directory pausiert nur dann).
        self._queried = False
        p = Path(filepath)
        if not p.exists():
            raise FileNotFoundError(t("Datei nicht gefunden: {path}").format(path=p))

        # Dateiname bereinigen (mehrfache Leerzeichen vor "(" -> eines), bevor
        # weiterverarbeitet wird. Gilt damit fuer alle gescannten Tracks.
        p = self._normalize_filename(p)
        # Artist/Titel aus dem Dateinamen 'Artists - Title (Mix)' in die Tags
        # schreiben — der Dateiname ist projektweit die Wahrheit. Frueher tat
        # das erst der Exporter beim Kopieren in die Library; bis dahin zeigte
        # die Artist-Spalte '?' und die Genre-Suche lief auf Fremd-/Leer-Tags
        # (SoundCloud-WAVs ohne Metadaten). Muss VOR dem Genre-Early-Return
        # und VOR der Suche laufen.
        self._sync_tags_from_filename(p)
        # Titel-Tag-Bereinigung fuer Dateien OHNE Schema (kein ' - '): Feature-
        # Klammer raus, Leerzeichen vor '(' reduzieren. Mit Schema hat der Sync
        # das bereits erledigt (hier dann No-op).
        self._normalize_title_tag(p)

        # Genre, Marker und Vorschlag in EINEM Parse. Bestaetigt (Marker passt
        # exakt zum Genre) -> unveraendert zurueck: keine Kapitalisierung,
        # kein Write, kein Netz.
        genre, confirmed_source, entry = self._read_genre_state(p)
        if genre and confirmed_source:
            return GenreResult(filepath=p, genre=genre, all_genres=[genre],
                               source=confirmed_source, confirmed=True)

        # Echtes Genre ohne (passenden) Marker = kam mit der Datei: bleibt
        # byteweise, wie es ist (auch keine Gross-/Kleinschreibung mehr), kein
        # Netz. Bestaetigt wird per Enter in der Tabelle. Nur ein Genre, das
        # als Export-Ordner nicht taugt ('Dance / Pop'), bekommt Vorschlaege —
        # der Tag bleibt auch dann.
        keep_tag = bool(genre) and not self.is_placeholder_genre(genre)
        if keep_tag and self._usable_export_genre(genre):
            return GenreResult(filepath=p, genre=genre, all_genres=[genre], source="existing")

        # Vorschlag aus einem frueheren Lauf: gilt er noch und hat seither
        # keine neue Quelle dazukommen koennen, kostet die Datei nichts.
        if entry is not None and entry["for"] == genre and self._available_sources() <= set(entry["asked"]):
            return self._suggestion_result(p, genre, tuple(entry["alt"]), keep_tag)

        # Ab hier wird gefragt. Welche Quelle dabei gestoert war, steht danach
        # am Ergebnis (failed_sources).
        self._queried = True
        self._begin_file_lookup()
        result = self._lookup_genre(p, genre, entry, keep_tag)
        result.failed_sources = self._failed_sources()
        return result

    def _lookup_genre(self, p: Path, genre: str | None, entry: dict | None, keep_tag: bool) -> GenreResult:
        """Library -> Beatport -> Spotify -> Einigkeit; ohne Einigkeit das
        Klang-Modell und die Rangfolge. genre = bisheriger Tag (None, ein
        Platzhalter oder bei keep_tag ein als Ordner untaugliches Genre)."""
        artist, title = self._artist_title_from_file(p)
        artist = artist or ""
        asked: set[str] = set()

        shares = self._ask_library(artist, title)
        if shares is not None:
            asked.add("library")
        answered, bp_raw = self._ask_beatport(artist, title)
        if answered:
            asked.add("beatport")
        answered, spotify = self._ask_spotify(artist, title)
        if answered:
            asked.add("spotify")
        evidence = genre_vote.Evidence(beatport=bp_raw, spotify=spotify, library=shares or {})

        vote = genre_vote.agreed(evidence)
        if vote is not None and not keep_tag:
            chosen, source = self._library_spelling(vote[0]), vote[1]
            # Derselbe save() entfernt einen alten Vorschlag.
            if not self._write_genre_tag(p, chosen, source=source):
                # In der Datei steht weiter der Platzhalter: als Vorschlag
                # zeigen, Enter bestaetigt ihn.
                return self._suggestion_result(p, genre or "CONFLICT", (chosen,), keep_tag)
            return GenreResult(filepath=p, genre=chosen, all_genres=[chosen], source=source, confirmed=True)

        probs = self._ask_sound(p)
        if probs is not None:
            asked.add("sound")
            evidence = genre_vote.Evidence(beatport=bp_raw, spotify=spotify, library=shares or {}, sound=probs)
        alt = tuple(dict.fromkeys(self._library_spelling(g) for g in genre_vote.rank(evidence)))

        if not asked:
            # Keine Quelle hat geantwortet: nichts schreiben, der naechste Lauf
            # fragt erneut.
            if genre:
                return GenreResult(filepath=p, genre=genre, all_genres=[genre], source="existing")
            return GenreResult(filepath=p, genre="Unknown", all_genres=[], source="none")

        new_genre = genre if keep_tag else ("CONFLICT" if alt else "UNUSUAL")
        if entry is not None and entry["for"] == new_genre:
            # Quellen, die es nur auf einem anderen PC gibt, bleiben gefragt;
            # sonst fragten zwei PCs die Datei im Wechsel neu ab. Eine hier
            # eingerichtete Quelle, die gerade ausfaellt, zaehlt nicht: ihre
            # Antwort fehlt in dieser Abstimmung, der naechste Lauf holt sie.
            asked |= set(entry["asked"]) - self._own_sources()
        new_entry = {"v": self.SUGGEST_VERSION, "for": new_genre, "alt": list(alt), "asked": sorted(asked)}
        # Nur bei Aenderung schreiben: music_dir liegt ggf. auf einem Cloud-Laufwerk.
        if new_genre != genre or new_entry != entry:
            if keep_tag:
                self._write_suggest_tag(p, new_entry)
            else:
                self._write_genre_tag(p, new_genre, suggest=new_entry)
        return self._suggestion_result(p, new_genre, alt, keep_tag)

    @staticmethod
    def _suggestion_result(p: Path, genre: str, alt: tuple, keep_tag: bool) -> GenreResult:
        if alt:
            source = "suggest"
        else:
            source = "existing" if keep_tag else "none"
        return GenreResult(filepath=p, genre=genre, all_genres=list(alt), source=source, suggestions=alt)

    @staticmethod
    def _usable_export_genre(genre: str) -> bool:
        """Taugt das Genre als Library-Ordner (Exporter.library_folder)? Lazy:
        exporter importiert dieses Modul."""
        from musicautomate.core.exporter import Exporter
        try:
            return Exporter.library_folder(genre)[1] is not None
        except Exception:
            return False

    def _log_unusable(self, quelle: str, tags: list[str]) -> None:
        """Rohe Tags einer Quelle loggen, auf die keine Genre-Regel passt —
        sonst sieht man dem 'UNUSUAL' nicht an, was die Quelle geliefert hat."""
        self._log(
            t("  {quelle}: nur Tags ohne passende Genre-Regel ({tags})").format(
                quelle=quelle, tags=", ".join(tags),
            )
        )

    # ------------------------------------------------------------------
    # Fehler der Quellen (etwas anderes als 'keine Daten')
    # ------------------------------------------------------------------

    # Reihenfolge = Reihenfolge in failed_sources. Anzeigenamen sind
    # Eigennamen, darum ohne t().
    _SOURCE_NAMES = {"library": "Library", "beatport": "Beatport", "spotify": "Spotify",
                     "sound": "Klang-Modell"}
    # Eine Quelle wird fuer den Rest des Laufs abgeschaltet, wenn sie
    # MAX_LOOKUP_FAILURES-mal IN FOLGE scheitert UND diese Serie schon
    # LOOKUP_FAILURE_SPAN_S Sekunden andauert.
    # - Toter Dienst: jede Anfrage laeuft in den 10-s-Timeout -> nach drei
    #   Anfragen ist Schluss (sonst wartete jede weitere Datei erneut).
    # - Kurzer Netzaussetzer: Anfragen scheitern SOFORT, schnell ein Dutzend
    #   in Folge und ueber mehrere Dateien. Der darf die Quelle nicht fuer den
    #   ganzen Lauf kosten. Betroffen (und markiert, ohne die Quelle in
    #   'asked') sind nur die Dateien waehrend des Aussetzers.
    MAX_LOOKUP_FAILURES = 3
    LOOKUP_FAILURE_SPAN_S = 20.0
    # Uhr fuer die Dauer der Fehlerserie (in Tests ersetzbar).
    _now = staticmethod(time.monotonic)

    def _lookup_state(self) -> dict:
        """Fehler-Buchhaltung dieses Laufs (= dieser Instanz). Lazy angelegt:
        bare() und per __new__ gebaute Instanzen laufen nicht durch __init__."""
        state = getattr(self, "_lookup", None)
        if state is None:
            state = self._lookup = {
                "streak": {},        # Quelle -> Fehlschlaege in Folge
                "streak_since": {},  # Quelle -> Zeitpunkt des 1. Fehlers der Serie
                "logged": set(),     # (Quelle, Grund), schon gemeldet
                "disabled": set(),   # nach Fehlern abgeschaltete Quellen
                "file": set(),       # bei der AKTUELLEN Datei gestoerte Quellen
            }
        return state

    def _begin_file_lookup(self) -> None:
        """Vor der Suche fuer eine Datei: die Markierung der vorigen Datei
        verwerfen."""
        self._lookup_state()["file"].clear()

    def _lookup_ok(self, source: str) -> None:
        """Die Quelle hat geantwortet (auch 'nichts gefunden' ist eine Antwort)."""
        state = self._lookup_state()
        state["streak"][source] = 0
        state["streak_since"].pop(source, None)

    def _lookup_failed(self, source: str, reason: str, fatal: bool = False) -> None:
        """Eine Abfrage ist FEHLGESCHLAGEN (Netz, HTTP, Rate-Limit, Key).

        Frueher verschluckt: im Log stand dann 'Unknown [none]', exakt wie
        bei einem Track, den keine Quelle kennt (19.11.2026). Jetzt: jeder
        Grund einmal pro Lauf ins Log, die Datei wird als unvollstaendig
        abgefragt markiert, und nach einem endgueltigen Fehler (fatal) oder
        einer anhaltenden Fehlerserie (MAX_LOOKUP_FAILURES in Folge ueber
        LOOKUP_FAILURE_SPAN_S Sekunden) ist die Quelle fuer den Rest des
        Laufs aus."""
        state = self._lookup_state()
        state["file"].add(source)
        streak = state["streak"][source] = state["streak"].get(source, 0) + 1
        now = self._now()
        since = state["streak_since"].setdefault(source, now)
        if source in state["disabled"]:
            return
        if fatal:
            self._disable_lookup(source, reason)
            return
        if (source, reason) not in state["logged"]:
            state["logged"].add((source, reason))
            self._log(
                t("{quelle}-Abfrage fehlgeschlagen: {msg}").format(
                    quelle=self._SOURCE_NAMES[source], msg=reason,
                )
            )
        if streak >= self.MAX_LOOKUP_FAILURES and now - since >= self.LOOKUP_FAILURE_SPAN_S:
            self._disable_lookup(
                source,
                t("{n} Fehler in Folge, zuletzt: {msg}").format(n=streak, msg=reason),
            )

    def _disable_lookup(self, source: str, reason: str) -> None:
        """Quelle fuer diesen Lauf abschalten, Grund EINMAL loggen."""
        if source == "spotify":
            self._disable_spotify(reason)
            return
        self._lookup_state()["disabled"].add(source)
        self._log(t("{quelle}-Genre-Suche deaktiviert: {msg}").format(
            quelle=self._SOURCE_NAMES[source], msg=reason))

    def _lookup_skipped(self, source: str) -> bool:
        """True, wenn die Quelle nach Fehlern abgeschaltet ist. Die aktuelle
        Datei gilt dann als unvollstaendig abgefragt — sie haette die Quelle
        gebraucht."""
        state = self._lookup_state()
        if source not in state["disabled"]:
            return False
        state["file"].add(source)
        return True

    def _failed_sources(self) -> tuple:
        """Anzeigenamen der bei der aktuellen Datei gestoerten Quellen."""
        failed = self._lookup_state()["file"]
        return tuple(name for key, name in self._SOURCE_NAMES.items() if key in failed)

    @staticmethod
    def _error_reason(exc: Exception) -> str:
        """Kurzer Grund fuers Log. BEWUSST ohne str(exc): requests-Fehler
        tragen die komplette URL samt Zugangsdaten."""
        status = getattr(exc, "http_status", None)  # spotipy.SpotifyException
        if not isinstance(status, int) or status <= 0:
            status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int) and status > 0:
            return f"HTTP {status}"
        if isinstance(exc, requests.Timeout):
            return t("Zeitüberschreitung")
        if isinstance(exc, requests.ConnectionError):
            return t("keine Verbindung")
        return type(exc).__name__

    def detect_directory(self, directory: str | Path, recursive: bool = True, progress_cb=None, cancel_check=None) -> list[GenreResult]:
        d = Path(directory)
        if recursive:
            files = sorted(f for f in d.rglob("*") if f.suffix.lower() in SUPPORTED_EXTENSIONS)
        else:
            files = sorted(f for f in d.glob("*") if f.suffix.lower() in SUPPORTED_EXTENSIONS)
        total = len(files)
        results = []
        # Urteil dieses Laufs fuer die GUI: True nur, wenn die Schleife per
        # Stop endete, bevor alle Dateien dran waren. Das Cancel-Flag allein
        # sagt das nicht (Stop waehrend der letzten Datei = kompletter Lauf).
        self.aborted = False
        # Fuer die Klang-Rechnung: Stop beendet auch einen laufenden Klang-Prozess.
        self._cancel_check = cancel_check

        for i, f in enumerate(files, 1):
            if cancel_check and cancel_check():
                self._log(t("Abgebrochen."))
                self.aborted = True
                break
            self._log(f"[{i}/{total}] {f.name}")
            try:
                r = self.detect(f)
                # Artist fuer die editierbare Spalte der GUI mitliefern — von
                # r.filepath lesen, detect() kann die Datei normalisiert/umbenannt
                # haben. Laeuft hier im Worker-Thread, nicht auf dem GUI-Thread.
                r.artist = self._read_artist_title_tags(r.filepath)[0]
                if r.filepath != f:
                    r.original_path = str(f)
            except Exception as e:
                # Eine zwischen Scan-Snapshot und detect() verschwundene/
                # gesperrte Datei (Cloud-Sync, manueller Move) darf nicht
                # den ganzen Lauf abbrechen und alle Ergebnisse verwerfen
                # (Audit 2026-08-31).
                self._log(t("  FEHLER bei {name}: {err} — übersprungen").format(
                    name=f.name, err=e,
                ))
                if progress_cb:
                    progress_cb(i, total)
                continue
            results.append(r)
            self._log(f"  {r}")
            if progress_cb:
                progress_cb(i, total)
            # Pause nur nach Netzabfragen: ein Lauf ueber schon entschiedene
            # Dateien soll nichts kosten.
            if getattr(self, "_queried", False):
                time.sleep(self.request_delay)

        return results

    # ------------------------------------------------------------------
    # Normalisierung
    # ------------------------------------------------------------------

    def _normalize_filename(self, p: Path) -> Path:
        """Bereinigt den Dateinamen und benennt die Datei bei Bedarf direkt auf
        der Platte um: mehrfache Leerzeichen vor '(' -> eines, und eine
        Fassungsangabe hinter einem zweiten ' - ' kommt in Klammern
        ('Artist - Titel - Techno Version' -> 'Artist - Titel (Techno Version)',
        library_index.bracket_version_tail — dieselbe Regel wie im Downloader,
        02.12.2026). Gibt den (ggf. neuen) Pfad zurueck; bei Kollision (geloggt)
        oder Fehler bleibt der alte."""
        name = self.collapse_spaces_before_paren(p.name)
        stem, ext = (name[: -len(p.suffix)], p.suffix) if p.suffix else (name, "")
        new_name = bracket_version_tail(stem) + ext
        if new_name == p.name:
            return p
        new_path = p.with_name(new_name)
        if new_path.exists():
            # Ziel existiert schon -> nicht anfassen
            self._log(
                t("Nicht umbenannt, Zielname existiert schon: {old} -> {new}").format(old=p.name, new=new_name)
            )
            return p
        try:
            # Eine geoeffnete Datei laesst sich unter Windows nicht
            # umbenennen. Alten UND neuen Namen anmelden: der Player soll
            # auch den neuen nicht laden, solange umbenannt wird.
            with exclusive(self.file_claim, p, new_path):
                p.rename(new_path)
            self._log(
                t("Dateiname bereinigt: {old} -> {new}").format(old=p.name, new=new_name)
            )
            return new_path
        except OSError as exc:
            self._log(
                t("Umbenennen fehlgeschlagen: {name} ({err})").format(name=p.name, err=exc)
            )
            return p

    @classmethod
    def expected_filename_tags(cls, stem: str) -> tuple[str, str] | None:
        """(Artist, Titel), wie sie laut Dateinamen-Schema in den Tags stehen
        MUESSEN: Artist-Teil wie im Namen (komma-separiert), Titel-Teil durch
        _clean_title_tag_value (Feature-Klammer raus, Leerzeichen vor '('
        reduziert). None ohne Schema (kein ' - ', leerer Artist-/Titel-Teil).

        Einzige Quelle der Wahrheit fuer den Sync hier UND das Export-Gate
        (Exporter.scan lehnt Dateien ab, deren Tags davon abweichen)."""
        artist, title = split_artist_title(stem)
        if not artist or not title:
            return None
        return artist, cls._clean_title_tag_value(title)

    def _sync_tags_from_filename(self, filepath: Path) -> bool:
        """Schreibt Artist- und Titel-Tag aus dem Dateinamen in die Datei.

          'Artist1, Artist2 - Title (feat. X) (Extended Mix).mp3'
            -> Artist-Tag = 'Artist1, Artist2'      (komma-separiert wie im Namen)
            -> Titel-Tag  = 'Title (Extended Mix)'  (Mix bleibt; Feature-Klammer
                                                     raus wie in _normalize_title_tag)

        Gesplittet wird am ERSTEN ' - ' (split_artist_title, dieselbe Konvention
        wie Library-Index und Downloader). Der Dateiname ist autoritativ:
        abweichende Tags werden ueberschrieben. Ohne Schema (kein ' - ', leerer
        Artist- oder Titel-Teil) bleiben die Tags unangetastet. Kein Write, wenn
        beide Tags schon stimmen UND die Datei schon v2.3 ist (music_dir liegt
        ggf. auf einem Cloud-Laufwerk). MP3/WAV/AIFF als ID3v2.3 (projektweites Invariant), FLAC als
        Vorbis-Comment. Der Genre-Tag wird nicht angefasst.

        Returns: True bei Erfolg oder legitimem No-op, False bei Schreibfehler.
        """
        expected = self.expected_filename_tags(filepath.stem)
        if expected is None:
            return True
        artist, title = expected
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    tags = mutagen.id3.ID3()
                if self._id3_artist_title_current(tags, artist, title):
                    return True
                if self._id3_artist_title_differ(tags, artist, title):
                    self._set_suggest(tags, None)
                tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
                tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
                tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    tags.save(str(filepath), v2_version=3)
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags is None:
                    audio.add_tags()
                if self._id3_artist_title_current(audio.tags, artist, title):
                    return True
                if self._id3_artist_title_differ(audio.tags, artist, title):
                    self._set_suggest(audio.tags, None)
                audio.tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
                audio.tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
                audio.tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    audio.save(v2_version=3)
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                if audio.get("artist") == [artist] and audio.get("title") == [title]:
                    return True
                # Gefragt wurde mit dem alten Artist/Titel: Vorschlag verwerfen.
                self._set_suggest(audio, None)
                audio["artist"] = artist
                audio["title"] = title
                with exclusive(self.file_claim, filepath):
                    audio.save()
            else:
                return True
            self._log(
                t("Tags aus Dateiname: {name} -> Artist {artist!r}, Titel {title!r}").format(
                    name=filepath.name, artist=artist, title=title,
                )
            )
            return True
        except Exception as exc:
            self._log(
                t("  Warnung: Tags aus Dateiname fehlgeschlagen ({name}): {err}").format(
                    name=filepath.name, err=exc,
                )
            )
            return False

    @staticmethod
    def _id3_artist_title_differ(tags, artist: str, title: str) -> bool:
        """True, wenn TPE1 oder TIT2 vom Ziel abweicht (nicht nur die Version):
        dann wurde mit dem alten Artist/Titel gefragt, der Vorschlag gilt nicht."""
        tpe1, tit2 = tags.get("TPE1"), tags.get("TIT2")
        return (tpe1 is None or list(tpe1.text) != [artist]
                or tit2 is None or list(tit2.text) != [title])

    @staticmethod
    def _id3_artist_title_current(tags, artist: str, title: str) -> bool:
        """True, wenn TPE1/TIT2 exakt den Zielwerten entsprechen UND der Tag
        schon ID3v2.3 ist — nur dann darf der Write entfallen."""
        tpe1, tit2 = tags.get("TPE1"), tags.get("TIT2")
        return (
            tpe1 is not None and list(tpe1.text) == [artist]
            and tit2 is not None and list(tit2.text) == [title]
            and tuple(tags.version[:2]) == (2, 3)
        )

    def _log_title_change(self, old: str, new: str) -> None:
        """Loggt eine Titel-Tag-Aenderung. Hat strip_feat_brackets etwas
        entfernt (Feature-Klammer war vorhanden), wird das explizit gemeldet —
        sonst die generische 'bereinigt'-Meldung (nur Leerzeichen-Normalisierung)."""
        if self.strip_feat_brackets(old) != old:
            self._log(t("Feature aus Titel-Tag entfernt: {old} -> {new}").format(old=old, new=new))
        else:
            self._log(t("Titel-Tag bereinigt: {old} -> {new}").format(old=old, new=new))

    def _normalize_title_tag(self, filepath: Path) -> None:
        """Bereinigt den Titel-Tag (TIT2 bzw. FLAC 'title'): entfernt Feature-
        Klammern ('(feat. X)') UND reduziert mehrfache Leerzeichen vor '(' auf
        eines (_clean_title_tag_value). Anders als der Dateiname behaelt der
        Titel-Tag KEINE Feature-Angabe. Schreibt nur bei tatsaechlicher
        Aenderung zurueck; Fehler werden still ignoriert (wie beim Tag-Lesen)."""
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    return
                tit2 = tags.get("TIT2")
                if not tit2 or not tit2.text:
                    return
                old = str(tit2.text[0])
                new = self._clean_title_tag_value(old)
                if new != old:
                    tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[new])
                    # ID3v2.3 erzwingen (projektweites Invariant; mutagen schreibt
                    # sonst v2.4, was cover_fetcher danach wieder zurueckbauen muss).
                    tags.update_to_v23()
                    with exclusive(self.file_claim, filepath):
                        tags.save(str(filepath), v2_version=3)
                    self._log_title_change(old, new)
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                titles = audio.get("title")
                if not titles:
                    return
                old = titles[0]
                new = self._clean_title_tag_value(old)
                if new != old:
                    audio["title"] = new
                    with exclusive(self.file_claim, filepath):
                        audio.save()
                    self._log_title_change(old, new)
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if not audio.tags:
                    return
                tit2 = audio.tags.get("TIT2")
                if not tit2 or not tit2.text:
                    return
                old = str(tit2.text[0])
                new = self._clean_title_tag_value(old)
                if new != old:
                    audio.tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[new])
                    # Auch im WAV-/AIFF-Container v2.3 erzwingen — mutagens
                    # save-Default ist v2.4 (wie in _write_artist_tag).
                    audio.tags.update_to_v23()
                    with exclusive(self.file_claim, filepath):
                        audio.save(v2_version=3)
                    self._log_title_change(old, new)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Tag-Lesen (format-agnostisch)
    # ------------------------------------------------------------------

    @staticmethod
    def _read_genre_and_marker(filepath: Path) -> tuple[str | None, str | None]:
        """(Genre, bestaetigte Quelle) aus MP3, FLAC, WAV oder AIFF in EINEM Parse —
        der Marker wird aus demselben Tag-Objekt gelesen. Genre = gestrippter
        ERSTER Wert (ID3 TCON bzw. Vorbis 'genre'), leer -> None. Quelle nur,
        wenn der Marker genau dieses Genre bestaetigt (_confirmed_source).
        Lesefehler -> (None, None)."""
        return GenreDetector._read_genre_state(filepath)[:2]

    @staticmethod
    def _read_genre_state(filepath: Path) -> tuple[str | None, str | None, dict | None]:
        """(Genre, bestaetigte Quelle, gueltiger Vorschlags-Eintrag) in EINEM
        Parse. Der Eintrag ist None, wenn er fehlt, kaputt ist oder sein 'for'
        nicht zum Genre-Tag passt."""
        genre: str | None = None
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                tags = mutagen.id3.ID3(str(filepath))
            elif ext == ".flac":
                tags = mutagen.flac.FLAC(str(filepath))
            elif ext in ID3_CHUNK_EXTENSIONS:
                tags = open_id3_chunk_file(filepath).tags
            else:
                return None, None, None
            if tags is None:
                return None, None, None
            if ext == ".flac":
                genres = tags.get("genre")
                genre = (genres[0].strip() or None) if genres else None
            else:
                tcon = tags.get("TCON")
                genre = (tcon.text[0].strip() or None) if tcon and tcon.text else None
            entry = GenreDetector._parse_suggest(GenreDetector._tag_text(tags, GenreDetector.SUGGEST_TAG))
            if entry is not None and entry["for"] != genre:
                entry = None
            return genre, GenreDetector._confirmed_source(tags, genre), entry
        except Exception:
            pass
        return genre, None, None

    @classmethod
    def read_suggestions(cls, filepath: str | Path) -> tuple[str, ...]:
        """Vorschlaege der Datei, der beste zuerst; () ohne gueltigen Eintrag
        (fehlt, kaputt, 'for' passt nicht zum Genre-Tag) und bei bestaetigtem
        Genre. Liest die Datei: nicht auf dem GUI-Thread fuer music_dir."""
        genre, confirmed, entry = cls._read_genre_state(Path(filepath))
        if entry is None or confirmed:
            return ()
        return tuple(entry["alt"])

    @classmethod
    def _parse_suggest(cls, raw: str | None) -> dict | None:
        """Vorschlags-Eintrag pruefen; Unlesbares gilt als nicht vorhanden."""
        if not raw:
            return None
        try:
            doc = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(doc, dict) or doc.get("v") != cls.SUGGEST_VERSION:
            return None
        target, alt, asked = doc.get("for"), doc.get("alt"), doc.get("asked")
        if not isinstance(target, str) or not isinstance(alt, list) or not isinstance(asked, list):
            return None
        if not all(isinstance(x, str) and x for x in alt) or not all(isinstance(x, str) for x in asked):
            return None
        return {"v": cls.SUGGEST_VERSION, "for": target, "alt": list(alt), "asked": list(asked)}

    @staticmethod
    def _read_genre_tag(filepath: Path) -> str | None:
        """Liest den Genre-Tag aus MP3, FLAC, WAV oder AIFF (duenner Wrapper um
        _read_genre_and_marker)."""
        return GenreDetector._read_genre_and_marker(filepath)[0]

    @staticmethod
    def _read_genre_artist_tags(
        filepath: Path,
    ) -> tuple[str | None, str | None, str | None]:
        """Liest Genre, Artist UND bestaetigte Genre-Quelle in EINEM Parse —
        der Discovery-Scan laeuft ggf. ueber ein Cloud-Laufwerk, ein Datei-Read pro Track.
        Genre = gestrippter erster Wert, leer -> None; Quelle per
        _confirmed_source (None ohne passenden Marker)."""
        genre: str | None = None
        artist: str | None = None
        confirmed: str | None = None
        ext = filepath.suffix.lower()
        try:
            tags = None
            if ext == ".mp3":
                tags = mutagen.id3.ID3(str(filepath))
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                genres = audio.get("genre")
                artists = audio.get("artist")
                genre = (genres[0].strip() or None) if genres else None
                artist = artists[0].strip() if artists and artists[0].strip() else None
                confirmed = GenreDetector._confirmed_source(audio, genre)
                return genre, artist, confirmed
            elif ext in ID3_CHUNK_EXTENSIONS:
                tags = open_id3_chunk_file(filepath).tags
            if tags is not None:
                tcon = tags.get("TCON")
                genre = (tcon.text[0].strip() or None) if tcon and tcon.text else None
                tpe1 = tags.get("TPE1")
                if tpe1 and tpe1.text and tpe1.text[0].strip():
                    artist = tpe1.text[0].strip()
                confirmed = GenreDetector._confirmed_source(tags, genre)
        except Exception:
            pass
        return genre, artist, confirmed

    def _read_artist_title_tags(self, filepath: Path) -> tuple[str | None, str | None]:
        """Liest Artist und Title aus MP3, FLAC, WAV oder AIFF."""
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                tags = mutagen.id3.ID3(str(filepath))
                artist_tag = tags.get("TPE1")
                title_tag = tags.get("TIT2")
                artist = artist_tag.text[0].strip() if artist_tag and artist_tag.text else None
                title = title_tag.text[0].strip() if title_tag and title_tag.text else None
                return artist, title
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                artists = audio.get("artist")
                titles = audio.get("title")
                artist = artists[0].strip() if artists else None
                title = titles[0].strip() if titles else None
                return artist, title
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags:
                    artist_tag = audio.tags.get("TPE1")
                    title_tag = audio.tags.get("TIT2")
                    artist = artist_tag.text[0].strip() if artist_tag and artist_tag.text else None
                    title = title_tag.text[0].strip() if title_tag and title_tag.text else None
                    return artist, title
        except Exception:
            pass
        return None, None

    def _artist_title_from_file(self, filepath: Path) -> tuple[str | None, str]:
        artist, title = self._read_artist_title_tags(filepath)
        if not title:
            stem = filepath.stem
            if " - " in stem:
                parts = stem.split(" - ", 1)
                artist, title = parts[0].strip(), parts[1].strip()
            else:
                title = stem
        return artist, title

    # ------------------------------------------------------------------
    # Genre-Marker (MUSICAUTOMATE_GENRE)
    # ------------------------------------------------------------------

    @staticmethod
    def _marker_value(source: str, genre: str) -> str:
        """Marker-Wert '1:<quelle>:<genre>' (Genre gestrippt)."""
        return f"{GenreDetector.GENRE_MARKER_VERSION}:{source}:{genre.strip()}"

    @staticmethod
    def _marker_text(tags) -> str | None:
        """Rohes Marker-Feld oder None. tags ist ein ID3-Tag-Objekt
        (mutagen.id3.ID3 bzw. WAVE/AIFF(...).tags) oder ein mutagen.flac.FLAC;
        tags None (WAV/AIFF ohne ID3) -> None."""
        return GenreDetector._tag_text(tags, GenreDetector.GENRE_MARKER_KEY)

    @staticmethod
    def _tag_text(tags, key: str) -> str | None:
        """Erster Wert des Feldes key: ID3-TXXX mit dieser desc bzw. der
        gleichnamige Vorbis-Comment. None, wenn es fehlt."""
        if tags is None:
            return None
        if isinstance(tags, mutagen.flac.FLAC):
            # Vorbis-Keys sind case-insensitiv (mutagen speichert lowercase).
            values = tags.get(key)
            return values[0] if values else None
        frame = tags.get("TXXX:" + key)
        if frame is None or not frame.text:
            return None
        return str(frame.text[0])

    @classmethod
    def _confirmed_source(cls, tags, genre: str | None) -> str | None:
        """Quelle des Markers, wenn er das aktuelle Genre bestaetigt: Version
        '1', bekannte Quelle und Marker-Genre EXAKT == genre (genre ist der
        gestrippte erste Wert des Genre-Tags; kein casefold). Sonst None —
        auch ohne/leeres Genre. Wirft nie."""
        try:
            if not genre or not genre.strip():
                return None
            raw = cls._marker_text(tags)
            if not raw:
                return None
            parts = raw.split(":", 2)
            if len(parts) != 3:
                return None
            version, source, marker_genre = parts
            if version != cls.GENRE_MARKER_VERSION or source not in cls.CONFIRMED_SOURCES:
                return None
            return source if marker_genre == genre else None
        except Exception:
            return None

    @staticmethod
    def _set_marker(tags, source: str, genre: str) -> None:
        """Marker setzen (ersetzt einen vorhandenen). Speichert NICHT — der
        Aufrufer schreibt Genre und Marker in einem save()."""
        key = GenreDetector.GENRE_MARKER_KEY
        value = GenreDetector._marker_value(source, genre)
        if isinstance(tags, mutagen.flac.FLAC):
            tags[key] = value
            return
        tags.delall("TXXX:" + key)
        tags.add(mutagen.id3.TXXX(encoding=3, desc=key, text=[value]))

    @staticmethod
    def _delete_marker(tags) -> None:
        """Marker entfernen, falls vorhanden. Speichert NICHT."""
        if tags is None:
            return
        key = GenreDetector.GENRE_MARKER_KEY
        if isinstance(tags, mutagen.flac.FLAC):
            if key in tags:
                del tags[key]
            return
        tags.delall("TXXX:" + key)

    @classmethod
    def _set_suggest(cls, tags, entry: dict | None) -> None:
        """Vorschlags-Eintrag setzen (entry) oder entfernen (None). Speichert NICHT."""
        key = cls.SUGGEST_TAG
        if isinstance(tags, mutagen.flac.FLAC):
            if entry is not None:
                tags[key] = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            elif key in tags:
                del tags[key]
            return
        tags.delall("TXXX:" + key)
        if entry is not None:
            tags.add(mutagen.id3.TXXX(encoding=3, desc=key,
                                      text=[json.dumps(entry, ensure_ascii=False, separators=(",", ":"))]))

    @staticmethod
    def _suggest_id3_version(tags) -> int:
        """ID3-Version fuer den Vorschlag: 4 nur fuer eine vorhandene v2.4-Datei,
        sonst v2.3 wie ueberall."""
        return 4 if tags is not None and tuple(tags.version[:2]) >= (2, 4) else 3

    def _write_suggest_tag(self, filepath: Path, entry: dict) -> bool:
        """Nur den Vorschlags-Eintrag schreiben; Genre-Tag und Marker bleiben
        (Genre kam mit der Datei, taugt aber nicht als Export-Ordner).
        Eine v2.4-Datei bleibt v2.4: v2.3 zoege ein mehrwertiges Genre zu
        einem Wert zusammen ('Dance / Pop/House'), der Tag bliebe nicht."""
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    tags = None
                version = self._suggest_id3_version(tags)
                if tags is None:
                    tags = mutagen.id3.ID3()
                self._set_suggest(tags, entry)
                if version == 3:
                    tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    tags.save(str(filepath), v2_version=version)
                return True
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                self._set_suggest(audio, entry)
                with exclusive(self.file_claim, filepath):
                    audio.save()
                return True
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                version = self._suggest_id3_version(audio.tags)
                if audio.tags is None:
                    audio.add_tags()
                self._set_suggest(audio.tags, entry)
                if version == 3:
                    audio.tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    audio.save(v2_version=version)
                return True
            self._log(t("  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben").format(ext=ext))
            return False
        except Exception as exc:
            self._log(t("  Warnung: Genre-Tag konnte nicht geschrieben werden: {err}").format(err=exc))
            return False

    # ------------------------------------------------------------------
    # Tag-Schreiben (format-agnostisch)
    # ------------------------------------------------------------------

    def _write_genre_tag(self, filepath: Path, genre: str, source: str | None = None,
                         suggest: dict | None = None) -> bool:
        """Genre-Tag schreiben. genre == "" ENTFERNT den Tag (Genre-Modul:
        leer bestaetigt = loeschen). Mit source (CONFIRMED_SOURCES) wird
        zusaetzlich der Marker gesetzt, ohne source ein alter Marker entfernt;
        suggest setzt den Vorschlags-Eintrag, ohne suggest faellt ein alter weg
        (jedes Bestaetigen und Leeren entfernt ihn) — alles im selben save().
        Genre wird vorher gestrippt."""
        genre = genre.strip() if genre else ""
        if not genre:
            return self._clear_genre_tag(filepath)
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    tags = mutagen.id3.ID3()
                tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
                if source is not None:
                    self._set_marker(tags, source, genre)
                else:
                    self._delete_marker(tags)
                self._set_suggest(tags, suggest)
                # ID3v2.3 erzwingen (projektweites Invariant — siehe cover_fetcher).
                tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    tags.save(str(filepath), v2_version=3)
                return True
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                audio["genre"] = genre
                if source is not None:
                    self._set_marker(audio, source, genre)
                else:
                    self._delete_marker(audio)
                self._set_suggest(audio, suggest)
                with exclusive(self.file_claim, filepath):
                    audio.save()
                return True
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags is None:
                    audio.add_tags()
                audio.tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
                if source is not None:
                    self._set_marker(audio.tags, source, genre)
                else:
                    self._delete_marker(audio.tags)
                self._set_suggest(audio.tags, suggest)
                # Auch im WAV-/AIFF-Container v2.3 erzwingen — mutagens
                # save-Default ist v2.4.
                audio.tags.update_to_v23()
                with exclusive(self.file_claim, filepath):
                    audio.save(v2_version=3)
                return True
            else:
                self._log(t("  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben").format(ext=ext))
                return False
        except Exception as exc:
            self._log(t("  Warnung: Genre-Tag konnte nicht geschrieben werden: {err}").format(err=exc))
            return False

    def _clear_genre_tag(self, filepath: Path) -> bool:
        """Genre-Tag, Marker und Vorschlag ENTFERNEN (Genre-Modul: leere
        Zelle bestaetigt). Gespeichert wird nur, wenn etwas davon da war;
        nichts vorhanden = schon erledigt (True). Format-Zweige wie
        _write_genre_tag."""
        marker_id3 = "TXXX:" + self.GENRE_MARKER_KEY
        suggest_id3 = "TXXX:" + self.SUGGEST_TAG
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    return True
                if "TCON" not in tags and marker_id3 not in tags and suggest_id3 not in tags:
                    return True
                tags.delall("TCON")
                self._delete_marker(tags)
                self._set_suggest(tags, None)
                tags.update_to_v23()
                tags.save(str(filepath), v2_version=3)
                return True
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                if "genre" not in audio and self.GENRE_MARKER_KEY not in audio and self.SUGGEST_TAG not in audio:
                    return True
                if "genre" in audio:
                    del audio["genre"]
                self._delete_marker(audio)
                self._set_suggest(audio, None)
                audio.save()
                return True
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags is None or (
                    "TCON" not in audio.tags and marker_id3 not in audio.tags
                    and suggest_id3 not in audio.tags
                ):
                    return True
                audio.tags.delall("TCON")
                self._delete_marker(audio.tags)
                self._set_suggest(audio.tags, None)
                audio.tags.update_to_v23()
                audio.save(v2_version=3)
                return True
            else:
                self._log(t("  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben").format(ext=ext))
                return False
        except Exception as exc:
            self._log(t("  Warnung: Genre-Tag konnte nicht geschrieben werden: {err}").format(err=exc))
            return False

    def _remove_genre_marker(self, filepath: Path) -> bool:
        """Nur den Marker entfernen, Genre-Tag bleibt. Kein Marker = schon
        erledigt (True, kein save — music_dir liegt ggf. auf einem Cloud-Laufwerk)."""
        marker_id3 = "TXXX:" + self.GENRE_MARKER_KEY
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    return True
                if marker_id3 not in tags:
                    return True
                self._delete_marker(tags)
                tags.update_to_v23()
                tags.save(str(filepath), v2_version=3)
                return True
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                if self.GENRE_MARKER_KEY not in audio:
                    return True
                self._delete_marker(audio)
                audio.save()
                return True
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags is None or marker_id3 not in audio.tags:
                    return True
                self._delete_marker(audio.tags)
                audio.tags.update_to_v23()
                audio.save(v2_version=3)
                return True
            else:
                self._log(t("  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben").format(ext=ext))
                return False
        except Exception as exc:
            self._log(t("  Warnung: Genre-Tag konnte nicht geschrieben werden: {err}").format(err=exc))
            return False

    @classmethod
    def _drop_suggest_if_artist_changes(cls, tags, filepath: Path, artist: str) -> None:
        """Gefragt wurde mit einem anderen Artist: Vorschlag im selben save()
        weg. Der alte Artist wie in _artist_title_from_file (ohne Titel-Tag
        aus dem Dateinamen)."""
        if isinstance(tags, mutagen.flac.FLAC):
            old_artist, old_title = (tags.get("artist") or [""])[0], (tags.get("title") or [""])[0]
        else:
            tpe1, tit2 = tags.get("TPE1"), tags.get("TIT2")
            old_artist = tpe1.text[0] if tpe1 is not None and tpe1.text else ""
            old_title = tit2.text[0] if tit2 is not None and tit2.text else ""
        if not str(old_title).strip():
            stem = filepath.stem
            old_artist = stem.split(" - ", 1)[0] if " - " in stem else ""
        if str(old_artist).strip() != artist.strip():
            cls._set_suggest(tags, None)

    def _write_artist_tag(self, filepath: Path, artist: str) -> bool:
        """Spiegel von _write_genre_tag fuer den Artist (MP3/WAV/AIFF TPE1, FLAC
        artist) — inkl. ID3v2.3-Invariant."""
        ext = filepath.suffix.lower()
        try:
            if ext == ".mp3":
                try:
                    tags = mutagen.id3.ID3(str(filepath))
                except mutagen.id3.ID3NoHeaderError:
                    tags = mutagen.id3.ID3()
                self._drop_suggest_if_artist_changes(tags, filepath, artist)
                tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
                # ID3v2.3 erzwingen (projektweites Invariant — siehe cover_fetcher).
                tags.update_to_v23()
                tags.save(str(filepath), v2_version=3)
                return True
            elif ext == ".flac":
                audio = mutagen.flac.FLAC(str(filepath))
                self._drop_suggest_if_artist_changes(audio, filepath, artist)
                audio["artist"] = artist
                audio.save()
                return True
            elif ext in ID3_CHUNK_EXTENSIONS:
                audio = open_id3_chunk_file(filepath)
                if audio.tags is None:
                    audio.add_tags()
                self._drop_suggest_if_artist_changes(audio.tags, filepath, artist)
                audio.tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
                # Auch im WAV-/AIFF-Container v2.3 erzwingen — mutagens
                # save-Default ist v2.4.
                audio.tags.update_to_v23()
                audio.save(v2_version=3)
                return True
            else:
                self._log(t("  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben").format(ext=ext))
                return False
        except Exception as exc:
            self._log(t("  Warnung: Artist-Tag konnte nicht geschrieben werden: {err}").format(err=exc))
            return False

    # ------------------------------------------------------------------
    # Quellen der Abstimmung
    # ------------------------------------------------------------------

    @staticmethod
    def _clean_title(title: str) -> str:
        cleaned = re.sub(
            r"\s*\((?:original|extended|club|radio|instrumental|vocal|dub|mix|edit|version|vip|remix)[\w\s]*\)\s*$",
            "", title, flags=re.IGNORECASE
        ).strip()
        return cleaned or title

    @staticmethod
    def _all_artists(artist: str) -> list[str]:
        """Einzel-Artists eines Credits. Derselbe Splitter wie im Library-
        Abgleich (split_artist_names: ',', ';', '&', feat/ft/featuring, x, vs —
        case-insensitiv). Die eigene Regex hier kannte nur ',', '&' und
        kleingeschriebenes feat/ft: 'A x B' oder 'A Feat. B' blieb EIN Name,
        Spotify fand dann nichts (Review 19.11.2026)."""
        return list(split_artist_names(artist))

    def _matches_any_rule(self, genres: list[str]) -> bool:
        for g in genres:
            for pattern, _ in self._GENRE_RULES:
                if re.search(pattern, g, re.IGNORECASE):
                    return True
        return False

    def _available_sources(self) -> set[str]:
        """Quellen, die in diesem Lauf antworten koennten. Fehlt eine davon im
        'asked' eines Vorschlags, fragt der Lauf die Datei erneut."""
        state = self._lookup_state()
        out: set[str] = set()
        if self._library() is not None:
            out.add("library")
        if getattr(self, "beatport_login", False) and "beatport" not in state["disabled"]:
            out.add("beatport")
        if self._spotify_configured() and "spotify" not in state["disabled"]:
            out.add("spotify")
        if self._sound_usable():
            out.add("sound")
        return out

    def _own_sources(self) -> set[str]:
        """Auf diesem PC eingerichtete Quellen, auch wenn sie gerade ausfallen."""
        out: set[str] = set()
        if getattr(self, "library_dir", None) or self._library() is not None:
            out.add("library")
        if getattr(self, "beatport_login", False):
            out.add("beatport")
        if self._spotify_credentials_set():
            out.add("spotify")
        if getattr(self, "sound_enabled", False):
            out.add("sound")
        return out

    # --- Library -------------------------------------------------------

    def _library(self):
        """Genre-Zaehlung der eigenen Library (library_genres.load), einmal je
        Lauf und erst bei Bedarf: liest die Serato-Datenbank, darum nur hier
        im Worker. None = Quelle nicht verfuegbar (eine Logzeile)."""
        if getattr(self, "_lib_ready", False):
            return self._lib
        self._lib, self._lib_ready = None, True
        library_dir = getattr(self, "library_dir", None)
        if not library_dir:
            return None
        from musicautomate.core import library_genres
        try:
            counts, kind = library_genres.load(library_dir, saved_counts=self._saved_library_counts())
        except Exception as exc:
            self._log(t("Library-Genres nicht lesbar ({err}) – Library zählt in diesem Lauf nicht mit").format(
                err=type(exc).__name__))
            return None
        if counts is None:
            self._log(t("Library: keine Serato-Datenbank zum Library-Ordner und kein Klang-Modell mit "
                        "Zählung – Library zählt in diesem Lauf nicht mit"))
            return None
        self._log(t("Library-Genres aus der Serato-Datenbank") if kind == "serato"
                  else t("Library-Genres aus dem letzten Bau des Klang-Modells"))
        self._lib = counts
        return counts

    @staticmethod
    def _saved_library_counts():
        """Zaehlung des letzten Klang-Modell-Baus (fuer Nutzer ohne Serato)."""
        try:
            from musicautomate.genre_sound.store import default_store
            return default_store().library_counts()
        except Exception:
            return None

    def _ask_library(self, artist: str, title: str) -> dict[str, float] | None:
        """Genre -> Anteil der Stimmen; {} = keine Stimmen, None = Quelle aus."""
        counts = self._library()
        if counts is None:
            return None
        return counts.shares(artist, title)

    def _library_spelling(self, genre: str) -> str:
        """Schreibweise der eigenen Library ('Techno Raw' statt 'Techno RAW')."""
        counts = self._lib if getattr(self, "_lib_ready", False) else None
        return counts.spell(genre) if counts is not None else genre

    # --- Beatport ------------------------------------------------------

    def _beatport(self):
        bp = getattr(self, "_bp", None)
        if bp is None:
            from musicautomate.shops.beatport import BeatportSearch
            bp = self._bp = BeatportSearch(log=self._log)
        return bp

    def _ask_beatport(self, artist: str, title: str) -> tuple[bool, str | None]:
        """(beantwortet, Beatport-Rohwert). Ohne Login eine Logzeile je Lauf;
        Auth- und Netzfehler gelten als nicht beantwortet."""
        if not getattr(self, "beatport_login", False):
            state = self._lookup_state()
            if "beatport-login" not in state["logged"]:
                state["logged"].add("beatport-login")
                self._log(t("Beatport: kein Login in den Einstellungen – die App setzt kein Genre selbst, "
                            "es gibt nur Vorschläge"))
            return False, None
        if self._lookup_skipped("beatport"):
            return False, None
        if not artist.strip():
            # Ohne Artist sucht find_genre nicht; daran aendert kein spaeterer
            # Lauf etwas, darum gilt das als Antwort (sonst fragte jeder Lauf neu).
            self._lookup_ok("beatport")
            return True, None
        try:
            bp = self._beatport()
            raw = bp.find_genre(artist, title)
        except Exception as exc:
            self._lookup_failed("beatport", self._error_reason(exc))
            return False, None
        if getattr(bp, "errored", False):
            # Gescheiterter Login aendert sich in diesem Lauf nicht mehr.
            fatal = bool(getattr(getattr(bp, "_auth", None), "_login_failed", False))
            self._lookup_failed("beatport", t("Anmeldung oder Verbindung gestört"), fatal=fatal)
            return False, None
        self._lookup_ok("beatport")
        return True, raw

    # --- Spotify -------------------------------------------------------

    def _spotify_configured(self) -> bool:
        if getattr(self, "_spotify_disabled", False):
            return False
        return self._spotify_credentials_set()

    def _spotify_credentials_set(self) -> bool:
        """Spotify an und echte Zugangsdaten eingetragen (keine Platzhalter)."""
        if not getattr(self, "spotify_fallback", False):
            return False
        from musicautomate.core.config import DEFAULTS
        cid = getattr(self, "spotify_client_id", None)
        secret = getattr(self, "spotify_client_secret", None)
        return bool(cid and secret and cid != DEFAULTS.get("spotify_client_id")
                    and secret != DEFAULTS.get("spotify_client_secret"))

    def _ask_spotify(self, artist: str, title: str) -> tuple[bool, tuple[str, ...]]:
        """(beantwortet, Genres der App in Spotifys Reihenfolge)."""
        # Nicht eingerichtet ist kein Ausfall: die Datei gilt nicht als
        # unvollstaendig abgefragt.
        if not self._spotify_credentials_set():
            return False, ()
        raw = self._search_spotify_genres(artist or None, title)
        if "spotify" in self._lookup_state()["file"]:
            return False, ()
        genres = genre_rules.ordered_genres(raw)
        if raw and not genres:
            self._log_unusable("Spotify", raw)
        return True, genres

    # --- Klang-Modell --------------------------------------------------

    def _sound_usable(self) -> bool:
        """Klang-Modell in diesem Lauf nutzbar? Einmal je Lauf geprueft
        (genre_sound_client.unavailable_reason, kurze Dateizugriffe)."""
        if not getattr(self, "sound_enabled", False):
            return False
        if not getattr(self, "_sound_reason_ready", False):
            self._sound_reason, self._sound_reason_ready = "aus", True
            try:
                from musicautomate.core import genre_sound_client
                reason = genre_sound_client.unavailable_reason(
                    {"genre_sound_enabled": True}, getattr(self, "_sound_store", None))
            except Exception as exc:
                reason = type(exc).__name__
            self._sound_reason = reason
            if reason == "kein_modell":
                self._log(t("Klang-Modell: noch kein Modell verwendet – Vorschläge ohne Klang"))
            elif reason == "pakete":
                self._log(t("Klang-Modell: Pakete fehlen (Klang-Modell einrichten …) – Vorschläge ohne Klang"))
            elif reason == "bau":
                self._log(t("Klang-Modell: ein Bau läuft gerade – Vorschläge ohne Klang"))
            elif reason not in (None, "aus"):
                self._log(t("Klang-Modell nicht nutzbar ({reason}) – Vorschläge ohne Klang").format(reason=reason))
        return self._sound_reason is None and "sound" not in self._lookup_state()["disabled"]

    def _sound_client(self):
        """Klang-Client, erst gestartet, wenn ein Track ihn braucht. Vorher
        fragt sound_gate den Dienst, ob gerade installiert oder gebaut wird."""
        client = getattr(self, "_sound", None)
        if client is not None:
            return client
        gate = getattr(self, "sound_gate", None)
        if gate is not None:
            try:
                blocker = gate()
            except Exception as exc:
                blocker = type(exc).__name__
            if blocker:
                self._lookup_state()["disabled"].add("sound")
                self._lookup_state()["file"].add("sound")
                self._log(t("Klang-Modell wird gerade installiert oder gebaut – Rest des Laufs ohne Klang"))
                return None
            self._sound_granted = True
        factory = getattr(self, "_sound_client_factory", None)
        try:
            if factory is not None:
                client = factory()
            else:
                from musicautomate.core.genre_sound_client import GenreSoundClient
                client = GenreSoundClient(store=getattr(self, "_sound_store", None), log=self._log)
        except Exception as exc:
            self._lookup_state()["disabled"].add("sound")
            self._log(t("Klang-Modell startet nicht ({reason}) – Lauf geht ohne Klang weiter").format(
                reason=type(exc).__name__))
            client = None
        self._sound = client
        return client

    def _ask_sound(self, p: Path) -> dict[str, float] | None:
        """Genre -> Wahrscheinlichkeit; None = nicht verfuegbar oder gescheitert."""
        if not self._sound_usable():
            if getattr(self, "sound_enabled", False) and self._sound_reason is None:
                self._lookup_skipped("sound")   # nach Absturz abgeschaltet: Datei unvollstaendig
            return None
        client = self._sound_client()
        if client is None:
            return None
        probs = client.predict(str(p), getattr(self, "_cancel_check", None))
        if probs is None:
            # Der Client loggt Absturz und Zeitlimit selbst (eine Zeile); tot
            # heisst: Rest des Laufs ohne Klang.
            self._lookup_state()["file"].add("sound")
            if client.dead:
                self._lookup_state()["disabled"].add("sound")
            return None
        return probs

    def close(self) -> None:
        """Klang-Client samt Prozessbaum beenden und die Nutzung beim Dienst
        abmelden. Mehrfach aufrufbar; gehoert in jedes Ende des Laufs."""
        client, self._sound = getattr(self, "_sound", None), None
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                self._log(t("Klang-Modell ließ sich nicht sauber beenden ({reason})").format(
                    reason=type(exc).__name__))
        if getattr(self, "_sound_granted", False):
            self._sound_granted = False
            release = getattr(self, "sound_release", None)
            if release is not None:
                release()

    # ------------------------------------------------------------------
    # Spotify
    # ------------------------------------------------------------------

    def _disable_spotify(self, reason: str) -> None:
        """Spotify-Genre-Fallback fuer diesen Lauf abschalten und den Grund
        EINMAL loggen (statt pro Datei still 'nichts gefunden')."""
        self._spotify_disabled = True
        self._spotify_client = None
        # Dateien, die Spotify ab jetzt gebraucht haetten, gelten als
        # unvollstaendig abgefragt (_lookup_skipped).
        self._lookup_state()["disabled"].add("spotify")
        self._log(t("Spotify-Genre-Suche deaktiviert: {msg}").format(msg=reason))

    def _get_spotify_client(self):
        if self._spotify_client is not None or getattr(self, "_spotify_disabled", False):
            return self._spotify_client
        try:
            from musicautomate.core.spotify_session import SpotifyCredentialsError, check_spotify_credentials
            try:
                check_spotify_credentials(self.spotify_client_id, self.spotify_client_secret)
            except SpotifyCredentialsError as exc:
                self._disable_spotify(str(exc))
                return None
            import spotipy
            from spotipy.cache_handler import MemoryCacheHandler
            from spotipy.oauth2 import SpotifyClientCredentials
            from musicautomate.core.spotify_session import SPOTIFY_REQUEST_TIMEOUT_S
            self._spotify_client = spotipy.Spotify(
                auth_manager=SpotifyClientCredentials(
                    client_id=self.spotify_client_id,
                    client_secret=self.spotify_client_secret,
                    # In-Memory statt spotipys cwd-relativer .cache-Datei.
                    cache_handler=MemoryCacheHandler(),
                    requests_timeout=15,  # Token-POST darf den Lauf nicht ewig blockieren
                ),
                requests_timeout=SPOTIFY_REQUEST_TIMEOUT_S,
            )
        except Exception as exc:
            # Client laesst sich nicht bauen (spotipy fehlt/kaputt): das
            # aendert sich im Lauf nicht mehr — einmal melden, dann aus.
            self._spotify_client = None
            self._lookup_failed("spotify", self._error_reason(exc), fatal=True)
        return self._spotify_client

    def _search_spotify_genres(self, artist: str | None, title: str) -> list[str]:
        """Spotify-Genres zum Track. [] heisst 'kein (verifizierter) Treffer
        oder keine Genres' — ein FEHLER wird zusaetzlich ueber _lookup_failed
        gemeldet statt verschluckt."""
        sp = self._get_spotify_client()
        if sp is None:
            self._lookup_skipped("spotify")
            return []
        try:
            genres = self._spotify_lookup(sp, artist, title)
        except Exception as exc:
            from musicautomate.core.reauth_logic import is_invalid_client
            if is_invalid_client(exc):
                from musicautomate.core.spotify_session import credentials_error
                self._lookup_state()["file"].add("spotify")
                self._disable_spotify(str(credentials_error(exc)))
            else:
                self._lookup_failed("spotify", self._error_reason(exc))
            return []
        self._lookup_ok("spotify")
        return genres

    def _spotify_lookup(self, sp, artist: str | None, title: str) -> list[str]:
        """Die eigentliche Suche; Fehler des Clients steigen zum Aufrufer.

        Spotifys Feldsuche findet nur, was woertlich im Katalog steht:
        'track:Wangan Spec (Extended Mix)' oder 'artist:Benefice x Enfor'
        liefern 0 Treffer, obwohl der Track da ist (live geprueft 19.11.2026).
        Darum die Varianten der Reihe nach: Credit ganz,
        dann jeder Einzel-Artist — jeweils mit dem Titel wie getaggt und ohne
        Mix-Angabe. Der Normalfall bleibt bei EINER Anfrage."""
        credits = (
            list(dict.fromkeys([artist] + self._all_artists(artist)))
            if artist else [None]
        )
        titles = list(dict.fromkeys([title, self._clean_title(title)]))
        for credit in credits:
            for tit in titles:
                query = f"artist:{credit} track:{tit}" if credit else f"track:{tit}"
                results = sp.search(q=query, type="track", limit=1)
                items = results.get("tracks", {}).get("items", [])
                if not items:
                    continue
                # Geprueft wird immer gegen den GANZEN Tag (Credit + Titel),
                # egal mit welcher Variante gesucht wurde.
                genres = self._verified_hit_genres(sp, items[0], artist, title)
                if genres is not None:
                    # Verifizierter Treffer: weitere Varianten braechten
                    # denselben Track — auch ohne Genres hier aufhoeren.
                    return genres
        return []

    def _verified_hit_genres(self, sp, item: dict, artist: str | None, title: str) -> list[str] | None:
        """Genres eines Spotify-Suchtreffers — None, wenn der Treffer NICHT
        der Track der Datei ist.

        Treffer VERIFIZIEREN, bevor seine Artist-Genres uebernommen werden:
        die Spotify-Suche liefert auch bei Nicht-Treffern "irgendwas" — Titel
        muss (basis-bereinigt) passen und, wenn ein Artist bekannt ist,
        Subset-sicher korroborieren (Audit 2026-08-31)."""
        cand_title = item.get("name") or ""
        # Leerer Basistitel (nicht-lateinische Schrift) ist nie ein
        # Titel-Match (utils.base_title_ratio, Audit 30.11.2026).
        title_ok = base_title_ratio(
            normalize(clean_base_title(title)),
            normalize(clean_base_title(cand_title)),
        ) >= 80
        if not title_ok:
            return None
        cands = [
            a for a in item.get("artists", [])
            if a.get("name") and a.get("id")
        ]
        if artist:
            # Der Artist-Tag ist ein CREDIT aus dem Dateinamen ('A, B'),
            # Spotify liefert die Artists einzeln. Der ganze Credit gegen
            # jeden Einzel-Artist passte bei Collabs nie (die Tokens des
            # Co-Artists sind keine harmlosen Zusatz-Tokens) -> jeder
            # Mehr-Artist-Track blieb 'Unknown'
            # ('Benefice, Enfor - Halloween', 19.11.2026). Darum: Credit
            # ganz UND in Einzelnamen pruefen
            # (ganz zuerst — 'Above & Beyond' ist EIN Artist).
            wanted = dict.fromkeys([artist] + self._all_artists(artist))
            matched = []
            for name in wanted:
                for cand in cands:
                    if cand not in matched and artist_names_match(name, cand["name"]):
                        matched.append(cand)
        else:
            matched = cands[:1]
        if not matched:
            return None
        # Genres NUR von Artists, die zum Tag passen (Reihenfolge des
        # Tags) — nie vom zufaellig zuerst gelisteten Fremd-Artist. Es
        # gewinnt der erste, dessen Genres auf eine Genre-Regel passen;
        # sonst der erste, der ueberhaupt welche hat.
        fallback: list[str] = []
        for cand in matched:
            genres = sp.artist(cand["id"]).get("genres") or []
            if genres and self._matches_any_rule(genres):
                return genres
            if genres and not fallback:
                fallback = genres
        return fallback
