"""
Zentrale Konfiguration für MusicAutomate.
Laedt/speichert config.json aus %APPDATA%/MusicAutomate/.
"""

import functools
import glob
import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path


APP_DATA_DIR = Path(os.environ.get("APPDATA", os.path.expanduser("~"))) / "MusicAutomate"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = APP_DATA_DIR / "config.json"

# Serialisiert save(): parallele Writer aus Worker-Threads wuerden sich
# sonst die gemeinsame Temp-Datei (atomic write) zerschreiben.
_SAVE_LOCK = threading.RLock()
LOG_FILE = APP_DATA_DIR / "musicautomate.log"
FOUND_UPGRADES_FILE = APP_DATA_DIR / "found_upgrades.txt"
NO_REPLACEMENT_FILE = APP_DATA_DIR / "no_replacement_track_ids.txt"
# Bereits als Upgrade gemeldete Tracks (Gegenstueck zur Skip-Liste): ohne
# diese Liste meldete jeder Finder-Lauf bei finder_remove_on_found=False
# denselben Fund erneut (Doppelzeile + Browser-Tab).
FOUND_IDS_FILE = APP_DATA_DIR / "found_track_ids.txt"
SPOTIFY_CACHE_FILE = APP_DATA_DIR / ".spotify_cache"
ARTIST_ACTIVITY_FILE = APP_DATA_DIR / "artist_activity.json"
# MP3Gain merkt sich pro Datei (abspath -> "size:mtime_ns"), ob sie bereits
# analysiert/normalisiert wurde — damit Re-Runs den mp3gain-Subprozess
# ueberspringen. Fingerprint invalidiert sich selbst bei Datei-Aenderung.
MP3GAIN_ANALYZED_FILE = APP_DATA_DIR / "mp3gain_analyzed.json"
# Messwerte des letzten MP3Gain-Laufs je Datei ({abspath: {before_db,
# after_db, applied_db, status}}), damit die Anpassung nach dem Neustart in
# der Tabelle steht (Stand 01.11.2026). Getrennt vom Analyse-Index, dessen
# Format ({abspath: "size:mtime"}) Export-Kriterien und Tests lesen.
MP3GAIN_RESULTS_FILE = APP_DATA_DIR / "mp3gain_results.json"

# Vereinheitlichter Spotify-Scope: enthaelt user-follow-read fuer den
# Artist-Watcher und user-follow-modify fuer Folgen/Entfolgen per
# Rechtsklick im Watcher-Modul (18.10.2026 — ein bestehendes Cache-Token
# ohne diesen Scope verlangt EINMAL einen neuen Browser-Login). Alle Module
# nutzen denselben Scope, damit der OAuth-Cache nicht bei jedem
# Modulwechsel re-authentifiziert.
SPOTIFY_SCOPE = (
    "playlist-read-private playlist-read-collaborative "
    "playlist-modify-public playlist-modify-private "
    "user-follow-read user-follow-modify"
)

DEFAULTS = {
    # Verzeichnisse — Vorgabe: Unterordner von "Music" im Benutzerordner
    # (Windows: C:\Users\<Name>\Music\newTracks bzw. ...\Library). Liegen die
    # Ordner woanders, passt der User die Pfade in den Settings an.
    "music_dir":   os.path.join(os.path.expanduser("~"), "Music", "newTracks"),
    "library_dir": os.path.join(os.path.expanduser("~"), "Music", "Library"),
    # Handy-Ablage (export_copy_to_dump): leer = noch nicht eingerichtet;
    # der Ordner wird in den Settings gewaehlt, sobald der Schalter an ist.
    "dump_dir":    "",
    "spotify_client_id": "YOUR_SPOTIFY_CLIENT_ID",
    "spotify_client_secret": "YOUR_SPOTIFY_CLIENT_SECRET",
    "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
    # Beatport-API: braucht dein normales Account-Login. Beatport hat kein
    # oeffentliches Developer-Portal — der Code nutzt die public client_id
    # aus der Beatport-Web-App via OAuth2 Password Grant. Leer = Beatport
    # deaktiviert, Suche faellt auf andere Shops zurueck.
    "beatport_username": "",
    "beatport_password": "",
    "playlist_url": "",
    "finder_max_workers": 8,
    # Spotify-eigene laengere Version zuerst suchen (praeziseste Quelle).
    "finder_spotify_active": True,
    "finder_soundcloud_active": True,
    "finder_hypeddit_active": True,
    "finder_beatport_active": True,
    # Shops einzeln schaltbar (bis 25.10.2026 EIN Sammelschalter
    # finder_shops_active — Config._migrate_finder_shop_switches uebernimmt
    # dessen Wert beim ersten Laden in alle drei). Default: alle an.
    "finder_bandcamp_active": True,
    "finder_hardtunes_active": True,
    "finder_blackreaper_active": True,
    "finder_remove_on_found": True,
    "finder_save_no_match": True,
    # Max gleichzeitige Selenium/Firefox-Instanzen im Extended Finder
    # (zusaetzlich zu finder_max_workers; greift ueber shops/utils.py).
    "finder_max_browsers": 4,
    # Library-Abgleich: ALLE Playlist-Tracks werden VOR dem Zotify-Download
    # bzw. der Extended-Finder-Suche in EINEM Batch-Schritt gegen die Library
    # gematcht (Dateinamen-basiert, 'Artist - Title (Mix)'). Duplikate werden
    # uebersprungen statt erneut geladen/gesucht — nicht erst beim Export.
    "library_dedup_enabled": True,
    # Fuzzy-Schwelle (0-100) fuer den Artist. Der Basis-Titel muss unabhaengig
    # davon wortgleich sein (Akzente/Apostrophe/Gross-Klein egal), die
    # Mix-Bezeichnung muss passen. Hoeher = strenger.
    "library_dedup_threshold": 85,
    # Erkannte Library-Duplikate zusaetzlich aus der Spotify-Playlist
    # entfernen (Downloader: sofort nach dem Abgleich, vor zotify; Finder:
    # vor der Shop-Suche; das Log nennt die Library-Datei). Default AN —
    # ein False-Positive-Match loescht den Track aus der Playlist, ohne dass
    # er geladen wurde; die Fuzzy-Schwelle library_dedup_threshold steuert,
    # wie streng gematcht wird. Schalter bewusst behalten (18.10.2026).
    "library_dedup_remove_from_playlist": True,
    # Hauptschalter "Handy Lokal Speicher" (Einstellungen > Pfade, Stand
    # 05.12.2026): an = der Export legt zusaetzlich eine Kopie jedes Tracks in
    # dump_dir (Cover verkleinert, danach laeuft ein dort liegendes
    # genreTitleNameAdder.pyw). Fuer neue Installationen AUS; eine config.json
    # aus der Zeit vor dem Schalter behaelt das bisherige Verhalten
    # (_keep_phone_storage_for_existing_config).
    "export_copy_to_dump": False,
    # Beim Dump in die Handy-Ablage das eingebettete Cover verkleinern, damit
    # Spotify es auf dem Android-Auto-Display anzeigt (Limit ~300x300 px fuer
    # lokale Dateien). Gilt NUR fuer die Dump-Kopie — die Library-Originale
    # behalten ihr volles Cover. dump_cover_max_px steuert die Kantenlaenge.
    "export_reduce_dump_cover": True,
    "dump_cover_max_px": 300,
    # Export-Kriterien (core/export_criteria): vor dem Export muss JEDER Track
    # im Quellordner die aktivierten Kriterien erfuellen, sonst startet der
    # Export nicht (Dialog mit Liste pro Track). Default: alle drei.
    "export_require_genre": True,
    "export_require_cover": True,
    "export_require_mp3gain": True,
    # Auto-Cue (11/2026): autocue (eigenes Tool, autocue_dir) setzt Serato-
    # Hot-Cues in exportierte MP3s; MusicAutomate ruft es nur ueber
    # core/autocue_bridge auf. autocue_dir leer = das mitgelieferte autocue
    # (<repo>/autocue, seit 04.12.2026); der alte Vorgabewert
    # LEGACY_AUTOCUE_DIR (aus der Besitzerdatei <repo>/besitzer.lokal.json)
    # gilt ausserhalb von AUTOCUE_HOST ebenfalls als mitgeliefert, ohne
    # Besitzerdatei seine namensfreie Form, wenn es den Ordner hier nicht gibt
    # (Laufzeitregel autocue_bridge.uses_bundled — die config.json bleibt, wie
    # sie ist). autocue_enabled ist hier AUS — fehlt der Key in
    # der config.json, setzt Config._seed_machine_defaults ihn EINMALIG
    # rechnerabhaengig (an nur auf dem Serato-Rechner AUTOCUE_HOST; ohne
    # brauchbare Besitzerdatei auf einem Rechner mit Altordner gar nicht); ein
    # vorhandener Wert bleibt immer. autocue_auto_write aus = Cues nur per
    # Klick im Modul Auto-Cue (erster Ausbau). autocue_auto_learn: im
    # Hintergrund neu lernen, sobald autocue_learn_threshold neue Beispiele
    # (selbst gecuete oder korrigierte Tracks) da sind.
    "autocue_enabled": False,
    "autocue_dir": "",
    "autocue_auto_write": False,
    "autocue_auto_learn": True,
    "autocue_learn_threshold": 100,
    # Genre-Liste des Autocomplete im Genre-Modul (core/genre_list): frei
    # editierbar. Leer = beim naechsten Oeffnen des Genre-Moduls EINMALIG aus
    # den Genre-Tags der Library befuellt; neu gespeicherte Genres kommen dazu.
    "genres": [],
    "mp3gain_path": r"C:\Program Files (x86)\MP3Gain\mp3gain.exe",
    # Externe Tools: leer = Auto-Detection beim ersten Aufruf
    # (resolve_executable_path schreibt den gefundenen Pfad zurueck).
    "ffmpeg_path": "",
    "geckodriver_path": "",
    "zotify_path": "",
    "python_path": "",
    # Artist-Watcher (nur im Watcher-Modul): nach artist_stale_days ohne
    # Treffer (Zotify-Match oder ExtendedFinder-Upgrade) gibt es
    # artist_grace_max-mal Gnade (Uhr-Reset), danach den Vorschlag zum
    # Entfolgen. Nie getroffene Artists werden nicht bewertet.
    "artist_stale_days": 180,
    "artist_grace_max": 1,
    # Genre-Erkennung: Spotify als Stimme der Abstimmung fragen ("Spotify
    # abfragen"; der Key stammt aus der Zeit, als Spotify Last.fm vertrat).
    "genre_spotify_fallback": True,
    # Eigenes Klang-Modell fuer die Vorschlaege nutzen (gebaut im Assistenten
    # "Klang-Modell einrichten …"; "Modell verwenden" schaltet es ein).
    "genre_sound_enabled": False,
    # Download (Zotify): BASIS-Pause in Sekunden nach jedem Track (zotify
    # BULK_WAIT_TIME). Auf die Basis wird pro Track ein Zufallswert (5-25s,
    # mit >=5s Abstand zur vorherigen Pause — siehe zotify_config.
    # _ZOTIFY_JITTER_*) addiert -> 55 ergibt 60-80s pro Track.
    # Rate-Limit-Schutz + unauffaelligeres, nicht-fixes Wartemuster.
    "zotify_bulk_wait_time": 55,
    # Eine eigene Client-ID fuer zotify gibt es NICHT mehr: die zwei
    # Einstellungen dafuer sind am 05.12.2026 entfernt worden (ihre Keys
    # stehen in Config._OBSOLETE_KEYS). Belegt an der Quelle
    # von zotify 0.17.3, Commit 211647d — die Version, die tool_installer
    # installiert:
    #  * Eine eigene Client-ID bringt KEIN eigenes Limit: FORCE_LIBRE_METADATA
    #    ist dort fest True (config.py:638), Playlist- und Track-Daten laufen
    #    immer ueber den eingebauten Zugang (librespot).
    #  * Ein zotify-Login MIT eigener Client-ID speichert OAuth-Zugangsdaten
    #    dieser App und baut damit die Sitzung (config.py:715-727). Das nimmt
    #    Spotify seit August 2026 nur noch fuer die eingebaute Client-ID an
    #    (zotify Issue 233, Entwickler am 22.08.2026) -> kein Download.
    #  * Im normalen Lauf nimmt zotify die Client-ID aus den gespeicherten
    #    Zugangsdaten oder gar keine (config.py:680-691) — eine mitgegebene
    #    aendert nichts.
    # Darum gibt der Downloader zotify in keinem Aufruf eine Client-ID mit.
    # UI-Sprache: "de" (default) oder "en". Wird von musicautomate.core.i18n
    # gelesen; aenderbar ueber den Selector in der Sidebar.
    "language": "de",
    # Schriftgrößen (px), nach Funktion gruppiert. In den Settings anpassbar,
    # live angewendet. Quelle der Wahrheit für die Defaults ist
    # styles.FONT_DEFAULTS — hier gespiegelt, damit Config().get() sie kennt.
    "font_menu": 17,
    "font_title": 20,
    "font_body": 13,
    "font_input": 13,
    "font_button": 13,
    "font_table": 12,
    "font_console": 12,
    "font_status": 12,
    # Farbverlaeufe des Beatport-Themes: "kräftig" | "dezent" | "aus".
    # Einstellungen > Darstellung, live angewendet. Quelle der Wahrheit ist
    # styles.ACTIVE_GRADIENTS / GRADIENT_CHOICES — hier gespiegelt wie die Fonts.
    "ui_gradients": "kräftig",
    # Reihenfolge der Module in der Navigation (Tabs oben / Seitenleiste) als
    # Liste stabiler Keys (core/module_order.MODULE_KEYS). Geaendert wird sie
    # durch Ziehen der Module in der Navigation (gui/widgets/nav_drag.py, seit
    # 30.11.2026); das erste Modul ist die Startseite.
    # Standard = Arbeitsablauf (seit 12.11.2026; Auto-Cue seit 29.11.2026
    # direkt nach Export). Gelesen wird ausschliesslich ueber
    # core/module_order (bereinigt unbekannte/fehlende Keys und setzt ein neues
    # Modul hinter seinen Anker, NEW_MODULE_ANCHORS).
    "module_order": ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export", "autocue"],
}


# Settings-Keys, die als Geheimnis gelten und NICHT im Klartext in der
# config.json landen, sondern im OS-Credential-Manager (keyring). Alle anderen
# Werte bleiben in der config.json.
KEYRING_SERVICE = "MusicAutomate"
# lastfm_api_key ist seit 15.12.2026 kein Secret der App mehr: Last.fm
# beantwortet Lesemethoden nur noch fuer Pro-Konten. Sein Eintrag im Tresor
# bleibt bewusst unangetastet (kein Lesen, Migrieren oder Loeschen).
SECRET_KEYS = ("spotify_client_secret", "beatport_password")


# Ein Vault-Service PRO Secret (seit 26.09.2026). Im alten Layout teilten sich
# alle drei Keys den Service 'MusicAutomate' (Plain-Target, Username = Key):
# das keyring-Windows-Backend verschiebt bei jedem Write den bisherigen Plain-
# Eintrag — also das Secret eines ANDEREN Keys — in einen Compound-Eintrag und
# laesst stale Kopien zurueck; so kann ein zweiter Platzhalter-Write das
# Secret eines anderen Keys zerstoeren. Mit eigenem Service pro Key trifft
# ein Write nur noch den eigenen Eintrag. Alte Eintraege migriert
# Config._migrate_vault_layout() einmalig beim Laden; KEYRING_SERVICE bleibt
# als Legacy-Service fuer Lesen, Migration und Loeschen.
def keyring_service(key: str) -> str:
    return f"{KEYRING_SERVICE}/{key}"


# Format-Regeln fuer Zugangsdaten aus der Settings-Eingabe: Spotify-Client-ID/
# -Secret sind 32 Hex-Zeichen, das Beatport-Passwort ist
# frei, aber ohne Zeilenumbrueche/Steuerzeichen. Nur validate_credential
# prueft das — die Migrationspfade uebernehmen vorhandene Werte unveraendert.
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
CREDENTIAL_FORMATS: dict[str, tuple] = {
    "spotify_client_id": (_HEX32, "32 Hex-Zeichen (0-9, a-f) erwartet"),
    "spotify_client_secret": (_HEX32, "32 Hex-Zeichen (0-9, a-f) erwartet"),
}
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class SecretError(ValueError):
    """Ungueltige Zugangsdaten oder Vault-Fehler beim Speichern. message ist
    ein uebersetzbarer Kurztext (nie mit dem Wert), detail ein technischer
    Zusatz (z.B. Exception-Typ)."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(f"{message} ({detail})" if detail else message)
        self.message = message
        self.detail = detail


def validate_credential(key: str, value) -> str:
    """Hex-Felder (CREDENTIAL_FORMATS): strip + klein; Freitext (Beatport-
    Passwort) unveraendert. Prueft Steuerzeichen, Platzhalter und Format.
    Nur-Whitespace/None -> '' (= loeschen). Wirft SecretError — ohne den
    Wert in der Meldung."""
    raw = "" if value is None else str(value)
    if not raw.strip():
        return ""
    fmt = CREDENTIAL_FORMATS.get(key)
    # Hex-Felder normalisieren (strip, klein); Freitext (Beatport-Passwort)
    # bleibt wie eingegeben — auch fuehrende/abschliessende Leerzeichen.
    text = raw.strip().lower() if fmt is not None else raw
    if _CONTROL_CHARS.search(text):
        raise SecretError("Zeilenumbruch oder Steuerzeichen im Wert")
    placeholder = DEFAULTS.get(key)
    if placeholder and text == str(placeholder).lower():
        raise SecretError("Platzhalter ist kein gültiger Wert")
    if fmt is not None and not fmt[0].fullmatch(text):
        raise SecretError(fmt[1])
    return text


_VAULT_LOGGER = logging.getLogger("musicautomate")
_VAULT_ERRORS_LOGGED: set = set()
_VAULT_DISABLED_LOGGED = False


def _exc_detail(exc: BaseException) -> str:
    """Diagnose ohne Wert: Exception-Typ plus Win32-Fehlercode/Funktion, falls
    vorhanden (pywintypes.error hiesse sonst nur 'error')."""
    parts = [type(exc).__name__]
    for attr in ("winerror", "funcname"):
        val = getattr(exc, attr, None)
        if val not in (None, ""):
            parts.append(str(val))
    return " ".join(parts)


def _log_vault_error(action: str, key: str, exc: BaseException) -> None:
    """Vault-Fehler sichtbar machen — einmal pro Aktion+Key und Prozess, nur
    mit Exception-Typ/Win32-Code, nie mit einem Wert. Vorher wurde jeder
    Lesefehler still zum Platzhalter, und Spotify meldete spaeter nur
    'invalid_client'."""
    marker = (action, key)
    if marker in _VAULT_ERRORS_LOGGED:
        return
    # Ohne Handler (z.B. Config() vor dem AppLogger) ginge die Warnung an
    # logging.lastResort — unter pythonw ins Leere; dann NICHT als geloggt
    # merken, damit sie beim naechsten Fehler mit Handler erscheint.
    if _VAULT_LOGGER.hasHandlers():
        _VAULT_ERRORS_LOGGED.add(marker)
    _VAULT_LOGGER.warning("[Config] Credential Manager: %s von '%s' fehlgeschlagen (%s)",
                          action, key, _exc_detail(exc))


def _warn_vault_disabled_once() -> None:
    """Der Vault ist gesperrt, ohne dass der Kill-Switch gesetzt ist (APPDATA
    oder config.json ausserhalb des Roaming-Profils): einmal pro Prozess
    sichtbar machen, dass Secrets im Klartext in der config.json landen."""
    global _VAULT_DISABLED_LOGGED
    if _VAULT_DISABLED_LOGGED or os.environ.get("MUSICAUTOMATE_NO_VAULT", "") not in ("", "0"):
        return
    if _VAULT_LOGGER.hasHandlers():
        _VAULT_DISABLED_LOGGED = True
    _VAULT_LOGGER.warning("[Config] Credential Manager deaktiviert (APPDATA/config.json ausserhalb des "
                          "Roaming-Profils) — Secrets werden im Klartext in %s gehalten.", CONFIG_FILE)


def _restore_entry(kr, service: str, key: str, previous) -> None:
    """Best effort nach fehlgeschlagenem Write: vorherigen Wert zurueckschreiben
    (ohne Compound-Kopie des verworfenen Werts) bzw. einen halb geschriebenen
    Eintrag entfernen. Fehler werden geloggt, nicht verschluckt."""
    try:
        if previous is None:
            _delete_entry(kr, service, key)
        else:
            kr.set_password(service, key, previous)
            _drop_shadow_copies(kr, service, key)
    except Exception as exc:
        _log_vault_error("Wiederherstellen", key, exc)


def _vault_wins(key: str, vault_val, data: dict) -> bool:
    """Gilt der Vault-Wert? Nein, wenn er Platzhalter/Schrott ist und im
    Klartext ein gueltiger Wert liegt (z.B. ein Platzhalter im Vault +
    restaurierte config.json) — dann darf der Klartext weder ueberstimmt noch
    beim naechsten save() aus der Datei fallen."""
    if vault_val is None:
        return False
    if key in data and _vault_value_is_junk(key, vault_val) and not _vault_value_is_junk(key, data[key]):
        return False
    return True


def _drop_shadow_copies(kr, service: str, key: str) -> None:
    """Windows-Backend: set_password legt den vorherigen Eintrag als Compound
    '<key>@<service>' ab, und get_password faellt darauf zurueck, sobald der
    Plain-Eintrag (z.B. in der Credential-Manager-UI) geloescht wird — ein
    rotiertes Secret kaeme so zurueck. Nach bestaetigtem Write die Kopie
    entfernen; andere Backends haben diese Semantik nicht (no-op)."""
    try:
        backend = kr.get_keyring()
        compound = getattr(backend, "_compound_name", None)
        delete_target = getattr(backend, "_delete_password", None)
        if callable(compound) and callable(delete_target):
            delete_target(compound(key, service))
    except Exception:
        pass


def _delete_entry(kr, service: str, key: str) -> None:
    """delete_password; 'nicht vorhanden' (PasswordDeleteError) ist kein Fehler."""
    try:
        kr.delete_password(service, key)
    except Exception as exc:
        if type(exc).__name__ == "PasswordDeleteError":
            return
        raise


class _VaultReadError(Exception):
    """Interner Marker: der Vault war nicht lesbar (bereits geloggt)."""


def _vault_value_is_junk(key: str, value) -> bool:
    """Platzhalter oder (bei Hex-Feldern) formal unmoegliche Werte — z.B. ein
    'dummy_secret'."""
    if not str(value or "").strip():
        return True
    try:
        validate_credential(key, value)
    except SecretError:
        return True
    return False


def _normalized_credential(key: str, value) -> str:
    """Vergleichsform (strip/klein bei Hex-Feldern); ungueltige Werte roh."""
    try:
        return validate_credential(key, value)
    except SecretError:
        return str(value)


# Vault-Schutz: Der Credential Manager haengt NICHT an APPDATA. Ein Skript,
# das nur APPDATA auf ein Temp-Verzeichnis umbiegt, darf ueber
# Config()[secret] = ... nie ein gespeichertes Secret im Credential Manager
# ueberschreiben. Deshalb
# wird der Vault nur benutzt, wenn APP_DATA_DIR wirklich im Roaming-AppData
# der Windows-Shell liegt (unabhaengig von %APPDATA%); sonst greift der
# bestehende Klartext-Fallback in die (umgebogene) config.json. Skripte und
# Tests koennen den Vault zusaetzlich per MUSICAUTOMATE_NO_VAULT=1 abschalten.
_CSIDL_APPDATA = 0x001A


def _shell_roaming_appdata():
    """Echter Roaming-AppData-Ordner laut Windows-Shell (SHGetFolderPathW,
    CSIDL_APPDATA) — unabhaengig von der Umgebungsvariable APPDATA.
    None auf anderen Plattformen oder wenn die Abfrage fehlschlaegt."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.shell32.SHGetFolderPathW(None, _CSIDL_APPDATA, None, 0, buf) != 0:
            return None
        return Path(buf.value) if buf.value else None
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def _real_roaming_appdata():
    """Gecachte Variante von _shell_roaming_appdata (eine Shell-Abfrage pro
    Prozess; _keyring() wird bei jedem Secret-Zugriff gerufen)."""
    return _shell_roaming_appdata()


def _norm_path(p) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


def _vault_allowed() -> bool:
    """True, wenn dieser Prozess den OS-Credential-Manager benutzen darf:
    Kill-Switch MUSICAUTOMATE_NO_VAULT nicht gesetzt, CONFIG_FILE liegt in
    APP_DATA_DIR (das Sandbox-Muster 'nur CONFIG_FILE patchen' zaehlt als
    fremd) UND APP_DATA_DIR liegt im echten Roaming-AppData. Ist der echte
    Pfad nicht feststellbar (kein Windows, Shell-Fehler), bleibt es beim
    bisherigen Verhalten (erlaubt)."""
    if os.environ.get("MUSICAUTOMATE_NO_VAULT", "") not in ("", "0"):
        return False
    try:
        if _norm_path(Path(CONFIG_FILE).parent) != _norm_path(APP_DATA_DIR):
            return False
        real = _real_roaming_appdata()
        if real is None:
            return True
        return _norm_path(APP_DATA_DIR.parent) == _norm_path(real)
    except OSError:
        return True


def _import_keyring():
    """Lazy-Import von keyring; das Modul oder None, wenn es (noch) nicht
    verfuegbar ist. Das Auto-Install erledigt der Bootstrap: app.run_app()
    (Start ueber start.pyw / musicautomate/main.py) importiert keyring, womit
    run_with_autoinstall es bei Bedarf via pip nachzieht, bevor die GUI
    laeuft."""
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _keyring():
    """Zugriff auf den OS-Credential-Manager: das keyring-Modul oder None.
    Wirft bewusst NICHT — bei None faellt der Aufrufer auf Klartext-
    Speicherung in config.json zurueck. None auch, wenn der Vault fuer
    diesen Prozess gesperrt ist (_vault_allowed), damit ein Skript mit
    umgebogenem APPDATA nie die gespeicherten Secrets ueberschreibt."""
    if not _vault_allowed():
        _warn_vault_disabled_once()
        return None
    kr = _import_keyring()
    if kr is None:
        return None
    try:
        if kr.get_keyring().priority < 1:
            # fail-/null-Backend (kein nutzbarer Vault, z.B. pywin32-ctypes
            # fehlt oder PYTHON_KEYRING_BACKEND=null geerbt): wie 'keyring
            # fehlt' -> Klartext-Fallback statt Fehler bei jedem Speichern.
            return None
    except Exception:
        pass
    return kr


def vault_active() -> bool:
    """True, wenn Secrets im OS-Credential-Manager landen (sonst Klartext in
    der config.json) — fuer Statusanzeigen der GUI."""
    return _keyring() is not None


# Standard-Suchorte fuer externe Tools. Werden von resolve_executable_path()
# benutzt wenn der Config-Wert leer ist oder die hinterlegte Datei nicht
# (mehr) existiert. Reihenfolge entspricht der Suchreihenfolge.
EXECUTABLE_FALLBACKS: dict[str, dict] = {
    "ffmpeg_path": {
        "exe_name": "ffmpeg",
        "candidates": [
            r"C:\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
            r"~\ffmpeg\bin\ffmpeg.exe",
            r"~\scoop\apps\ffmpeg\current\bin\ffmpeg.exe",
        ],
    },
    "geckodriver_path": {
        "exe_name": "geckodriver",
        "candidates": [
            # webdriver_manager Cache: neueste Version wird per Glob-Pattern
            # gewaehlt (siehe resolve_executable_path).
            r"~\.wdm\drivers\geckodriver\win64\*\geckodriver.exe",
            r"C:\geckodriver\geckodriver.exe",
            r"C:\Program Files\geckodriver\geckodriver.exe",
        ],
    },
    "zotify_path": {
        "exe_name": "zotify",
        "candidates": [
            r"~\AppData\Local\Programs\Python\*\Scripts\zotify.exe",
            r"~\AppData\Roaming\Python\*\Scripts\zotify.exe",
            r"C:\Python*\Scripts\zotify.exe",
        ],
    },
    "python_path": {
        # Wird von Exporter genutzt wenn pythonw.exe -> python.exe gemapped
        # werden muss. Default leer -> exporter nutzt sys.executable.
        # BEWUSST kein exe_name: shutil.which("python") traefe auf Win11
        # haeufig den Microsoft-Store-Stub in WindowsApps und wuerde ihn
        # dauerhaft persistieren (Audit 2026-08-31). Der User kann den Pfad
        # weiterhin manuell in den Settings setzen.
        "exe_name": None,
        "candidates": [],
    },
    "mp3gain_path": {
        "exe_name": "mp3gain",
        "candidates": [
            r"C:\Program Files (x86)\MP3Gain\mp3gain.exe",
            r"C:\Program Files\MP3Gain\mp3gain.exe",
        ],
    },
}


def json_text(data, *, indent: int | None = None) -> str:
    """JSON-Text, lesbar mit Umlauten (ensure_ascii=False). Enthaelt er ein
    einzelnes Surrogat (Windows-Datei- oder Ordnername), laesst er sich nicht
    als UTF-8 schreiben — dann ASCII-escaped; json.loads liefert denselben
    String zurueck. EINE Stelle fuer config.json, die Exportliste
    (export_history) und ui_state.json (autocue_service)."""
    text = json.dumps(data, indent=indent, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(data, indent=indent)
    return text


def _expand(path: str) -> str:
    """Expandiert ~ und Umgebungsvariablen in einem Pfad."""
    return os.path.expandvars(os.path.expanduser(path))


def resolve_executable_path(key: str, persist: bool = True) -> str | None:
    """Loest den Pfad eines konfigurierbaren Executables auf.

    Reihenfolge:
      1. Config-Wert wenn gesetzt UND Datei existiert -> direkt zurueckgeben
         (kein Auto-Override, der User-Wert ist autoritativ).
      2. shutil.which(exe_name) -> aus PATH.
      3. Kandidaten aus EXECUTABLE_FALLBACKS. Glob-Pattern (z.B. fuer
         versionierte Cache-Pfade) werden expandiert; bei mehreren Treffern
         wird der zuletzt geaenderte verwendet (mtime) — lexikalisches Sortieren
         waere nicht versions-aware ('Python39' > 'Python310').

    Wenn ein Auto-Treffer gefunden wird und persist=True, wird der Pfad in
    die Config geschrieben. So sieht der User ihn beim naechsten Settings-
    Aufruf vorausgefuellt und kann ihn manuell ueberschreiben.

    Returns: Absoluter Pfad oder None wenn nichts gefunden.
    """
    spec = EXECUTABLE_FALLBACKS.get(key)
    if spec is None:
        return None

    cfg = Config()
    configured = (cfg.get(key, "") or "").strip()
    if configured and os.path.isfile(configured):
        return configured

    found: str | None = None

    exe_name = spec.get("exe_name")
    if exe_name:
        found = shutil.which(exe_name)

    if not found:
        for candidate in spec.get("candidates", []):
            expanded = _expand(candidate)
            if any(ch in expanded for ch in "*?["):
                # Nach mtime statt lexikalisch sortieren: der zuletzt
                # installierte/aktualisierte Treffer ist gewollt (geckodriver-
                # Cache UND zotify Python*-Dirs, wo 'Python39' lexikalisch hinter
                # 'Python310/311/312' einsortiert wuerde).
                matches = sorted(glob.glob(expanded), key=os.path.getmtime)
                if matches:
                    found = matches[-1]
                    break
            elif os.path.isfile(expanded):
                found = expanded
                break

    if found and persist and configured != found:
        cfg[key] = found
        cfg.save()

    return found


class Config:
    """Singleton-artige Konfiguration. Laedt beim ersten Zugriff, speichert bei Änderungen."""

    _instance = None
    _data: dict = {}
    # True, solange autocue_enabled bewusst NICHT vorbelegt ist
    # (_seed_machine_defaults, Besitzerdatei fehlt/unbrauchbar): der Default
    # gilt dann nur im Speicher und wird nicht gespeichert, bis jemand den
    # Wert selbst setzt — sonst waere das False dauerhaft.
    _autocue_seed_open = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load()
        return cls._instance

    # Pfad-Keys, fuer die ein leerer String als "noch nicht konfiguriert"
    # gilt und beim Load mit dem Default ueberschrieben werden soll. Ohne
    # diese Logik wuerden Bestands-Configs (mit "" aus der Pre-Defaults-Aera)
    # weiterhin leer bleiben.
    _PATH_KEYS_BACKFILL = ("music_dir", "library_dir", "dump_dir")

    def _load(self):
        # existing: es gab schon eine config.json mit Einstellungen (eine
        # bestehende Installation, keine neue).
        existing = False
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (json.JSONDecodeError, OSError):
                self._data = {}
            if not isinstance(self._data, dict):
                self._data = {}  # z.B. "[]": keine Einstellungen, nicht abstuerzen
            existing = bool(self._data)
        # Alte Vault-Eintraege (ein Service fuer alle Keys) einmalig in den
        # Service pro Key verschieben, dann Klartext-Secrets aus aelteren
        # config.json in den Credential Manager und aus der Datei entfernen.
        self._migrate_vault_layout()
        self._migrate_secrets()
        changed = self._migrate_finder_shop_switches()
        changed = self._drop_obsolete_keys() or changed
        changed = self._keep_phone_storage_for_existing_config(existing) or changed
        # Rechnerabhaengige Erstwerte VOR dem Auffuellen — sonst laege dort
        # schon der allgemeine Default.
        changed = self._seed_machine_defaults() or changed
        # Fehlende Keys mit Defaults auffuellen — Secrets ausgenommen, die
        # leben im keyring, nicht in der config.json.
        for key, val in DEFAULTS.items():
            if key in SECRET_KEYS:
                continue
            if key not in self._data:
                # Listen kopieren: sonst teilt sich die Config die Liste mit
                # DEFAULTS und eine In-place-Aenderung verboege den Default.
                self._data[key] = list(val) if isinstance(val, list) else val
                changed = True
        # Bestehende Configs mit leerem Pfad bekommen den Default nachgereicht
        # — ausschliesslich fuer die drei Verzeichnis-Keys, damit Tool-Pfade
        # (ffmpeg/geckodriver/...) bewusst leer bleiben koennen fuer
        # Auto-Detection.
        for key in self._PATH_KEYS_BACKFILL:
            default_val = DEFAULTS.get(key, "")
            if default_val and not (self._data.get(key) or "").strip():
                self._data[key] = default_val
                changed = True
        # Persist on first run so config.json always exists
        if changed or not CONFIG_FILE.exists():
            self.save()

    # Bis 25.10.2026 schalteten Bandcamp, Hardtunes und Blackreaper gemeinsam
    # ueber finder_shops_active; seitdem hat jede Quelle ihren eigenen Key.
    _LEGACY_SHOPS_KEY = "finder_shops_active"
    _SHOP_KEYS = ("finder_bandcamp_active", "finder_hardtunes_active",
                  "finder_blackreaper_active")

    def _migrate_finder_shop_switches(self) -> bool:
        """Uebernimmt den alten Sammelschalter in die drei Einzelschalter
        (nur dort, wo noch keiner gesetzt ist) und entfernt ihn aus der
        Config. True, wenn die Datei danach neu geschrieben werden muss."""
        if self._LEGACY_SHOPS_KEY not in self._data:
            return False
        legacy = bool(self._data.pop(self._LEGACY_SHOPS_KEY))
        for key in self._SHOP_KEYS:
            self._data.setdefault(key, legacy)
        return True

    # Seit 08.11.2026 ohne Funktion: Watcher-Nachlauf nach dem Export und die
    # Release-Zaehlung vor der Gnade sind entfallen. Seit 05.12.2026: die zwei
    # Einstellungen fuer eine eigene zotify-Client-ID (Begruendung in DEFAULTS
    # bei zotify_bulk_wait_time). Seit 15.12.2026: Last.fm (nur noch fuer
    # Pro-Konten); entfernt wird nur ein Klartext-Wert in der config.json, nie
    # der Eintrag im Tresor.
    _OBSOLETE_KEYS = ("artist_watcher_active", "artist_grace_enabled",
                      "artist_min_release_tracks",
                      "zotify_client_id_same_as_spotify", "zotify_client_id",
                      "lastfm_api_key", "genre_lastfm_min_tags")

    def _drop_obsolete_keys(self) -> bool:
        """Entfernt Keys ohne Funktion aus der Config. True, wenn die Datei
        danach neu geschrieben werden muss."""
        changed = False
        for key in self._OBSOLETE_KEYS:
            if key in self._data:
                self._data.pop(key)
                changed = True
        return changed

    def _keep_phone_storage_for_existing_config(self, existing: bool) -> bool:
        """export_copy_to_dump (Hauptschalter "Handy Lokal Speicher") ist seit
        dem 05.12.2026 fuer neue Installationen AUS. Eine config.json, die es
        schon gab und den Key noch nicht kennt, stammt aus der Zeit, als der
        Export immer dorthin kopierte — dort bleibt es AN. Ein gespeicherter
        Wert (auch ein von Hand gesetztes False) wird nie geaendert. True,
        wenn die Datei danach neu geschrieben werden muss."""
        if not existing or "export_copy_to_dump" in self._data:
            return False
        self._data["export_copy_to_dump"] = True
        return True

    def _seed_machine_defaults(self) -> bool:
        """Erstwerte, die vom Rechner abhaengen (die config.json liegt pro
        Rechner): fehlt autocue_enabled, wird es EINMALIG gesetzt — an nur auf
        dem Rechner mit Serato und autocue (autocue_bridge.is_autocue_host,
        Rechner des Besitzers laut Besitzerdatei), sonst aus. Ein
        vorhandener Wert — auch ein von Hand ausgeschaltetes False — wird nie
        geaendert. Ist die Besitzerdatei unbrauchbar oder fehlt sie auf einem
        Rechner mit altem autocue-Ordner (autocue_bridge.owner_seed_blocked),
        bleibt der Schluessel offen. True, wenn die Datei danach neu
        geschrieben werden muss.

        autocue_bridge erst hier importieren (lazy): nur beim allerersten
        Laden ohne den Key, normale Starts zahlen nichts; die Bruecke selbst
        importiert config nie auf Modulebene."""
        if "autocue_enabled" in self._data:
            return False
        try:
            from musicautomate.core.autocue_bridge import is_autocue_host, owner_seed_blocked
            if owner_seed_blocked():
                # Besitzerdatei unbrauchbar bzw. noch nicht da, obwohl hier ein
                # alter autocue-Ordner liegt: nichts vorbelegen (kein
                # dauerhaftes False); ein spaeterer Start belegt richtig vor.
                self._autocue_seed_open = True
                return False
            enabled = bool(is_autocue_host())
        except Exception:
            enabled = False  # im Zweifel aus — einschalten geht in den Einstellungen
        self._data["autocue_enabled"] = enabled
        return True

    def save(self):
        # Serialisiert ueber _SAVE_LOCK: resolve_executable_path persistiert
        # Auto-Treffer aus Worker-Threads (bis zu finder_max_browsers
        # parallele Selenium-Starts) — zwei gleichzeitige Writer wuerden
        # sich sonst die gemeinsame Temp-Datei zerschreiben
        # (Audit 2026-08-31).
        with _SAVE_LOCK:
            self._locked_save()

    def _locked_save(self):
        # Secrets, die sicher im Credential Manager liegen, nicht (zurueck) in
        # die Datei schreiben. Liegt ein Secret (noch) nicht im Vault, bleibt
        # es zur Sicherheit in der Datei, damit nichts verloren geht.
        data = dict(self._data)
        if self._autocue_seed_open:
            data.pop("autocue_enabled", None)  # nicht vorbelegt: Schluessel bleibt offen (_seed_machine_defaults)
        kr = _keyring()
        if kr is not None:
            for key in SECRET_KEYS:
                try:
                    if _vault_wins(key, self._vault_get(kr, key), self._data):
                        data.pop(key, None)
                except _VaultReadError:
                    pass
        # Atomar schreiben: Temp-Datei im selben Verzeichnis + os.replace.
        # Direktes open("w") truncatete erst — ein Abbruch zwischen Truncate
        # und Flush (z.B. Worker-terminate beim Fenster-Schliessen) zerstoerte
        # die komplette config.json (Audit 2026-08-30).
        tmp_path = CONFIG_FILE.with_suffix(".json.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(json_text(data, indent=2))  # einzelnes Surrogat: ASCII-escaped (N6)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, CONFIG_FILE)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass

    def get(self, key: str, default=None):
        if key in SECRET_KEYS:
            return self._get_secret(
                key, default if default is not None else DEFAULTS.get(key)
            )
        return self._data.get(key, default)

    def set(self, key: str, value):
        if key == "autocue_enabled":
            self._autocue_seed_open = False  # selbst gesetzt: ab jetzt gespeichert
        if key in SECRET_KEYS:
            self._set_secret(key, value)
        else:
            self._data[key] = value

    def __getitem__(self, key: str):
        if key in SECRET_KEYS:
            return self._get_secret(key, DEFAULTS.get(key, ""))
        return self._data[key]

    def __setitem__(self, key: str, value):
        self.set(key, value)

    def all(self) -> dict:
        """Alle Nicht-Secret-Werte — Secrets nie mit ausgeben, auch nicht den
        Klartext-Fallback (sonst wuerde ein Export/Backup sie mitnehmen)."""
        return {k: v for k, v in self._data.items() if k not in SECRET_KEYS}

    def secret_state(self, key: str) -> str:
        """'set' (echter Wert im Vault oder Klartext), 'unset' oder 'unreadable'
        (Vault vorhanden, aber nicht lesbar — der Wert existiert vielleicht).
        Fuer die GUI-Statusanzeige; liefert den Wert selbst nicht."""
        kr = _keyring()
        if kr is None:
            val = self._data.get(key)
        else:
            try:
                val = self._vault_get(kr, key)
            except _VaultReadError:
                if key not in self._data:
                    return "unreadable"
                val = self._data[key]
            if not _vault_wins(key, val, self._data):
                val = self._data.get(key)
        return "set" if val and val != DEFAULTS.get(key) else "unset"

    def has_secret(self, key: str) -> bool:
        """Existiert ein echter Wert (Vault oder Klartext-Fallback)? Fuer die
        GUI-Statusanzeige — liefert den Wert selbst nicht."""
        return self.secret_state(key) == "set"

    # ------------------------------------------------------------------
    # Secret-Handling: Credential Manager (keyring) statt Klartext-JSON
    # ------------------------------------------------------------------

    def _vault_get(self, kr, key: str):
        """Wert aus dem Vault: Service pro Key zuerst, dann der Legacy-Service
        (noch nicht migriert oder Migration fehlgeschlagen). Lesefehler werden
        einmal geloggt und als _VaultReadError gemeldet."""
        try:
            val = kr.get_password(keyring_service(key), key)
            if val is None:
                val = kr.get_password(KEYRING_SERVICE, key)
            return val
        except Exception as exc:
            _log_vault_error("Lesen", key, exc)
            raise _VaultReadError() from exc

    def _migrate_vault_layout(self):
        """Einmalige Migration alter Vault-Eintraege (Service 'MusicAutomate',
        Username = Key) in den Service pro Key. Der alte Eintrag wird nur nach
        bestaetigtem Read-back geloescht — sonst bleibt er fuer den naechsten
        Start stehen und wird weiter gelesen (_vault_get)."""
        kr = _keyring()
        if kr is None:
            return
        with _SAVE_LOCK:
            for key in SECRET_KEYS:
                try:
                    per_key = kr.get_password(keyring_service(key), key)
                    if per_key is not None:
                        # Neuer Eintrag gewinnt; ein liegengebliebener Legacy-
                        # Eintrag waere verdeckt und kaeme spaeter als alter
                        # Wert zurueck — weg damit. Ausnahme: der neue Eintrag
                        # ist Schrott und der alte brauchbar (anderer Build hat
                        # ein rotiertes Secret ins alte Layout geschrieben).
                        legacy = kr.get_password(KEYRING_SERVICE, key)
                        if legacy is None:
                            continue
                        if _vault_value_is_junk(key, per_key) and not _vault_value_is_junk(key, legacy):
                            kr.set_password(keyring_service(key), key, legacy)
                            if kr.get_password(keyring_service(key), key) != legacy:
                                continue
                            _drop_shadow_copies(kr, keyring_service(key), key)
                        elif _normalized_credential(key, legacy) != _normalized_credential(key, per_key):
                            _VAULT_LOGGER.warning(
                                "[Config] Alter Vault-Eintrag '%s' (Service 'MusicAutomate') weicht vom "
                                "aktuellen ab und wird verworfen — bei Bedarf in den Einstellungen neu "
                                "eintragen.", key)
                        _delete_entry(kr, KEYRING_SERVICE, key)
                        continue
                    old = kr.get_password(KEYRING_SERVICE, key)
                    if old is None:
                        continue
                    kr.set_password(keyring_service(key), key, old)
                    if kr.get_password(keyring_service(key), key) != old:
                        # Nicht bestaetigt: halben Eintrag entfernen, damit er
                        # den weiterhin gelesenen Legacy-Wert nicht verdeckt.
                        _restore_entry(kr, keyring_service(key), key, None)
                        continue
                    _delete_entry(kr, KEYRING_SERVICE, key)
                except Exception as exc:
                    _log_vault_error("Migration", key, exc)

    def _migrate_secrets(self):
        """Verschiebt im Klartext vorliegende Secrets (aus aelterer config.json)
        in den Credential Manager und entfernt sie aus _data. No-op, wenn
        keyring nicht verfuegbar ist — dann bleibt alles wie gehabt.

        Hat der Vault schon einen (anderen) Wert, gewinnt der Vault: eine
        alte config.json (Backup, Versionsverlauf eines Sync-Dienstes, fremdes Tool) darf
        das aktuelle Secret nicht ueberschreiben (Review 26.09.2026). Ist der
        Vault nicht lesbar, bleibt der Klartext stehen und nichts wird
        geschrieben."""
        kr = _keyring()
        if kr is None:
            return
        moved = False
        with _SAVE_LOCK:
            for key in SECRET_KEYS:
                if key not in self._data:
                    continue
                val = self._data[key]
                # Platzhalter/Defaults nicht in den Vault schreiben.
                if val and val != DEFAULTS.get(key):
                    try:
                        existing = self._vault_get(kr, key)
                    except _VaultReadError:
                        continue
                    if (existing is not None and _vault_value_is_junk(key, existing)
                            and not _vault_value_is_junk(key, val)):
                        # Platzhalter/Schrott im Vault (z.B. Hinterlassenschaft
                        # eines Fehl-Writes) darf brauchbaren Klartext nicht
                        # verdraengen.
                        existing = None
                    if existing is None:
                        to_write = _normalized_credential(key, val)
                        try:
                            kr.set_password(keyring_service(key), key, to_write)
                            if kr.get_password(keyring_service(key), key) != to_write:
                                _restore_entry(kr, keyring_service(key), key, None)
                                continue  # nicht bestaetigt -> Klartext vorerst behalten
                            _drop_shadow_copies(kr, keyring_service(key), key)
                        except Exception as exc:
                            _log_vault_error("Schreiben", key, exc)
                            continue
                    elif _normalized_credential(key, existing) != _normalized_credential(key, val):
                        _VAULT_LOGGER.warning(
                            "[Config] Klartext-Secret '%s' in config.json ignoriert — der Credential "
                            "Manager hat bereits einen anderen Wert; bei Bedarf in den Einstellungen "
                            "neu eintragen.", key)
                del self._data[key]
                moved = True
        if moved:
            self.save()

    def _get_secret(self, key: str, default=None):
        kr = _keyring()
        if kr is None:
            # Kein Vault verfuegbar -> Klartext-Fallback (wie frueher).
            return self._data.get(key, default)
        try:
            val = self._vault_get(kr, key)
        except _VaultReadError:
            # Vault nicht lesbar: keinen Migrations-Write versuchen, sondern
            # einen etwaigen Klartext-Wert liefern (Review 26.09.2026).
            return self._data.get(key, default)
        if _vault_wins(key, val, self._data):
            return val
        # Noch nicht migrierter Klartext-Wert? Jetzt nachholen — aber den
        # Klartext erst entfernen, wenn der Vault-Write NACHWEISLICH
        # angekommen ist. Vorher wurde bei verschlucktem set_password-Fehler
        # trotzdem geloescht und gespeichert: Secret unwiederbringlich weg,
        # sobald das Keyring-Backend fehlt (Audit 2026-08-30).
        with _SAVE_LOCK:
            if key not in self._data:
                # Kein Klartext (mehr): evtl. hat ein anderer Thread gerade
                # migriert — dann jetzt aus dem Vault lesen.
                try:
                    val = self._vault_get(kr, key)
                except _VaultReadError:
                    val = None
                return val if val is not None else default
            legacy = self._data[key]
            if legacy and legacy != DEFAULTS.get(key):
                migrated = False
                try:
                    kr.set_password(keyring_service(key), key, str(legacy))
                    migrated = kr.get_password(keyring_service(key), key) == str(legacy)
                    if not migrated:
                        _restore_entry(kr, keyring_service(key), key, None)
                except Exception as exc:
                    _log_vault_error("Schreiben", key, exc)
                    migrated = False
                if not migrated:
                    # Klartext behalten (wie _migrate_secrets) — naechster
                    # Zugriff versucht die Migration erneut.
                    return legacy
            self._data.pop(key, None)
            self.save()
            return legacy

    def _set_secret(self, key: str, value):
        """Secret setzen ('' = loeschen). Validiert die Eingabe, schreibt in den
        Service pro Key, liest zurueck und wirft SecretError bei Format- oder
        Vault-Fehlern — statt still einen Klartext-Fallback zu legen, den
        _locked_save/_get_secret nie benutzt haetten (Review 26.09.2026)."""
        value = validate_credential(key, value)
        kr = _keyring()
        if kr is None:
            # Ohne Vault im Klartext halten, damit der Wert nicht verloren geht.
            if value:
                self._data[key] = value
            else:
                self._data.pop(key, None)
            return
        service = keyring_service(key)
        with _SAVE_LOCK:
            if value:
                # Einen etwaigen Klartext-Wert (Vault war beim Laden nicht
                # beschreibbar) erst verwerfen, wenn der neue Wert NACHWEISLICH
                # im Vault liegt — sonst waere bei einem Schreibfehler beides weg.
                try:
                    previous = kr.get_password(service, key)
                except Exception as exc:
                    # Zustand unbekannt: NICHT schreiben — ein Rollback koennte
                    # sonst den alten Wert loeschen (WinVault: delete trifft
                    # Plain- und Compound-Eintrag).
                    _log_vault_error("Lesen", key, exc)
                    raise SecretError("Credential Manager nicht lesbar", _exc_detail(exc)) from exc
                try:
                    kr.set_password(service, key, value)
                    stored = kr.get_password(service, key)
                except Exception as exc:
                    _log_vault_error("Schreiben", key, exc)
                    _restore_entry(kr, service, key, previous)
                    raise SecretError("Credential Manager nicht erreichbar", _exc_detail(exc)) from exc
                if stored != value:
                    _restore_entry(kr, service, key, previous)
                    raise SecretError("Credential Manager hat den Wert nicht übernommen")
                self._data.pop(key, None)
                _drop_shadow_copies(kr, service, key)
                # Legacy-Eintrag (altes Layout) entfernen — sonst kaeme ein alter
                # Wert zurueck, falls der neue Eintrag je verschwindet.
                try:
                    _delete_entry(kr, KEYRING_SERVICE, key)
                except Exception as exc:
                    _log_vault_error("Löschen", key, exc)
            else:
                # Legacy zuerst: scheitert das Loeschen, bleibt der aktuelle
                # Wert stehen (statt dass ein alter Legacy-Wert zurueckkommt).
                try:
                    _delete_entry(kr, KEYRING_SERVICE, key)
                    _delete_entry(kr, service, key)
                except Exception as exc:
                    _log_vault_error("Löschen", key, exc)
                    raise SecretError("Credential Manager nicht erreichbar", _exc_detail(exc)) from exc
                self._data.pop(key, None)
