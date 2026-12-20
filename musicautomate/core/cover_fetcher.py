"""
Cover Art Fetcher - findet/repariert Cover Art via Spotify.
Konvertiert WAV/FLAC/AIFF -> MP3 320kbit, repariert korrupte Cover, sucht fehlende auf Spotify.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
import unicodedata
import urllib.request
from pathlib import Path

import spotipy
from spotipy.cache_handler import MemoryCacheHandler
from spotipy.oauth2 import SpotifyClientCredentials, SpotifyOauthError
from rapidfuzz import fuzz
from mutagen import File as MutagenFile
from mutagen.id3 import ID3, APIC, ID3NoHeaderError
from mutagen.flac import FLAC, Picture

from musicautomate.core.audio_formats import AUDIO_EXTENSIONS, CONVERT_TO_MP3_EXTENSIONS
from musicautomate.core.file_claim import exclusive
from musicautomate.core.config import Config, resolve_executable_path
from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.i18n import t

# Subprocess ohne CMD-Fenster auf Windows
_SUBPROCESS_KWARGS = {}
if os.name == "nt":
    _si = subprocess.STARTUPINFO()
    _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _SUBPROCESS_KWARGS["startupinfo"] = _si
    _SUBPROCESS_KWARGS["creationflags"] = subprocess.CREATE_NO_WINDOW


# ==============================
# CONSTANTS
# ==============================

BAD_COVER_HASHES = {
    "bf1faa502b2d4a58c9f36b1738dde155",
}

CORRUPT_PREFIXES = [
    b"Cover (front)\x00",
    b"Cover\x00",
]

# MP3-Konvertierung: Bitrate für ffmpeg lame encoder
MP3_BITRATE = "320k"

TRANSLIT_MAP = {
    "o": "o", "O": "O", "ae": "ae", "Ae": "Ae", "oe": "oe", "Oe": "Oe",
    "\u00f8": "o", "\u00d8": "O", "\u00e6": "ae", "\u00c6": "Ae",
    "\u0153": "oe", "\u0152": "Oe", "\u00df": "ss", "\u0142": "l",
    "\u0141": "L", "\u0111": "d", "\u0110": "D", "\u00f0": "d",
    "\u00d0": "D", "\u00fe": "th", "\u00de": "Th", "\u00fc": "u",
    "\u00dc": "U", "\u00f6": "o", "\u00d6": "O", "\u00e4": "a",
    "\u00c4": "A", "\u016b": "u", "\u016a": "U",
}

MIX_TYPES = {
    "original mix", "extended mix", "club mix", "radio edit", "radio mix",
    "short mix", "dub mix", "vocal mix", "instrumental mix", "instrumental",
    "extended version", "original version", "album version", "original",
    "extended", "vip remix", "vip mix", "vip", "dj edit",
}

# ==============================
# NORMALIZATION
# ==============================

def normalize(s: str) -> str:
    if not s:
        return ""
    s = s.lower()
    for k, v in TRANSLIT_MAP.items():
        s = s.replace(k, v.lower())
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def clean_for_search(s: str) -> str:
    if not s:
        return ""
    for k, v in TRANSLIT_MAP.items():
        s = s.replace(k, v)
    s = re.sub(r"[!$#@%^*+=<>{}|\\~`]", "", s)
    s = re.sub(r"\.(?=[A-Za-z])", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# ==============================
# FILENAME PARSING
# ==============================

# Kollab-Separatoren, zweistufig: erst die starken (,/&/×), dann je Fragment
# die weichen (" x "/" vs "/" feat. " — Leerzeichen-pflichtig, damit Namen wie
# "Charli XCX" oder "Xzibit" intakt bleiben). Die Zweistufigkeit verhindert,
# dass ein " X " am NAMENSENDE vor einem starken Separator gefressen wird:
# "Ziggy X & Timbo" -> ["Ziggy X", "Timbo"] (einstufig wurde das X zum
# Separator und verschwand). feat./ft. im Artist-Teil ("S3RL ft Beanie") sind
# ebenfalls eigenstaendige Artists — Spotify listet sie einzeln.
_ARTIST_SEP_STRONG = re.compile(r"\s*[,&×]\s*")
_ARTIST_SEP_SOFT = re.compile(r"\s+(?:x|vs\.?|feat\.?|ft\.?|featuring)\s+", re.IGNORECASE)


def split_artists(artist_str: str) -> list[str]:
    parts = []
    for frag in _ARTIST_SEP_STRONG.split(artist_str):
        parts.extend(p.strip() for p in _ARTIST_SEP_SOFT.split(frag))
    return [p for p in parts if p]


def parse_filename(filename: str):
    name = os.path.splitext(filename)[0]
    if " - " not in name:
        return None

    artist_str, title = name.split(" - ", 1)
    artists = split_artists(artist_str)
    if not artists:
        return None

    parens = []
    for m in re.finditer(r"\(([^)]*)\)|\[([^\]]*)\]", title):
        parens.append(m.group(1) or m.group(2))

    base_title = re.sub(r"\s*[\(\[][^)\]]*[\)\]]\s*", " ", title).strip()
    base_title = re.sub(r"\s+", " ", base_title)

    remix_info = None
    remix_artist = None
    feat_artists = []
    mix_type = None

    for p in parens:
        low = p.lower().strip()
        feat_m = re.match(r"(?:feat\.?|ft\.?|featuring)\s+(.+)", p, re.IGNORECASE)
        if feat_m:
            feat_artists.extend(split_artists(feat_m.group(1)))
            continue
        if low in MIX_TYPES:
            mix_type = p
            continue
        remix_m = re.match(
            r"(.+?)\s+(?:Extended\s+|Club\s+)?(?:Remix|Bootleg|Rework|Flip|Edit|Dub(?:\s+Edit)?)\s*$",
            p, re.IGNORECASE,
        )
        if remix_m:
            potential_artist = remix_m.group(1).strip()
            if potential_artist.lower() not in {"vip", "dub", "club", "radio", "original", "extended", "acid", "hard", "deep", "vocal", "instrumental", "rave"}:
                remix_info = p
                remix_artist = potential_artist
                continue
            else:
                mix_type = p
                continue
        remix_m2 = re.match(r"(.+?)(?:'s?\s+)(.+?\s+(?:Remix|Mix|Bootleg|Rework|Flip|Edit|Dub|Version))\s*$", p, re.IGNORECASE)
        if remix_m2:
            remix_info = p
            remix_artist = remix_m2.group(1).strip()
            continue

    # Zotify-Dash-Form: Mix/Remix-Suffix NICHT in Klammern ("Title - Extended
    # Mix", "Title - X Remix"). Ohne Strip bleibt der Suffix im Basistitel und
    # der Vergleich gegen die gestrippte Spotify-Basis faellt unter den
    # Title-Floor von score_candidate.
    if " - " in base_title:
        head, tail = base_title.rsplit(" - ", 1)
        tail = tail.strip()
        if tail.lower() in MIX_TYPES:
            base_title = head.strip()
            if mix_type is None:
                mix_type = tail
        else:
            dash_remix = re.match(
                r"(.+?)\s+(?:Extended\s+|Club\s+|Rave\s+)?(?:Remix|Bootleg|Rework|Flip|Edit|Dub)\s*$",
                tail, re.IGNORECASE,
            )
            if dash_remix:
                potential = dash_remix.group(1).strip()
                if potential.lower() not in {"vip", "dub", "club", "radio", "original", "extended", "acid", "hard", "deep", "vocal", "instrumental", "rave"}:
                    base_title = head.strip()
                    if remix_info is None:
                        remix_info = tail
                        remix_artist = potential

    # Unbracketed feat: "Alive feat. Roxanne Emery" — Shops haengen den
    # Gast-Artist auch OHNE Klammern an den Titel; Spotify fuehrt ihn in der
    # Artist-Liste und laesst den Basistitel nackt.
    feat_tail = re.search(r"\s+(?:feat\.?|ft\.?|featuring)\s+(.+)$", base_title, re.IGNORECASE)
    if feat_tail:
        feat_artists.extend(split_artists(feat_tail.group(1)))
        base_title = base_title[:feat_tail.start()].strip()

    return {
        "artists": artists,
        "artist_str": artist_str.strip(),
        "base_title": base_title,
        "full_title": title,
        "remix_info": remix_info,
        "remix_artist": remix_artist,
        "feat_artists": feat_artists,
        "mix_type": mix_type,
        "is_remix": remix_info is not None,
    }


# ==============================
# SPOTIFY SEARCH
# ==============================

def build_queries(parsed: dict) -> list[str]:
    queries = []
    primary = clean_for_search(parsed["artists"][0])
    base = clean_for_search(parsed["base_title"])
    # Bei Kollabs (A x B) je Artist eine eigene track:-Query — Spotify listet
    # die Artists einzeln, ein kombinierter artist:-String findet nichts.
    secondary = [clean_for_search(a) for a in parsed["artists"][1:]]

    if parsed["is_remix"] and parsed["remix_artist"]:
        ra = clean_for_search(parsed["remix_artist"])
        # Gezielte track:-Queries zuerst — _search_spotify bricht beim
        # 30-Kandidaten-Cap zwischen den Queries ab; staenden die
        # Sekundaer-Artists hinter den Freitext-Queries, liefen sie nie
        # (sonst toter Code nach ~3 Queries a 10 Treffern).
        queries.append(f'artist:"{primary}" track:"{base}" {ra} remix')
        queries.append(f'artist:"{ra}" track:"{base}"')
        queries.append(f'artist:"{primary}" track:"{base}"')
        for sec in secondary:
            queries.append(f'artist:"{sec}" track:"{base}"')
        queries.append(f"{primary} {base} {ra} remix")
        queries.append(f'artist:"{ra}" {base} remix')
        queries.append(f"{primary} {base}")
    else:
        queries.append(f'artist:"{primary}" track:"{base}"')
        for sec in secondary:
            queries.append(f'artist:"{sec}" track:"{base}"')
        queries.append(f"{primary} {base}")
        norm_base = normalize(parsed["base_title"])
        if norm_base != base.lower():
            queries.append(f'artist:"{primary}" {norm_base}')
        if len(parsed["artists"]) > 1:
            all_artists = clean_for_search(parsed["artist_str"])
            queries.append(f"{all_artists} {base}")

    # Duplikate (z.B. Remixer == Kollab-Artist) kosten je einen API-Call.
    return list(dict.fromkeys(queries))


def parse_spotify_title(name: str):
    parts = name.rsplit(" - ", 1)
    if len(parts) == 2:
        base_part = parts[0].strip()
        suffix = parts[1].strip()
        # ALLE Klammern strippen (nicht nur feat) — die Datei-Seite strippt
        # auch alle; "(with X)"-Titel fielen sonst unter den Title-Floor.
        base_clean = re.sub(r"\s*\([^)]*\)", " ", base_part).strip()
        base_clean = re.sub(r"\s+", " ", base_clean)
        suffix_low = suffix.lower()
        if suffix_low in MIX_TYPES:
            return base_clean, None, False
        remix_m = re.match(r"(.+?)\s+(?:Extended\s+|Club\s+|Rave\s+)?(?:Remix|Bootleg|Rework|Flip|Edit|Dub)\s*$", suffix, re.IGNORECASE)
        if remix_m:
            ra = remix_m.group(1).strip()
            if ra.lower() not in {"vip", "dub", "club", "radio", "original", "extended"}:
                return base_clean, ra, True
            return base_clean, None, False
        return base_clean, None, False
    else:
        base = re.sub(r"\s*\(.*?\)", "", name).strip()
        remix_m = re.search(r"\((.+?)\s+(?:Extended\s+|Club\s+)?(?:Remix|Bootleg|Rework|Flip|Edit|Dub)\s*\)", name, re.IGNORECASE)
        if remix_m:
            return base, remix_m.group(1).strip(), True
        return base, None, False


def score_candidate(parsed: dict, item: dict) -> float:
    sp_name = item["name"]
    sp_artists = [a["name"] for a in item["artists"]]
    sp_base, sp_remix_artist, sp_is_remix = parse_spotify_title(sp_name)

    file_base_norm = normalize(parsed["base_title"])
    sp_base_norm = normalize(sp_base)
    if not file_base_norm or not sp_base_norm:
        # Nicht-lateinische Titel: normalize() strippt alles ausser a-z0-9 —
        # dann roh (casefold) vergleichen, statt "" hart abzulehnen.
        file_base_norm = parsed["base_title"].casefold().strip()
        sp_base_norm = sp_base.casefold().strip()
    title_sim = fuzz.token_sort_ratio(file_base_norm, sp_base_norm)

    # Title-Floor: ohne Mindest-Titel-Aehnlichkeit kein Match. Verhindert,
    # dass Artist-Score + Basis-Offset (+10) einen voellig anderen Track
    # ueber den Threshold heben (Fall: "Best For Me" statt
    # "As mean as they come" mit 45.5 >= 38).
    if title_sim < 50:
        return 0.0

    file_artists_norm = [normalize(a) for a in parsed["artists"]]
    sp_artists_norm = [normalize(a) for a in sp_artists]
    best_artist_score = 0
    for fa in file_artists_norm:
        for sa in sp_artists_norm:
            best_artist_score = max(best_artist_score, fuzz.token_sort_ratio(fa, sa))

    # Artist-Floor, analog zum Title-Floor oben: bei Allerwelts-Titeln
    # ("Paranoia", "Fire") hob Titel-Aehnlichkeit + Basis-Offset einen
    # Kandidaten mit voellig fremdem Artist ueber die 38er-Schwelle —
    # und das falsche Cover wurde eingebrannt (Audit 2026-08-31).
    if best_artist_score < 55:
        return 0.0

    remix_score = 0
    if parsed["is_remix"]:
        if not sp_is_remix:
            remix_score = -35
        elif parsed["remix_artist"] and sp_remix_artist:
            ra_sim = fuzz.token_sort_ratio(normalize(parsed["remix_artist"]), normalize(sp_remix_artist))
            if ra_sim >= 65:
                remix_score = 20
            else:
                file_ra_norm = normalize(parsed["remix_artist"])
                found_in_artists = any(fuzz.token_sort_ratio(file_ra_norm, sa) >= 70 for sa in sp_artists_norm)
                remix_score = 15 if found_in_artists else -40
        elif parsed["remix_artist"] and not sp_remix_artist:
            file_ra_norm = normalize(parsed["remix_artist"])
            found_in_artists = any(fuzz.token_sort_ratio(file_ra_norm, sa) >= 70 for sa in sp_artists_norm)
            remix_score = 10 if found_in_artists else -25
    else:
        if sp_is_remix:
            remix_score = -30

    combined = title_sim * 0.45 + best_artist_score * 0.35 + remix_score + 10
    return max(0, min(100, combined))


# ==============================
# COVER ART FETCHER
# ==============================

class CoverArtFetcher:
    # Anmeldung beim Vorhoer-Player, bevor eine Datei ersetzt, geloescht oder
    # per Tag-Umbau komplett umgeschrieben wird (core.file_claim). Der
    # CoverWorker setzt sie; None = niemand haelt Dateien.
    file_claim = None

    def __init__(self, log=None):
        self._log = log or (lambda msg: None)
        cfg = Config()
        self._sp = None
        self._client_id = cfg["spotify_client_id"]
        self._client_secret = cfg["spotify_client_secret"]

    def _get_spotify(self):
        if self._sp is None:
            # Leere/Platzhalter-Zugangsdaten nicht an accounts.spotify.com
            # schicken — klare Meldung (SpotifyCredentialsError) statt pro
            # Datei 'NICHT GEFUNDEN'.
            from musicautomate.core.spotify_session import (
                SPOTIFY_REQUEST_TIMEOUT_S, check_spotify_credentials,
            )
            check_spotify_credentials(self._client_id, self._client_secret)
            self._sp = spotipy.Spotify(
                auth_manager=SpotifyClientCredentials(
                    client_id=self._client_id,
                    client_secret=self._client_secret,
                    # In-Memory statt spotipys cwd-relativer .cache-Datei.
                    cache_handler=MemoryCacheHandler(),
                    requests_timeout=15,  # Token-POST darf den Worker nicht ewig blockieren
                ),
                requests_timeout=SPOTIFY_REQUEST_TIMEOUT_S,
            )
        return self._sp

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process_directory(self, target_dir: str, progress_cb=None, cancel_check=None) -> dict:
        """Verarbeitet alle Audio-Dateien im Verzeichnis. Gibt Statistiken + per-file results zurück.

        result['aborted']: True nur, wenn cancel_check die Spotify-Schleife
        beendet hat, bevor alle Dateien dran waren (ein Stop waehrend der
        letzten Datei ist ein kompletter Lauf)."""
        # Zugangsdaten VOR Konvertierung/Reparatur pruefen — ein Abbruch spaeter
        # wuerde die Ergebnisse dieser Schritte aus der Tabelle werfen.
        from musicautomate.core.spotify_session import check_spotify_credentials
        check_spotify_credentials(self._client_id, self._client_secret)
        self._log(t("Scanne {dir} (rekursiv)...").format(dir=target_dir))
        all_files = self._find_audio_files(target_dir)

        if not all_files:
            self._log(t("Keine Audio-Dateien gefunden."))
            return {"found": 0, "not_found": 0, "error": 0, "skipped": 0, "files": [], "aborted": False}

        self._log(t("{count} Audio-Dateien gefunden").format(count=len(all_files)))

        # WAV/FLAC/AIFF -> MP3 320kbit Konvertierung
        to_convert = [f for f in all_files if f.lower().endswith(CONVERT_TO_MP3_EXTENSIONS)]
        if to_convert:
            all_files = self._convert_to_mp3(all_files, to_convert)

        all_files = [f for f in all_files if f.lower().endswith(".mp3")]
        if not all_files:
            self._log(t("Keine verarbeitbaren Dateien uebrig."))
            return {"found": 0, "not_found": 0, "error": 0, "skipped": 0, "files": [], "aborted": False}

        # Pre-scan
        all_statuses = self._prescan(all_files)
        ok_count = sum(1 for _, s in all_statuses if s == "ok")
        corrupt_count = sum(1 for _, s in all_statuses if s == "corrupt")
        bad_count = sum(1 for _, s in all_statuses if s == "bad")
        missing_count = sum(1 for _, s in all_statuses if s == "missing")

        self._log(t("  {ok} OK, {corrupt} korrupt, {bad} falsch, {missing} fehlend").format(
            ok=ok_count, corrupt=corrupt_count, bad=bad_count, missing=missing_count,
        ))

        # Repair corrupt
        if corrupt_count > 0:
            self._repair_corrupt(all_statuses)
            all_statuses = [(fp, self._get_status(fp)) for fp in all_files]

        # Convert ID3v2.4 -> v2.3 for MP3s
        self._convert_id3_versions(all_statuses)

        # Fetch missing/bad from Spotify
        needs_work = [(fp, s) for fp, s in all_statuses if s != "ok"]
        if not needs_work:
            self._log(t("Nichts weiter zu tun (Cover Art)!"))
            file_results = [{"filepath": fp, "status": "ok"} for fp, _ in all_statuses]
            return {"found": 0, "not_found": 0, "error": 0, "skipped": ok_count, "files": file_results,
                    "aborted": False}

        self._log(t("{count} brauchen Spotify-Suche...").format(count=len(needs_work)))
        sp = self._get_spotify()

        stats = {"found": 0, "not_found": 0, "error": 0, "skipped": ok_count}
        # Build file_results for ALL files (ok ones first)
        file_results = []
        work_set = {fp for fp, _ in needs_work}
        for fp, status in all_statuses:
            if fp not in work_set:
                file_results.append({"filepath": fp, "status": "ok"})
        total = len(needs_work)
        # Urteil fuer die GUI (BasePage._run_aborted): True nur, wenn die
        # Schleife per Stop endete, bevor alle Dateien dran waren.
        aborted = False

        for i, (filepath, status) in enumerate(needs_work, 1):
            if cancel_check and cancel_check():
                self._log(t("Abgebrochen."))
                aborted = True
                break
            filename = os.path.basename(filepath)
            result = self._process_file(filepath, filename, sp, f"[{i}/{total}]")
            if result == "skipped":
                stats["skipped"] += 1
                file_results.append({"filepath": filepath, "status": "ok"})
            elif result == "found":
                stats["found"] += 1
                file_results.append({"filepath": filepath, "status": "found"})
            elif result == "not_found":
                stats["not_found"] += 1
                file_results.append({"filepath": filepath, "status": "not_found"})
            else:
                stats["error"] = stats.get("error", 0) + 1
                file_results.append({"filepath": filepath, "status": "error"})
            if progress_cb:
                progress_cb(i, total)
            time.sleep(0.1)

        self._log(t("Fertig! Eingebettet: {found}, Nicht gefunden: {not_found}, Fehler: {errors}").format(
            found=stats["found"], not_found=stats["not_found"], errors=stats["error"],
        ))
        stats["files"] = file_results
        stats["aborted"] = aborted
        return stats

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _find_audio_files(self, root_dir: str) -> list[str]:
        audio_files = []
        for dirpath, _, filenames in os.walk(root_dir):
            for f in filenames:
                if f.lower().endswith(AUDIO_EXTENSIONS):
                    audio_files.append(os.path.join(dirpath, f))
        audio_files.sort()
        return audio_files

    # Die drei Status-Helfer brauchen keine Instanz (kein Config/Spotify):
    # die Export-Kriterien (core/export_criteria) rufen _get_status direkt.
    @classmethod
    def _get_status(cls, filepath: str) -> str:
        if filepath.lower().endswith(".flac"):
            return cls._get_cover_status_flac(filepath)
        return cls._get_cover_status_mp3(filepath)

    def _prescan(self, all_files: list[str]) -> list[tuple[str, str]]:
        statuses = []
        for fp in all_files:
            statuses.append((fp, self._get_status(fp)))
        return statuses

    @staticmethod
    def _get_cover_status_mp3(filepath: str) -> str:
        try:
            tags = ID3(filepath)
            for key in tags:
                if key.startswith("APIC"):
                    data = tags[key].data
                    h = hashlib.md5(data).hexdigest()
                    if h in BAD_COVER_HASHES:
                        return "bad"
                    for prefix in CORRUPT_PREFIXES:
                        if data[:len(prefix)] == prefix:
                            return "corrupt"
                    return "ok"
        except ID3NoHeaderError:
            pass
        return "missing"

    @staticmethod
    def _get_cover_status_flac(filepath: str) -> str:
        try:
            audio = FLAC(filepath)
            if audio.pictures:
                data = audio.pictures[0].data
                h = hashlib.md5(data).hexdigest()
                if h in BAD_COVER_HASHES:
                    return "bad"
                return "ok"
        except Exception:
            pass
        return "missing"

    def _repair_corrupt(self, all_statuses: list[tuple[str, str]]):
        corrupt = [(fp, s) for fp, s in all_statuses if s == "corrupt"]
        self._log(t("Repariere {count} korrupte Cover...").format(count=len(corrupt)))
        repaired = 0
        for fp, _ in corrupt:
            if self._repair_corrupt_cover(fp):
                repaired += 1
        self._log(t("  {repaired}/{count} repariert").format(repaired=repaired, count=len(corrupt)))

    def _repair_corrupt_cover(self, filepath: str) -> bool:
        try:
            tags = ID3(filepath)
            for key in list(tags.keys()):
                if key.startswith("APIC"):
                    data = tags[key].data
                    for prefix in CORRUPT_PREFIXES:
                        if data[:len(prefix)] == prefix:
                            clean_data = data[len(prefix):]
                            if clean_data[:2] == b"\xff\xd8":
                                mime = "image/jpeg"
                            elif clean_data[:8] == b"\x89PNG\r\n\x1a\n":
                                mime = "image/png"
                            else:
                                return False
                            tags.delall("APIC")
                            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=clean_data))
                            tags.update_to_v23()
                            with exclusive(self.file_claim, filepath):
                                tags.save(filepath, v2_version=3)
                            return True
                    break
        except Exception:
            pass
        return False

    def _convert_id3_versions(self, all_statuses: list[tuple[str, str]]):
        v24_mp3s = []
        for fp, status in all_statuses:
            if status == "ok" and fp.lower().endswith(".mp3"):
                try:
                    tags = ID3(fp)
                    if tags.version[1] != 3:
                        v24_mp3s.append(fp)
                except Exception:
                    pass
        if v24_mp3s:
            self._log(t("Konvertiere {count} MP3s von ID3v2.4 nach v2.3...").format(count=len(v24_mp3s)))
            for fp in v24_mp3s:
                # Nie in-place auf dem (Netz-)Laufwerk umschreiben: mutagen
                # verschiebt beim Tag-Umbau Bytes ueber die ganze Datei — ein
                # Abbruch hinterliess eine zerstoerte, vorher fehlerfreie
                # Datei. Daher: Kopie konvertieren, dann atomar ersetzen
                # (Audit 2026-08-31).
                tmp = fp + ".v23tmp"
                try:
                    # Anmelden schon vor der Kopie: os.replace scheitert an
                    # einer im Player geladenen Datei (WinError 32) — die
                    # Kopie waere dann umsonst gewesen.
                    with exclusive(self.file_claim, fp):
                        shutil.copy2(fp, tmp)
                        tags = ID3(tmp)
                        tags.update_to_v23()
                        tags.save(tmp, v2_version=3)
                        os.replace(tmp, fp)
                except Exception as e:
                    self._log(t("  v2.3-Konvertierung fehlgeschlagen ({name}): {err}").format(
                        name=os.path.basename(fp), err=e,
                    ))
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass

    @staticmethod
    def _verify_mp3(src_path: str, mp3_path: str) -> bool:
        """Plausibilitaetspruefung der ffmpeg-Ausgabe, BEVOR die verlustfreie
        Quelle geloescht wird: Mindestgroesse, per mutagen lesbar, und —
        wenn beide Laengen lesbar sind — Dauer nicht deutlich kuerzer als
        die Quelle (abgeschnittene Ausgabe)."""
        try:
            if os.path.getsize(mp3_path) < 1024:
                return False
            audio = MutagenFile(mp3_path)
            if audio is None:
                return False
            new_len = getattr(getattr(audio, "info", None), "length", None)
            src = MutagenFile(src_path)
            src_len = getattr(getattr(src, "info", None), "length", None) if src else None
            if src_len and new_len and new_len < src_len * 0.9:
                return False
            return True
        except Exception:
            return False

    def _reapply_source_tags(self, src_path: str, mp3_path: str) -> None:
        """Nach der Konvertierung: Artist/Titel aus dem Dateinamen (Dateiname =
        Wahrheit, wie im Genre-Scan) in die neue MP3 schreiben und Genre +
        Genre-Marker (MUSICAUTOMATE_GENRE) mit der QUELLE abgleichen — ffmpeg
        ersetzt Werte ggf. durch RIFF-INFO und kopiert per -map_metadata 0
        einen Marker bedingungslos mit:
        - Quelle bestaetigt (Marker passt zum Genre): Genre + Marker dieser
          Quelle in die MP3 (nur wenn Genre/Quelle der MP3 abweichen).
        - Quelle mit Genre, aber unbestaetigt, und MP3-Genre weicht ab:
          Genre ohne Quelle nachziehen — derselbe Save entfernt den
          mitkopierten Marker.
        - Sonst (Quelle ohne Genre oder Genre schon gleich): nur den Marker
          entfernen; ein Fremd-Genre bleibt (Sache des Genre-Scans).
        Idempotent; Fehler werden geloggt und brechen die Konvertierung nicht
        ab (die MP3 ist gueltig, nur die Tags sind dann Sache des naechsten
        Genre-Scans bzw. des Export-Gates)."""
        try:
            detector = GenreDetector.bare(self._log)
            mp3 = Path(mp3_path)
            detector._sync_tags_from_filename(mp3)
            src_genre, src_source = GenreDetector._read_genre_and_marker(Path(src_path))
            mp3_genre, mp3_source = GenreDetector._read_genre_and_marker(mp3)
            if src_genre and src_source:
                if (mp3_genre, mp3_source) != (src_genre, src_source):
                    detector._write_genre_tag(mp3, src_genre, source=src_source)
            elif src_genre and mp3_genre != src_genre:
                # source None: Genre nachziehen, mitkopierten Marker im selben Save entfernen
                detector._write_genre_tag(mp3, src_genre)
            else:
                # Quelle unbestaetigt/ohne Genre: Fremd-Genre bleibt, Marker weg (No-op ohne Marker)
                detector._remove_genre_marker(mp3)
        except Exception as e:
            self._log(t("  Warnung: Tags nach Konvertierung nicht nachgezogen ({name}): {err}").format(
                name=os.path.basename(mp3_path), err=e,
            ))

    def _convert_to_mp3(self, all_files: list[str], to_convert: list[str]) -> list[str]:
        ffmpeg_path = self._find_ffmpeg()
        if not ffmpeg_path:
            self._log(t("WARNUNG: ffmpeg nicht gefunden! {count} Dateien werden übersprungen.").format(count=len(to_convert)))
            return [f for f in all_files if not f.lower().endswith(CONVERT_TO_MP3_EXTENSIONS)]

        self._log(t("Konvertiere {count} WAV/FLAC/AIFF-Dateien zu MP3 {bitrate}...").format(count=len(to_convert), bitrate=MP3_BITRATE))
        for src_path in to_convert:
            mp3_path = os.path.splitext(src_path)[0] + ".mp3"
            if os.path.exists(mp3_path):
                idx = all_files.index(src_path)
                all_files[idx] = mp3_path
                continue
            try:
                # Quelle UND entstehende MP3 beim Vorhoer-Player anmelden: die
                # Quelle wird am Ende geloescht (eine im Player geladene liesse
                # sich nicht loeschen, die fertige MP3 wuerde dann unten wieder
                # verworfen), und die halb geschriebene MP3 soll er nicht laden.
                with exclusive(self.file_claim, src_path, mp3_path):
                    result = subprocess.run(
                        [ffmpeg_path, "-i", src_path, "-y",
                         "-map", "0:a", "-map", "0:v?",
                         "-codec:a", "libmp3lame", "-b:a", MP3_BITRATE,
                         "-codec:v", "copy",
                         "-map_metadata", "0",
                         "-id3v2_version", "3", "-write_id3v1", "1",
                         mp3_path],
                        capture_output=True, text=True, timeout=300, **_SUBPROCESS_KWARGS,
                    )
                    # VOR dem endgueltigen Loeschen der verlustfreien Quelle die
                    # MP3 verifizieren — returncode 0 + Existenz reicht nicht
                    # (leere/abgeschnittene Ausgabe bei vollem Datentraeger oder
                    # Netzabbruch vernichtete sonst das Original, Audit 2026-08-31).
                    if (result.returncode == 0 and os.path.isfile(mp3_path)
                            and self._verify_mp3(src_path, mp3_path)):
                        # Tags des Genre-Moduls in die MP3 retten: ffmpeg laesst mit
                        # -map_metadata 0 den RIFF-INFO-Chunk der Quelle (IART/INAM/
                        # IGNR des Uploaders) ueber den ID3-Chunk gewinnen, den der
                        # Genre-Scan in die WAV geschrieben hat — die MP3 truege dann
                        # wieder Fremd-Tags und das Export-Gate lehnte sie ab
                        # (Review 05.09.2026). Erst nachziehen, dann Quelle loeschen.
                        self._reapply_source_tags(src_path, mp3_path)
                        os.remove(src_path)
                        idx = all_files.index(src_path)
                        all_files[idx] = mp3_path
                        self._log(t("  {name} -> MP3").format(name=os.path.basename(src_path)))
                    else:
                        if os.path.isfile(mp3_path):
                            os.remove(mp3_path)
                        all_files.remove(src_path)
                        self._log(t("  FEHLER: {name}").format(name=os.path.basename(src_path)))
            except Exception as e:
                if os.path.isfile(mp3_path):
                    os.remove(mp3_path)
                all_files.remove(src_path)
                self._log(t("  FEHLER: {name}: {err}").format(name=os.path.basename(src_path), err=e))
        return all_files

    @staticmethod
    def _find_ffmpeg() -> str | None:
        # Erst Config + Auto-Detection (siehe core.config). Damit ist der
        # Pfad in der Settings-Page konfigurierbar und wird beim ersten
        # Treffer dort persistiert.
        return resolve_executable_path("ffmpeg_path")

    def _process_file(self, filepath: str, filename: str, sp, prefix: str) -> str:
        is_flac = filepath.lower().endswith(".flac")
        status = self._get_cover_status_flac(filepath) if is_flac else self._get_cover_status_mp3(filepath)

        if status == "ok":
            return "skipped"

        reasons = {"bad": t("FALSCHES COVER"), "corrupt": t("KORRUPTES COVER"), "missing": t("KEIN COVER")}
        self._log(t("{prefix} [{reason}] {filename}").format(
            prefix=prefix, reason=reasons.get(status, t("KEIN COVER")), filename=filename,
        ))

        parsed = parse_filename(filename)
        if not parsed:
            self._log(t("{prefix} SKIP (nicht parsebar): {filename}").format(prefix=prefix, filename=filename))
            return "error"

        match = self._search_spotify(sp, parsed)
        if not match:
            self._log(t("    -> NICHT GEFUNDEN"))
            return "not_found"

        sp_display = ", ".join(a["name"] for a in match["artists"]) + " - " + match["name"]
        self._log(t("    -> Match: {sp}").format(sp=sp_display))

        cover_url = self._get_cover_url(match)
        if not cover_url:
            self._log(t("    -> Kein Cover verfügbar"))
            return "not_found"

        try:
            cover_data = self._download_image(cover_url)
        except Exception as e:
            self._log(t("    -> Download-Fehler: {err}").format(err=e))
            return "error"

        try:
            # Erst HIER anmelden — bis hierher wurde die Datei nur gelesen
            # (Cover schon gut / nichts gefunden: kein Schreiben, der Player
            # behaelt sie). Der Tag waechst um das Bild, mutagen verschiebt
            # dabei alle Audio-Bytes der Datei: das vertraegt keine laufende
            # Wiedergabe.
            with exclusive(self.file_claim, filepath):
                if is_flac:
                    self._embed_cover_flac(filepath, cover_data)
                else:
                    self._embed_cover_mp3(filepath, cover_data)
            self._log(t("    -> Cover eingebettet! ({kb} KB)").format(kb=len(cover_data) // 1024))
            return "found"
        except Exception as e:
            self._log(t("    -> Embed-Fehler: {err}").format(err=e))
            return "error"

    def _search_spotify(self, sp, parsed: dict):
        queries = build_queries(parsed)
        seen_ids = set()
        candidates = []

        for query in queries:
            try:
                results = sp.search(q=query, type="track", limit=10)
                items = (results or {}).get("tracks", {}).get("items", [])
            except SpotifyOauthError as exc:
                from musicautomate.core.reauth_logic import is_invalid_client
                if is_invalid_client(exc):
                    # Einmal klar abbrechen statt jede Datei still zu
                    # 'NICHT GEFUNDEN' zu machen (Review 26.09.2026).
                    from musicautomate.core.spotify_session import credentials_error
                    raise credentials_error(exc) from exc
                continue
            except Exception:
                continue
            for item in items:
                if item["id"] not in seen_ids:
                    seen_ids.add(item["id"])
                    candidates.append(item)
            if len(candidates) >= 30:
                break

        if not candidates:
            return None

        best_match = None
        best_score = 0
        for item in candidates:
            score = score_candidate(parsed, item)
            if score > best_score:
                best_score = score
                best_match = item

        return best_match if best_score >= 38 else None

    @staticmethod
    def _get_cover_url(track) -> str | None:
        images = track.get("album", {}).get("images", [])
        if images:
            return sorted(images, key=lambda x: x.get("height", 0), reverse=True)[0]["url"]
        return None

    @staticmethod
    def _download_image(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()

    @staticmethod
    def _detect_mime(data: bytes) -> str:
        return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"

    def _embed_cover_mp3(self, filepath: str, cover_data: bytes):
        try:
            tags = ID3(filepath)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("APIC")
        tags.add(APIC(encoding=3, mime=self._detect_mime(cover_data), type=3, desc="Cover", data=cover_data))
        tags.update_to_v23()
        tags.save(filepath, v2_version=3)

    @staticmethod
    def _embed_cover_flac(filepath: str, cover_data: bytes):
        audio = FLAC(filepath)
        audio.clear_pictures()
        pic = Picture()
        pic.type = 3
        pic.mime = "image/png" if cover_data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        pic.desc = "Cover"
        pic.data = cover_data
        audio.add_picture(pic)
        audio.save()

    @staticmethod
    def extract_cover(filepath: str) -> bytes | None:
        """Extrahiert Cover-Bilddaten aus MP3 oder FLAC. Gibt None zurück wenn kein Cover."""
        try:
            if filepath.lower().endswith(".flac"):
                audio = FLAC(filepath)
                if audio.pictures:
                    return audio.pictures[0].data
            else:
                tags = ID3(filepath)
                for key in tags:
                    if key.startswith("APIC"):
                        return tags[key].data
        except Exception:
            pass
        return None
