"""
Schreibt die Zotify-Konfiguration nach %APPDATA%/Zotify/config.json.

Wird vor jedem Zotify-Run aufgerufen, damit MusicAutomate immer mit den
gleichen Werten arbeitet — unabhaengig davon, was ein vorheriger Lauf oder
ein anderer Tool-Aufruf in die Datei geschrieben hat.

Dynamische Felder:
  - ROOT_PATH              <- Config["music_dir"]  (User-Setting)
  - SONG_ARCHIVE_LOCATION  <- %APPDATA%/Zotify     (immer user-spezifisch
                                                    ueber APPDATA env-var)

Alle anderen Felder sind fix und decken den MusicAutomate-Workflow ab
(MP3 320k, Skip-Existing, OUTPUT-Template, Lyrics aus, etc.).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from musicautomate.core.config import Config
from musicautomate.core.i18n import t


def _zotify_appdata_dir() -> Path:
    """%APPDATA%/Zotify — auf jedem User-Account korrekt aufgeloest."""
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Zotify"


def zotify_config_path() -> Path:
    """Pfad zur Zotify-config.json (Standard auf Windows)."""
    return _zotify_appdata_dir() / "config.json"


def zotify_credentials_path() -> Path:
    """Pfad zur Zotify-credentials.json — wird beim ersten interaktiven
    Login angelegt und cached den Spotify-Account-Auth-Token. Fehlt sie,
    prompted Zotify mit input('Username: '), was unter pythonw.exe ohne
    Konsole sofort mit EOFError crasht. Der Downloader prueft das vor
    dem Subprocess-Start und faellt bei Bedarf auf einen sichtbaren
    Login-Modus zurueck."""
    return _zotify_appdata_dir() / "credentials.json"


def credentials_from_own_client_id(path: Path | None = None) -> bool:
    """True, wenn die credentials.json aus einem zotify-Login MIT eigener
    Client-ID stammt: zotify 0.17.3 speichert dann OAuth-Zugangsdaten samt
    "client_id" (config.py:715-723, gelesen in :680-687); die Zugangsdaten des
    eingebauten Zugangs haben das Feld nicht. Solche Zugangsdaten nimmt
    Spotify fuer Downloads seit August 2026 nicht mehr an (zotify Issue 233).
    Fehlende, leere oder kaputte Datei: False. Liest nur, aendert nichts."""
    try:
        with open(path or zotify_credentials_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and bool(data.get("client_id"))


def build_zotify_config() -> dict:
    """Baut das Config-Dict mit den dynamischen User-Pfaden.

    Booleans/Zahlen werden bewusst als Strings codiert — so liegt die Datei
    im Format, das Zotify selbst beim ersten Start schreibt.
    """
    cfg = Config()
    root_path = cfg.get("music_dir", "") or ""
    archive_location = str(_zotify_appdata_dir())

    # DOWNLOAD_REAL_TIME ist in zotify >= 0.17 deprecated. Ersatz waere
    # DOWNLOAD_RATE_LIMITER (float, 0.0=max speed, 1.0=Echtzeit). 0.0 ist
    # der Zotify-Default und entspricht dem gewuenschten Verhalten — wir
    # lassen den Key daher ganz weg, statt ihn redundant zu schreiben.
    return {
        "ROOT_PATH": root_path,
        "DOWNLOAD_FORMAT": "mp3",
        "DOWNLOAD_QUALITY": "very_high",
        "TRANSCODE_BITRATE": "320k",
        "SKIP_EXISTING": "True",
        # BASIS-Wartezeit. Der per-Track-Zufallsaufschlag (_ZOTIFY_JITTER_MIN..
        # _ZOTIFY_JITTER_MAX Sekunden, siehe unten) kommt aus dem
        # On-Disk-Patch patch_zotify_bulk_wait_jitter(), NICHT aus diesem Wert.
        # None-aware statt `or 55`: 0 ist eine legitime Einstellung
        # ("keine Pause", SpinBox erlaubt 0) und wurde von `or` still zu 55
        # (Audit 2026-08-31).
        "BULK_WAIT_TIME": str(
            55 if cfg.get("zotify_bulk_wait_time", 55) in (None, "")
            else int(cfg.get("zotify_bulk_wait_time", 55))
        ),
        "LYRICS_TO_METADATA": "False",
        "LYRICS_TO_FILE": "False",
        "OUTPUT": "{artists} - {song_name}",
        "PRINT_DOWNLOADS": "True",
        "PRINT_ERRORS": "True",
        "SONG_ARCHIVE_LOCATION": archive_location,
        "SKIP_PREVIOUSLY_DOWNLOADED": "True",
        # Directory-Archive (.song_ids im music_dir) abschalten: fuer unseren
        # Workflow redundant (globales SONG_ARCHIVE + SKIP_EXISTING decken alles
        # ab) und sie sind die Quelle des UnicodeDecodeError-Crashs in
        # check_skippable, wenn die Datei mal kaputte Bytes enthaelt. Ausserdem
        # muellt es den (evtl. Netzlaufwerk-)music_dir mit Hidden-Files zu.
        "DISABLE_DIRECTORY_ARCHIVES": "True",
    }


def zotify_song_archive_path() -> Path:
    """Pfad des GLOBALEN Song-Archives (.song_archive) — entspricht
    SONG_ARCHIVE_LOCATION aus build_zotify_config()."""
    return _zotify_appdata_dir() / ".song_archive"


# Marker im Timestamp-Feld (Feld 2) der von MusicAutomate geseedeten Archiv-
# Zeilen. zotify parst das Feld nie (nur ids()=Feld 1 und paths()=letztes
# Feld werden gelesen) — der Marker macht unsere Zeilen fuer unseed_
# song_archive() eindeutig erkennbar, ohne das Format zu brechen.
_MA_SEED_MARKER = "[MusicAutomate:library-dup]"


def _archive_field(value) -> str:
    """Ein Feld fuer eine Archiv-Zeile: Tabs/Zeilenumbrueche wuerden das
    tab-separierte Format zerstoeren -> durch Spaces ersetzen."""
    return re.sub(r"[\t\r\n]+", " ", str(value or "")).strip()


def _replace_archive(path: Path, lines) -> None:
    """Schreibt das Song-Archiv atomar neu: Nachbar-Temp + os.replace (Audit
    30.11.2026). Vorher 'r+' + truncate direkt auf dem Archiv — ein Abbruch
    mitten im Schreiben (Worker-terminate beim Schliessen) liess ein halb
    ueberschriebenes Archiv zurueck. .song*-Dateien koennen auf Windows
    hidden sein (siehe sanitize_song_archives): das Hidden-Attribut wird fuer
    den Austausch abgenommen und danach wieder gesetzt. Wirft OSError."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.writelines(lines)
            f.flush()
            os.fsync(f.fileno())
        attrs = _unhide_on_windows(path)
        try:
            os.replace(tmp, path)
        finally:
            if attrs is not None:
                _set_attrs_on_windows(path, attrs)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _unhide_on_windows(path: Path) -> int | None:
    """Nimmt einer versteckten Datei unter Windows das Hidden-Attribut ab und
    gibt die alten Attribute zurueck (None: nichts geaendert)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        hidden = 0x02  # FILE_ATTRIBUTE_HIDDEN
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1 or attrs == 0xFFFFFFFF or not attrs & hidden:
            return None
        ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs & ~hidden)
        return attrs
    except Exception:
        return None


def _set_attrs_on_windows(path: Path, attrs: int) -> None:
    """Setzt die mit _unhide_on_windows gemerkten Attribute wieder (best effort)."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs)
    except Exception:
        pass


def seed_song_archive(entries, log=lambda _msg: None, archive_path=None) -> int:
    """Seedet das globale Zotify-Song-Archive mit Library-Duplikaten.

    zotify prueft VOR jedem Track-Download `id in SongArchive().ids()` und
    ueberspringt Treffer mit einer '### SKIPPING: ... (TRACK DOWNLOADED
    PREVIOUSLY)'-Zeile (api.py::check_skippable). Ein Seed-Eintrag pro
    Playlist-Track, der schon in der Library liegt, laesst zotify den Track
    also gar nicht erst laden — die SKIPPING-Zeile zaehlt im Downloader
    weiterhin als Progress-Tick, die Progressbar bleibt konsistent.

    Die Eintraege sind ueber _MA_SEED_MARKER im Timestamp-Feld markiert und
    werden nach dem Run via unseed_song_archive() wieder entfernt — die
    Library bleibt die einzige Wahrheit (loescht der User einen Track dort,
    wird er beim naechsten Run wieder geladen statt fuer immer geskippt).

    Args:
        entries: Iterable von Dicts mit id (Spotify-Track-ID, base62),
            artist, title, path (Library-Pfad des Duplikats).
        archive_path: Override fuer Tests. Default: globales .song_archive.

    Returns: Anzahl geschriebener Zeilen. Wirft nicht — Fehler werden
    geloggt (ein Seeding-Problem darf den Download nie verhindern).
    """
    path = Path(archive_path) if archive_path else zotify_song_archive_path()
    stamp = f"{datetime.now():%Y-%m-%d %H:%M:%S} {_MA_SEED_MARKER}"

    lines: list[str] = []
    for entry in entries:
        track_id = _archive_field(entry.get("id"))
        if not track_id:
            continue
        # Format identisch zu zotify utils.py::SongArchive.add_entry:
        # id \t timestamp \t author \t name \t filepath
        lines.append("\t".join((
            track_id,
            stamp,
            _archive_field(entry.get("artist")),
            _archive_field(entry.get("title")),
            _archive_field(entry.get("path")),
        )) + "\n")
    if not lines:
        return 0

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Endet eine bestehende Datei nicht mit Newline (hand-editiert), wuerde
        # unsere erste Zeile an die letzte fremde Zeile ankleben und beide
        # Eintraege zerstoeren -> vorher Newline nachschieben.
        needs_leading_newline = False
        try:
            if path.is_file() and path.stat().st_size:
                with open(path, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    needs_leading_newline = f.read(1) not in (b"\n", b"")
        except OSError:
            pass
        # 'a' nutzt OPEN_ALWAYS — legt die Datei bei Bedarf an und funktioniert
        # (anders als 'w'/CREATE_ALWAYS) auch auf Windows-Hidden-Files.
        with open(path, "a", encoding="utf-8", newline="") as f:
            if needs_leading_newline:
                f.write("\n")
            f.writelines(lines)
    except OSError as e:
        log(t("Zotify-Archiv-Seeding fehlgeschlagen ({path}): {err}").format(path=path, err=e))
        return 0

    log(t("{n} Library-Duplikat(e) ins Zotify-Archiv geseedet — werden beim Download übersprungen.").format(n=len(lines)))
    return len(lines)


def unseed_song_archive(log=lambda _msg: None, archive_path=None) -> int:
    """Entfernt alle von MusicAutomate geseedeten Zeilen (Marker-Zeilen)
    aus dem globalen Song-Archive. Fremde (echte zotify-)Eintraege bleiben
    unangetastet.

    Wird VOR jedem Seeding (Crash-Leichen frueherer Runs) und nach jedem
    Download-Run aufgerufen. Returns: Anzahl entfernter Zeilen. Wirft nicht.
    """
    path = Path(archive_path) if archive_path else zotify_song_archive_path()
    try:
        if not path.is_file():
            return 0
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log(t("Zotify-Archiv nicht lesbar ({path}): {err}").format(path=path, err=e))
        return 0

    kept: list[str] = []
    removed = 0
    for line in raw.splitlines(keepends=True):
        fields = line.split("\t")
        if len(fields) >= 2 and _MA_SEED_MARKER in fields[1]:
            removed += 1
        else:
            kept.append(line)
    if not removed:
        return 0

    try:
        _replace_archive(path, kept)
    except OSError as e:
        log(t("Zotify-Archiv-Unseed fehlgeschlagen ({path}): {err}").format(path=path, err=e))
        return 0

    log(t("{n} Library-Duplikat-Eintrag/-Einträge aus dem Zotify-Archiv entfernt.").format(n=removed))
    return removed


def purge_song_archive_entries(ids=(), filenames=(), log=lambda _msg: None,
                               archive_path=None) -> int:
    """Entfernt Eintraege aus dem globalen Song-Archive, damit zotify einen
    Track ERNEUT laedt (Autofix fuer beschaedigte Downloads).

    zotify traegt jeden fertigen Track via mark_downloaded() ins Archiv ein
    und ueberspringt ihn danach (SKIP_PREVIOUSLY_DOWNLOADED). Stellt der
    Downloader die Datei als beschaedigt fest, muss der Eintrag raus, sonst
    kommt beim Re-Download nur '### SKIPPING: ... (DOWNLOADED PREVIOUSLY)'.

    Args:
        ids: Spotify-Track-IDs (Feld 1 der Archivzeile).
        filenames: Basenames der von zotify gemeldeten Dateien (Feld 5 =
            zotify-Ausgabepfad) — fuer Dateien ohne Playlist-Match, deren
            ID der Downloader nicht kennt.
        archive_path: Override fuer Tests. Default: globales .song_archive.

    Returns: Anzahl entfernter Zeilen. Wirft nicht.
    """
    ids = {str(i) for i in ids if i}
    names = {os.path.basename(str(n)).lower() for n in filenames if n}
    if not ids and not names:
        return 0
    path = Path(archive_path) if archive_path else zotify_song_archive_path()
    try:
        if not path.is_file():
            return 0
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log(t("Zotify-Archiv nicht lesbar ({path}): {err}").format(path=path, err=e))
        return 0

    kept: list[str] = []
    removed = 0
    for line in raw.splitlines(keepends=True):
        fields = line.rstrip("\r\n").split("\t")
        track_id = fields[0].strip() if fields else ""
        last = os.path.basename(fields[-1].strip()).lower() if len(fields) >= 2 else ""
        # Library-Duplikat-Seeds NIE anfassen: sie halten Tracks fern, die
        # schon in der Library liegen — ein Purge wuerde genau die beim
        # Re-Download nachladen (Review 2026-09-06).
        is_seed = len(fields) >= 2 and _MA_SEED_MARKER in fields[1]
        if not is_seed and ((track_id and track_id in ids) or (last and last in names)):
            removed += 1
        else:
            kept.append(line)
    if not removed:
        return 0

    try:
        _replace_archive(path, kept)
    except OSError as e:
        log(t("Zotify-Archiv-Bereinigung fehlgeschlagen ({path}): {err}").format(path=path, err=e))
        return 0

    log(t("{n} Archiv-Eintrag/-Einträge beschädigter Downloads entfernt — zotify lädt sie erneut.").format(n=removed))
    return removed


def sanitize_song_archives(log=lambda _msg: None) -> None:
    """Repariert beschädigte Zotify-Archivdateien vor einem Run.

    zotify liest seine Archive (global `.song_archive` unter
    SONG_ARCHIVE_LOCATION, sowie das Directory-Archiv `.song_ids` /
    `.song_archive` im Download-Ordner) strikt als UTF-8
    (`open(..., encoding='utf-8')` + `readlines()`). Enthält EINE dieser
    Dateien ein ungültiges Byte (z.B. ein Track-Name wurde irgendwann in
    cp1252 reingeschrieben), crasht zotify mit `UnicodeDecodeError` in
    `check_skippable` — und zwar BEVOR der erste Track lädt. Damit ist jeder
    Download blockiert.

    Wir prüfen daher vor jedem Run alle `.song*`-Dateien im Zotify-AppData-
    Ordner und im music_dir. Dekodiert eine nicht sauber als UTF-8, schreiben
    wir sie tolerant neu (`errors='replace'`): die Track-IDs (erstes Tab-Feld,
    ASCII-base62) bleiben erhalten, nur kaputte Bytes in Namen/Pfaden werden zu
    U+FFFD. Saubere Dateien werden nicht angefasst.

    Defensive Doppelung zu DISABLE_DIRECTORY_ARCHIVES in der Config: falls die
    installierte zotify-Version das Flag nicht respektiert, faengt die
    Reparatur den Crash trotzdem ab.
    """
    cfg = Config()
    music_dir = (cfg.get("music_dir", "") or "").strip()
    bases = [_zotify_appdata_dir()]
    if music_dir:
        bases.append(Path(music_dir))

    seen = set()
    for base in bases:
        try:
            archive_files = list(base.glob(".song*")) if base.is_dir() else []
        except OSError:
            continue
        for path in archive_files:
            if path in seen:
                continue
            seen.add(path)
            try:
                if not path.is_file():
                    continue
                raw = path.read_bytes()
                try:
                    raw.decode("utf-8")
                    continue  # sauber — nicht anfassen
                except UnicodeDecodeError:
                    pass
                # WICHTIG: 'r+' statt write_text('w'). .song_ids ist auf Windows
                # eine versteckte Datei; open(...,'w') macht CREATE_ALWAYS und
                # scheitert bei Hidden-Files mit PermissionError. 'r+' nutzt
                # OPEN_EXISTING und trunkiert die bestehende Datei ohne Neuanlage.
                with open(path, "r+", encoding="utf-8", newline="") as f:
                    f.seek(0)
                    f.write(raw.decode("utf-8", errors="replace"))
                    f.truncate()
                log(t("Beschädigte Zotify-Archivdatei repariert (ungültiges UTF-8): {path}").format(path=path))
            except OSError as e:
                # z.B. Datei gelockt oder Netzlaufwerk-ACL — nicht fatal, weil
                # DISABLE_DIRECTORY_ARCHIVES den Crash ohnehin abfaengt.
                log(t("Zotify-Archivdatei übersprungen ({path}): {err}").format(path=path, err=e))


# Exakte Crash-Zeile aus Googolplexed-zotify api.py (parse_relatives), siehe
# Issue #226: liefert Spotify einen content-`type`, der nicht in `type_selector`
# steht (server-seitige Spotify-Aenderung ~06/2026), fliegt hier
# `ValueError: tuple.index(x): x not in tuple` — fatal fuer JEDEN Download,
# bevor ein Track laedt. zotify >= 0.17.x erzwingt librespot-Metadaten, daher
# greift kein zotify-Setting; der einzige Hebel ist die Quelle selbst.
_ZOTIFY_BUG_LINE = (
    "RelativeClass: type[Content | Container] = "
    "RelativeClasses[type_selector.index(resp[TYPE])]"
)
_ZOTIFY_PATCH_MARKER = "_MA_PATCH_226"


def _zotify_api_paths(zotify_exe: str | None = None) -> list[Path]:
    """Sammelt moegliche Pfade der installierten zotify/api.py.

    Deckt die beiden real genutzten Layouts ab:
      * pip --user: %APPDATA%/Python/PythonXX/site-packages/zotify/api.py
        — der Shim liegt unter .../PythonXX/Scripts/zotify.exe, daraus direkt
        ableitbar (das ist genau die Installation, die der Download startet).
      * pipx: ~/pipx/venvs/zotify/Lib/site-packages/zotify/api.py.
    """
    candidates: list[Path] = []

    # 1. Direkt vom Shim ableiten: .../Scripts/zotify.exe liegt neben
    #    site-packages bzw. Lib/site-packages.
    if zotify_exe:
        scripts_dir = Path(zotify_exe).parent
        if scripts_dir.name.lower() == "scripts":
            root = scripts_dir.parent
            candidates.append(root / "site-packages" / "zotify" / "api.py")
            candidates.append(root / "Lib" / "site-packages" / "zotify" / "api.py")

    # 2. pip --user site-packages (Python 3.x).
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates += list(
            Path(appdata).glob("Python/Python*/site-packages/zotify/api.py")
        )

    # 3. pipx-Default-Layout.
    candidates += list(
        (Path.home() / "pipx" / "venvs").glob("zotify*/Lib/site-packages/zotify/api.py")
    )

    out: list[Path] = []
    seen: set[str] = set()
    for c in candidates:
        key = str(c).lower()
        if key in seen:
            continue
        seen.add(key)
        if c.is_file():
            out.append(c)
    return out


def _patch_one_api_file(api_path: Path, log=lambda _msg: None) -> bool:
    """Patcht EINE zotify/api.py idempotent. True wenn geschrieben wurde.
    Fehler werden geloggt, NICHT geworfen — ein Patch-Problem darf den Download
    nie abbrechen."""
    try:
        src = api_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    # Andere/aeltere Version (Zeile fehlt) oder bereits gepatcht -> nichts tun.
    # Greift der offizielle Fix spaeter (Crash-Zeile geaendert/weg), wird der
    # Patch automatisch zum No-Op.
    if _ZOTIFY_BUG_LINE not in src or _ZOTIFY_PATCH_MARKER in src:
        return False

    out_lines: list[str] = []
    prev_stripped = ""
    patched = False
    for line in src.splitlines(keepends=True):
        stripped = line.strip()
        if (not patched and stripped.startswith(_ZOTIFY_BUG_LINE)
                and not prev_stripped.endswith("try:")):
            indent = line[: len(line) - len(line.lstrip())]
            eol = "\r\n" if line.endswith("\r\n") else "\n"
            out_lines.append(f"{indent}try:  # {_ZOTIFY_PATCH_MARKER}{eol}")
            out_lines.append(f"{indent}    {_ZOTIFY_BUG_LINE}{eol}")
            out_lines.append(f"{indent}except ValueError:{eol}")
            out_lines.append(f"{indent}    RelativeClass = RelativeClasses[0]{eol}")
            patched = True
        else:
            out_lines.append(line)
        if stripped:
            prev_stripped = stripped
    if not patched:
        return False

    try:
        api_path.write_text("".join(out_lines), encoding="utf-8")
    except OSError as e:
        log(t("zotify-Patch fehlgeschlagen ({path}): {err}").format(path=api_path, err=e))
        return False

    # Stale .pyc entfernen, damit der naechste zotify-Start garantiert die
    # gepatchte Quelle neu kompiliert (der mtime-Check sollte reichen).
    try:
        for pyc in (api_path.parent / "__pycache__").glob("api.*.pyc"):
            pyc.unlink()
    except OSError:
        pass

    log(t("zotify gepatcht (Workaround für Issue #226): {path}").format(path=api_path))
    return True


def patch_zotify_type_dispatch(zotify_exe: str | None = None, paths=None,
                               log=lambda _msg: None) -> None:
    """Wendet den Workaround fuer Googolplexed-zotify Issue #226 an.

    zotify >= 0.17.x crasht in `api.py::parse_relatives` mit
    `ValueError: tuple.index(x): x not in tuple`, sobald Spotify einen
    content-`type` liefert, der nicht in `type_selector` steht — fatal fuer
    JEDEN Download. Wir wrappen die betroffene Zeile auf der Platte idempotent in
    try/except und fallen auf die erwartete Klasse (`RelativeClasses[0]`)
    zurueck. Self-healing: bei einem zotify-Update wird ggf. neu gepatcht; bringt
    das Update den offiziellen Fix, wird der Patch automatisch zum No-Op.

    Defensiv wie sanitize_song_archives: hier darf nichts den Download killen.
    """
    targets = [Path(p) for p in paths] if paths is not None else _zotify_api_paths(zotify_exe)
    for api_path in targets:
        _patch_one_api_file(api_path, log=log)


# --- Pro-Track-Zufallspause (Bulk-Wait-Jitter) -------------------------------
# Zotify wartet nach JEDEM Track exakt BULK_WAIT_TIME Sekunden
# (zotify/utils.py::wait_between_downloads). Eine FIXE Pause ist ein leicht
# erkennbares, regelmaessiges Muster. Wir patchen die Wartefunktion idempotent
# so, dass pro Track ein Zufallsaufschlag von _ZOTIFY_JITTER_MIN.._MAX Sekunden
# auf die konfigurierte Basis (BULK_WAIT_TIME) addiert wird:
#     Wartezeit pro Track = Basis + random.uniform(5, 25)   (Default 55 -> 60-80s)
# V2: Die alte 6-17s-Spanne war zu schmal — uniform() liefert oft Werte nahe
# der Mitte, aufeinanderfolgende Pausen sahen fast identisch aus (beobachtet:
# 65.9/65.2/65.9). Jetzt breitere Spanne PLUS erzwungener Mindestabstand von
# >=_ZOTIFY_JITTER_MIN_DELTA s zur vorherigen Pause (Resample-Loop, max. 8
# Versuche) — Pausen unterscheiden sich sichtbar. Wert wird auf 1 Nachkomma-
# stelle gerundet, damit die PAUSED-Zeile im Log lesbar bleibt.
# Gleiches Prinzip wie patch_zotify_type_dispatch: On-Disk, idempotent (Marker),
# self-healing (nach zotify-Update neu angewendet), und defensiv — ein
# Patch-Problem darf den Download NIE abbrechen. Faellt der Anker (zotify-Version
# ohne die erwartete Zeile) weg, ist der Patch ein No-Op und es bleibt bei der
# fixen Basis-Pause (graceful degradation, kein Crash).
_ZOTIFY_WAIT_ANCHOR = "waittime = Zotify.CONFIG.get_bulk_wait_time()"
# V1-Marker ist Substring des V2-Markers — beim Patchen erst auf V2 pruefen,
# dann verbliebene V1-Zeilen entfernen (Migration bestehender Installationen).
_ZOTIFY_JITTER_MARKER_OLD = "_MA_PATCH_JITTER"
_ZOTIFY_JITTER_MARKER = "_MA_PATCH_JITTER_V2"
_ZOTIFY_JITTER_MIN = 5
_ZOTIFY_JITTER_MAX = 25
_ZOTIFY_JITTER_MIN_DELTA = 5  # Mindestabstand (s) zwischen aufeinanderfolgenden Pausen


def _patch_one_utils_file(utils_path: Path, log=lambda _msg: None) -> bool:
    """Patcht EINE zotify/utils.py idempotent: fuegt direkt nach dem Auslesen von
    BULK_WAIT_TIME einen zufaelligen Pro-Track-Aufschlag hinzu. True wenn
    geschrieben wurde. Fehler werden geloggt, NICHT geworfen."""
    try:
        src = utils_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    # Anker fehlt (andere/neuere zotify-Version) oder bereits auf V2 -> nichts tun.
    if _ZOTIFY_WAIT_ANCHOR not in src or _ZOTIFY_JITTER_MARKER in src:
        return False

    out_lines: list[str] = []
    patched = False
    for line in src.splitlines(keepends=True):
        # Migration: alte V1-Patch-Zeilen entfernen (alle tragen den V1-Marker).
        # V2-Zeilen existieren hier nicht (oben ausgeschlossen), der
        # Substring-Match trifft also nur echte V1-Reste.
        if _ZOTIFY_JITTER_MARKER_OLD in line:
            continue
        out_lines.append(line)
        if not patched and line.strip() == _ZOTIFY_WAIT_ANCHOR:
            indent = line[: len(line) - len(line.lstrip())]
            eol = "\r\n" if line.endswith("\r\n") else "\n"
            # Lokaler Import, damit es egal ist, ob utils.py 'random' schon importiert.
            # Guard auf waittime>0: BULK_WAIT_TIME=0 ("keine Pause") bleibt 0 -> kein Jitter.
            # Mindestabstand zur vorherigen Pause via Modul-Global — uniform()
            # allein liefert zu oft fast identische aufeinanderfolgende Werte.
            body = [
                f"if waittime and waittime > 0:",
                f"    import random as _ma_random",
                f"    _ma_prev = globals().get('_ma_prev_wait')",
                f"    for _ma_i in range(8):",
                f"        _ma_new = round(waittime + _ma_random.uniform({_ZOTIFY_JITTER_MIN}, {_ZOTIFY_JITTER_MAX}), 1)",
                f"        if _ma_prev is None or abs(_ma_new - _ma_prev) >= {_ZOTIFY_JITTER_MIN_DELTA}:",
                f"            break",
                f"    globals()['_ma_prev_wait'] = _ma_new",
                f"    waittime = _ma_new",
            ]
            for b in body:
                out_lines.append(f"{indent}{b}  # {_ZOTIFY_JITTER_MARKER}{eol}")
            patched = True
    if not patched:
        return False

    try:
        utils_path.write_text("".join(out_lines), encoding="utf-8")
    except OSError as e:
        log(t("zotify Bulk-Wait-Jitter-Patch fehlgeschlagen ({path}): {err}").format(path=utils_path, err=e))
        return False

    # Stale .pyc entfernen, damit der naechste zotify-Start die gepatchte Quelle neu kompiliert.
    try:
        for pyc in (utils_path.parent / "__pycache__").glob("utils.*.pyc"):
            pyc.unlink()
    except OSError:
        pass

    log(t("zotify Pro-Track-Zufallspause aktiviert (Basis + {a}-{b}s): {path}").format(
        a=_ZOTIFY_JITTER_MIN, b=_ZOTIFY_JITTER_MAX, path=utils_path,
    ))
    return True


def patch_zotify_bulk_wait_jitter(zotify_exe: str | None = None, paths=None,
                                  log=lambda _msg: None) -> None:
    """Patcht zotify/utils.py::wait_between_downloads so, dass die Pause zwischen
    Tracks pro Track um einen Zufallswert (_ZOTIFY_JITTER_MIN.._MAX s) ueber der
    konfigurierten Basis (BULK_WAIT_TIME) liegt — statt nach jedem Track exakt
    gleich lang zu warten.

    Idempotent + self-healing, analog zu patch_zotify_type_dispatch. Defensiv:
    hier darf nichts den Download killen.
    """
    if paths is not None:
        targets = [Path(p) for p in paths]
    else:
        # utils.py liegt als Geschwister-Datei neben api.py im zotify-Paket.
        targets = [api_path.parent / "utils.py" for api_path in _zotify_api_paths(zotify_exe)]
    for utils_path in targets:
        if utils_path.is_file():
            _patch_one_utils_file(utils_path, log=log)


def write_zotify_config(log=lambda _msg: None) -> Path:
    """Legt %APPDATA%/Zotify/config.json an bzw. zieht sie nach.

    Die Datei ist machine-lokal (NICHT per Cloud-Sync gesynct). Bei einer
    bestehenden, gueltigen Config werden ALLE von MusicAutomate
    kontrollierten Keys (build_zotify_config: ROOT_PATH, OUTPUT,
    SONG_ARCHIVE_LOCATION, BULK_WAIT_TIME, ...) nachgezogen — frueher
    wurde nur BULK_WAIT_TIME synchronisiert, wodurch ein geaendertes
    music_dir (oder eine von zotify selbst angelegte Default-Config)
    still in den ALTEN ROOT_PATH lud und der Downloader keine neuen
    Dateien fand (Audit 2026-08-30). Manuell ergaenzte Fremd-Keys
    bleiben erhalten. Neu geschrieben wird komplett nur, wenn die Datei
    fehlt, nicht parsebar ist oder kein (nicht-leeres) JSON-Objekt
    enthaelt.
    """
    target = zotify_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    desired = build_zotify_config()

    if target.exists():
        try:
            with open(target, encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict) and existing:
                changed_keys = [
                    key for key, val in desired.items()
                    if str(existing.get(key, "")) != str(val)
                ]
                if changed_keys:
                    existing.update(desired)
                    try:
                        with open(target, "w", encoding="utf-8") as f:
                            json.dump(existing, f, indent=4)
                        log(t("Zotify-Config nachgezogen: {keys}").format(
                            keys=", ".join(changed_keys),
                        ))
                    except OSError:
                        pass
                return target  # vorhanden & gueltig — nichts (weiter) tun
        except (OSError, json.JSONDecodeError):
            pass  # kaputt/unlesbar — neu anlegen

    with open(target, "w", encoding="utf-8") as f:
        json.dump(desired, f, indent=4)
    log(t("Zotify-Config angelegt: {path}").format(path=target))
    return target
