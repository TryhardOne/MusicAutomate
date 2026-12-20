"""
i18n: einfache Sprach-Umschaltung zwischen Deutsch (Source) und Englisch.

Standard ist Deutsch — t(key) gibt den deutschen String unveraendert zurueck.
Bei aktivem Englisch wird im _EN-Dict gemappt; fehlt ein Mapping, faellt es
auf das deutsche Original zurueck (so kracht nichts wenn eine neue Zeile
noch nicht uebersetzt wurde).

Sprachwechsel emittiert i18n.signals.language_changed; MainWindow haengt
sich dran, raeumt geladene Pages ab und re-translatet das Sidebar-Chrome.

Format-Strings mit Platzhaltern werden ueber str.format() befuellt:

    t("Verarbeite {current}/{total}...").format(current=5, total=20)
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class _I18nSignals(QObject):
    """Signal-Host fuer Sprachwechsel. Modul-Singleton."""
    language_changed = Signal(str)


signals = _I18nSignals()

LANGUAGES = ("de", "en")
DEFAULT_LANGUAGE = "de"

_current_language: str = DEFAULT_LANGUAGE


def get_language() -> str:
    return _current_language


def set_language(lang: str) -> None:
    """Setzt die aktive Sprache. No-op bei unbekanntem Code oder gleicher
    Sprache. Emittiert language_changed nur bei tatsaechlichem Wechsel."""
    global _current_language
    if lang not in LANGUAGES or lang == _current_language:
        return
    _current_language = lang
    signals.language_changed.emit(lang)


def t(key: str) -> str:
    """Uebersetzt einen deutschen Source-String. Bei DE Identity, bei EN
    Lookup im Mapping mit Fallback auf den Source-String."""
    if _current_language == "de":
        return key
    return _EN.get(key, key)


# Deutsch -> Englisch Mapping. Keys sind die deutschen Source-Strings
# (genau so wie sie im Code stehen), Werte die englischen Pendants.
# Format-Platzhalter ({current}, {total}, ...) bleiben in beiden Sprachen
# identisch, damit .format(...) in beiden funktioniert.
_EN: dict[str, str] = {
    # ------------------------------------------------------------------
    # Sidebar / Navigation
    # ------------------------------------------------------------------
    "VERARBEITUNG": "PROCESSING",
    "EXPORT": "EXPORT",
    "SPOTIFY": "SPOTIFY",
    "Sprache": "Language",

    # ------------------------------------------------------------------
    # Spotify-Session / Reauth (core/spotify_session.py)
    # ------------------------------------------------------------------
    "Spotify-Login abgelaufen → Browser zum Neu-Anmelden geöffnet": "Spotify login expired → opening browser to sign in again",
    "Spotify-Login abgelaufen — Neu-Anmeldung beim nächsten Start eines Laufs.":
        "Spotify login expired — sign in again when the next run starts.",
    # Erzwungener Browser-Login (request_auth_code, "Jetzt anmelden")
    "Spotify-Login abgebrochen.": "Spotify login cancelled.",
    "Spotify-Login nicht abgeschlossen — Zeitlimit von {minutes} Minuten erreicht; erneut auf „Jetzt anmelden“ klicken.":
        "Spotify login not completed — time limit of {minutes} minutes reached; click “Sign in now” again.",
    "Port {port} für den Spotify-Login ist belegt (hängt noch ein früherer Login?) — MusicAutomate neu starten.":
        "Port {port} for the Spotify login is in use (is an earlier login still hanging?) — restart MusicAutomate.",
    "Spotify-Login im Browser braucht eine lokale Redirect URI (http://127.0.0.1:<Port>/…), nicht: {uri}":
        "The browser Spotify login needs a local redirect URI (http://127.0.0.1:<port>/…), not: {uri}",

    # ------------------------------------------------------------------
    # Shift+Entf -> Papierkorb (gui/pages/base_page.py)
    # ------------------------------------------------------------------
    "Löschen nicht möglich, solange ein Lauf aktiv ist.": "Cannot delete while a run is active.",
    "Papierkorb-Fehler bei {name}: {err}": "Recycle bin error for {name}: {err}",
    "In den Papierkorb: {name}": "Moved to recycle bin: {name}",

    # ------------------------------------------------------------------
    # Global Toolbar
    # ------------------------------------------------------------------
    "\U0001f4c2  Tracks": "\U0001f4c2  Tracks",
    "\U0001f4da  Library": "\U0001f4da  Library",
    "⚙  Config-Ordner": "⚙  Config folder",
    "Track-Verzeichnis im Explorer öffnen": "Open tracks folder in Explorer",
    "Library-Verzeichnis im Explorer öffnen": "Open library folder in Explorer",
    "Config-Ordner in Roaming öffnen": "Open config folder in Roaming",

    # ------------------------------------------------------------------
    # MainWindow / Lifecycle
    # ------------------------------------------------------------------
    "MusicAutomate gestartet.": "MusicAutomate started.",
    # Startbildschirm (gui/startup.py)
    "WIRD GESTARTET": "STARTING UP",
    "Oberfläche wird aufgebaut...": "Building the interface...",
    "Module werden geladen...": "Loading modules...",
    "Fenster wird geöffnet...": "Opening the window...",
    # Einzelinstanz (single_instance.py): Hinweis eines zweiten Starts, wenn
    # die laufende Instanz gerade kein auffindbares Fenster hat.
    "MusicAutomate läuft bereits und wird gerade gestartet oder beendet.\n\n"
    "Bitte einen Moment warten und dann erneut starten. Reagiert das Programm "
    "dauerhaft nicht, den Python-Prozess (pythonw.exe) im Task-Manager beenden.":
        "MusicAutomate is already running and is currently starting up or "
        "shutting down.\n\n"
        "Please wait a moment and then start it again. If it stays "
        "unresponsive, end the Python process (pythonw.exe) in Task Manager.",
    "MusicAutomate beenden?": "Quit MusicAutomate?",
    "Soll MusicAutomate beendet werden?": "Do you want to quit MusicAutomate?",
    "Ja": "Yes",
    "Nein": "No",
    "Page '{label}' konnte nicht geladen werden:\n{tb}":
        "Page '{label}' could not be loaded:\n{tb}",
    "Page '{label}' konnte nicht geladen werden":
        "Page '{label}' could not be loaded",
    "Siehe Log-Panel unten für den vollen Traceback.":
        "See the log panel below for the full traceback.",

    # ------------------------------------------------------------------
    # Common UI primitives
    # ------------------------------------------------------------------
    "▶  Start": "▶  Start",
    "⏹  Stop": "⏹  Stop",
    "\U0001f50d  Scannen": "\U0001f50d  Scan",
    "▶  Ausführen": "▶  Execute",
    "\U0001f504  Neu laden": "\U0001f504  Reload",
    "Bereit": "Ready",
    "Bereit - klicke 'Scannen' für Vorschau": "Ready - click 'Scan' for preview",
    "Scanne...": "Scanning...",
    "Starte...": "Starting...",
    "Wird gestoppt...": "Stopping...",
    "Verarbeite {current}/{total}...": "Processing {current}/{total}...",
    "Fehler: {msg}": "Error: {msg}",
    "FEHLER: {msg}": "ERROR: {msg}",
    "Abgebrochen": "Aborted",
    "Fertig": "Done",

    # ------------------------------------------------------------------
    # Library-Abgleich (core/library_index.py, downloader, finder, GUI)
    # ------------------------------------------------------------------
    "Library-Abgleich: Library-Verzeichnis nicht gefunden: {path}":
        "Library check: library directory not found: {path}",
    "Library-Abgleich: {n} Datei(en) ohne 'Artist - Title'-Schema nicht indexiert.":
        "Library check: {n} file(s) without 'Artist - Title' scheme not indexed.",
    "Library-Abgleich: scanne Library...":
        "Library check: scanning library...",
    "Library-Abgleich: keine Library-Dateien indexiert — Abgleich übersprungen.":
        "Library check: no library files indexed — check skipped.",
    "Library-Abgleich: {files} Library-Dateien — gleiche {tracks} Playlist-Tracks ab...":
        "Library check: {files} library files — matching {tracks} playlist tracks...",
    "  Bereits in Library: {artist} - {title} -> {file} (Score {score})":
        "  Already in library: {artist} - {title} -> {file} (score {score})",
    "  Längere Version bereits in Library: {artist} - {title} -> {file} (Score {score})":
        "  Longer version already in library: {artist} - {title} -> {file} (score {score})",
    # Download-Ordner (music_dir) zaehlt seit 01.11.2026 im Abgleich mit.
    "  Bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})":
        "  Already in download folder: {artist} - {title} -> {file} (score {score})",
    "  Längere Version bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})":
        "  Longer version already in download folder: {artist} - {title} -> {file} (score {score})",
    "Library-Abgleich: zusätzlich {n} Datei(en) im Download-Ordner indexiert.":
        "Library check: additionally indexed {n} file(s) in the download folder.",
    "Library-Abgleich: {file} im Download-Ordner ist beschädigt oder nicht lesbar ({reason}) — zählt nicht als vorhanden.":
        "Library check: {file} in the download folder is corrupt or unreadable ({reason}) — not counted as present.",
    "{prefix} Übersprungen (bereits im Download-Ordner: {file})":
        "{prefix} Skipped (already in download folder: {file})",
    "{prefix} Übersprungen (längere Version bereits im Download-Ordner: {file})":
        "{prefix} Skipped (longer version already in download folder: {file})",
    "Library-Abgleich: {dupes} von {tracks} Tracks bereits in der Library — werden beim Download übersprungen.":
        "Library check: {dupes} of {tracks} tracks already in the library — skipping them for download.",
    "Library-Abgleich: keine Duplikate — alle {tracks} Tracks werden geladen.":
        "Library check: no duplicates — downloading all {tracks} tracks.",
    "Library-Abgleich: {dupes} von {tracks} Tracks bereits in der Library — werden übersprungen.":
        "Library check: {dupes} of {tracks} tracks already in the library — skipping them.",
    "Library-Abgleich: keine Duplikate — alle {tracks} Tracks werden durchsucht.":
        "Library check: no duplicates — searching all {tracks} tracks.",
    "Alle {count} Tracks bereits in der Library — Zotify-Download übersprungen.":
        "All {count} tracks already in the library — skipping Zotify download.",
    "{count} Library-Duplikat(e) werden aus der Playlist entfernt.":
        "Removing {count} library duplicate(s) from the playlist.",
    "{count} Library-Treffer werden aus der Playlist entfernt ({longer} davon: längere Version liegt bereits vor).":
        "Removing {count} library match(es) from the playlist ({longer} of them: longer version already present).",
    "{prefix} Übersprungen (bereits in Library: {file})":
        "{prefix} Skipped (already in library: {file})",
    "{prefix} Übersprungen (längere Version bereits in Library: {file})":
        "{prefix} Skipped (longer version already in library: {file})",
    "  davon {n} Track(s) bereits in der Library — ohne Shop-Suche übersprungen.":
        "  of these, {n} track(s) already in the library — skipped without shop search.",
    # Phasenname OHNE Zaehler: einen Statustext mit "c/t" blendet die BasePage
    # waehrend eines Laufs als Duplikat der Kennzahl aus (10.11.2026).
    "Gleiche Playlist mit Library ab...":
        "Matching playlist against library...",
    "Fertig: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt, {dups} bereits in Library":
        "Done: {downloaded} downloaded, {matched} matched, {removed} removed from playlist, {dups} already in library",
    "Abgebrochen: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt, {dups} bereits in Library":
        "Aborted: {downloaded} downloaded, {matched} matched, {removed} removed from playlist, {dups} already in library",
    " ({dups} bereits in Library)": " ({dups} already in library)",
    "{n} Library-Duplikat(e) ins Zotify-Archiv geseedet — werden beim Download übersprungen.":
        "Seeded {n} library duplicate(s) into the Zotify archive — they will be skipped during download.",
    "{n} Library-Duplikat-Eintrag/-Einträge aus dem Zotify-Archiv entfernt.":
        "Removed {n} library-duplicate entry/entries from the Zotify archive.",
    "Zotify-Archiv-Seeding fehlgeschlagen ({path}): {err}":
        "Zotify archive seeding failed ({path}): {err}",
    "Zotify-Archiv-Unseed fehlgeschlagen ({path}): {err}":
        "Zotify archive unseed failed ({path}): {err}",
    "Zotify-Archiv nicht lesbar ({path}): {err}":
        "Zotify archive not readable ({path}): {err}",
    "Zotify-Archiv-Seeding fehlgeschlagen (ignoriert): {err}":
        "Zotify archive seeding failed (ignored): {err}",
    "{count} Zotify-Rest(e) (.log/.tmp) im Musik-Ordner gesperrt — wird beim nächsten Lauf erneut versucht.":
        "{count} Zotify leftover file(s) (.log/.tmp) in the music folder are locked — will be retried on the next run.",
    "Zotify-Archiv-Unseed fehlgeschlagen (ignoriert): {err}":
        "Zotify archive unseed failed (ignored): {err}",
    "Library-Abgleich": "Library check",
    "Playlist vor Download/Finder mit Library abgleichen (Duplikate überspringen)":
        "Match playlist against library before download/finder (skip duplicates)",
    "Alle Playlist-Tracks werden in einem Schritt gegen die Library gematcht (Dateiname 'Artist - Title (Mix)'). Treffer werden weder von Zotify geladen noch vom Extended Finder gesucht.":
        "All playlist tracks are matched against the library in one step (filename 'Artist - Title (Mix)'). Matches are neither downloaded by Zotify nor searched by the Extended Finder.",
    "Duplikate zusätzlich aus der Spotify-Playlist entfernen":
        "Additionally remove duplicates from the Spotify playlist",
    "Sofort nach dem Abgleich (Downloader: vor Zotify, Finder: vor der Shop-Suche); das Log nennt die Library-Datei. Vorsicht: bei einem False-Positive-Match verschwindet der Track aus der Playlist, ohne geladen worden zu sein.":
        "Right after the library check (Downloader: before Zotify, Finder: before the shop search); the log names the library file. Caution: on a false-positive match the track disappears from the playlist without having been downloaded.",
    "Match-Schwelle:": "Match threshold:",
    "Fuzzy-Schwelle (0-100) für den Artist. Der Titel muss wortgleich sein (Akzente, Apostrophe und Groß-/Kleinschreibung egal), die Mix-Bezeichnung muss passen. Höher = strenger (weniger False-Positives). Nur im Extended Finder zählt zusätzlich die längere Version derselben Fassung (Extended / DJ Edit) als vorhanden.":
        "Fuzzy threshold (0-100) for the artist. The title must match word for word (accents, apostrophes and case don't matter), the mix designation must match. Higher = stricter (fewer false positives). In the Extended Finder only, the longer version of the same cut (Extended / DJ Edit) also counts as present.",

    # ------------------------------------------------------------------
    # Genre Page
    # ------------------------------------------------------------------
    "\U0001f3f7  Genre Detector": "\U0001f3f7  Genre Detector",
    "Datei": "File",
    "Genre": "Genre",
    "Quelle": "Source",
    "Fertig: {detected}/{total} Genres erkannt":
        "Done: {detected}/{total} genres detected",
    "Abgebrochen: {detected}/{total} Genres erkannt":
        "Aborted: {detected}/{total} genres detected",
    "Genre darf nicht leer sein.": "Genre must not be empty.",
    "Genre entfernt: {name}": "Genre removed: {name}",
    "Genre für {n} markierte Tracks entfernt": "Genre removed from {n} selected tracks",
    "Genre-Vorschlag entfernt: {genre}": "Genre suggestion removed: {genre}",
    "Platzhalter der Erkennung — Genre eintippen oder Lauf wiederholen.":
        "Detection placeholder — type a genre or run detection again.",
    "Genre kam mit der Datei und ist noch nicht geprüft — Enter im Genre-Feld bestätigt es, der Lauf lässt es unverändert.":
        "Genre came with the file and has not been checked yet — Enter in the genre cell confirms it, a run leaves it untouched.",
    "Vorhören erst nach dem Lauf möglich — die Datei wäre sonst gesperrt: {name}":
        "Preview only after the run — the file would be locked otherwise: {name}",
    "Spaltenbreiten zurücksetzen": "Reset column widths",
    # Vorhoer-Player (gui/widgets/preview_player.py, 01.11.2026)
    "Vorhören": "Preview",
    "Abspielen / Pause": "Play / Pause",
    "Vorhören beenden": "Close preview",
    "Vorhör-Player: Audio nicht verfügbar ({err}) — Dateien werden extern geöffnet.":
        "Preview player: audio not available ({err}) — files open externally.",
    "Vorhör-Player: Wiedergabe fehlgeschlagen ({name}): {err}":
        "Preview player: playback failed ({name}): {err}",
    "Vorhör-Player: Ausgabegerät nicht setzbar: {err}":
        "Preview player: could not set output device: {err}",
    "Vorheriger Track": "Previous track",
    "Nächster Track": "Next track",
    "Ausgabegerät": "Output device",
    "Standard": "Default",
    # Vorhoer-Player: Lautstaerke (22.11.2026)
    "Lautstärke": "Volume",
    "Lautstärke: {pct} %": "Volume: {pct}%",
    "Ton aus": "Muted",
    "Stummschalten": "Mute",
    "Ton an": "Unmute",
    "Genre gespeichert: {name} -> {genre}":
        "Genre saved: {name} -> {genre}",
    "Genre bestätigt: {name} -> {genre}":
        "Genre confirmed: {name} -> {genre}",
    "Genre speichern fehlgeschlagen: {name}":
        "Failed to save genre: {name}",
    "Genre für {n} markierte Tracks gesetzt: {genre}":
        "Genre set for {n} selected tracks: {genre}",
    "Kein gültiges Genre: {genre}": "Not a valid genre: {genre}",
    "Platzhalter wird nicht auf markierte Tracks übertragen: {genre}":
        "Placeholder is not copied to the selected tracks: {genre}",
    "Artist darf nicht leer sein.": "Artist must not be empty.",
    "Artist gespeichert: {name} -> {artist}":
        "Artist saved: {name} -> {artist}",
    "Artist speichern fehlgeschlagen: {name}":
        "Failed to save artist: {name}",

    # ------------------------------------------------------------------
    # Cover Page
    # ------------------------------------------------------------------
    "\U0001f3a8  Cover Art Fetcher": "\U0001f3a8  Cover Art Fetcher",
    "Sucht und repariert Cover Art via Spotify":
        "Finds and repairs cover art via Spotify",
    "Cover": "Cover",
    "Status": "Status",
    "Aktion": "Action",
    "Fertig: {found} eingebettet, {not_found} nicht gefunden, {skipped} bereits OK, {errors} Fehler":
        "Done: {found} embedded, {not_found} not found, {skipped} already OK, {errors} errors",
    "Abgebrochen: {found} eingebettet, {not_found} nicht gefunden, {skipped} bereits OK, {errors} Fehler":
        "Aborted: {found} embedded, {not_found} not found, {skipped} already OK, {errors} errors",
    "Lade Vorschaubilder...": "Loading thumbnails...",
    "✔ OK": "✔ OK",
    "✔ Eingebettet": "✔ Embedded",
    "✘ Nicht gefunden": "✘ Not found",
    "⚠ Fehler": "⚠ Error",
    "Bereits vorhanden": "Already present",
    "Cover von Spotify geholt": "Cover fetched from Spotify",
    "Kein Spotify-Match": "No Spotify match",
    "Verarbeitung fehlgeschlagen": "Processing failed",

    # ------------------------------------------------------------------
    # Export Page  (renamed: Export -> Export to Library)
    # ------------------------------------------------------------------
    "\U0001f4e6  Export to Library": "\U0001f4e6  Export to Library",
    # Navigation: in beiden Sprachen gleich (main_window._PAGE_SPECS)
    "\U0001f3f7  Genre": "\U0001f3f7  Genre",
    "\U0001f3a8  Cover": "\U0001f3a8  Cover",
    "Sortiert Dateien nach Genre in die Library, kopiert Backup, löscht Quellen":
        "Sorts files by genre into the library, copies backup, deletes sources",
    "Zielordner": "Target folder",
    "Ordner Status": "Folder status",
    "Datei Status": "File status",
    "✔ ja": "✔ yes",
    "✘ nein": "✘ no",
    "✘ nein (überschreibt)": "✘ no (overwrites)",
    "Fehler: ": "Error: ",
    "{count} Dateien gefunden. Klicke 'Ausführen' zum Kopieren.":
        "{count} files found. Click 'Execute' to copy.",
    "Scan: {count} Dateien, {n_errors} Fehler":
        "Scan: {count} files, {n_errors} errors",
    " + Kopie in den Handy Lokal Speicher": " + copy to phone local storage",
    "Export bestätigen": "Confirm export",
    "{n_export} von {n_total} Dateien kopieren{dump_info} und exportierte Quellen löschen?{skip_info}":
        "Copy {n_export} of {n_total} files{dump_info} and delete exported sources?{skip_info}",
    " ({n_skip} werden geskippt)": " ({n_skip} will be skipped)",
    "Exportiere...": "Exporting...",
    "Bereits in Library vorhanden": "Already present in library",
    "{count} Datei(en) liegen bereits in der Library:\n\n{shown}{more}\n\nSollen diese Dateien überschrieben werden?":
        "{count} file(s) already exist in the library:\n\n{shown}{more}\n\nShould these files be overwritten?",
    "Ja: Vorhandene Dateien werden überschrieben, Quellen anschließend gelöscht.\nNein: Vorhandene Dateien werden übersprungen und bleiben unverändert in der Quelle.":
        "Yes: Existing files will be overwritten, sources deleted afterwards.\nNo: Existing files will be skipped and remain unchanged in the source.",
    "Überschreiben": "Overwrite",
    "Skippen": "Skip",
    "Abbrechen": "Cancel",
    "  ... und {n} weitere": "  ... and {n} more",
    "Checking Duplicates...": "Checking duplicates...",
    "Suche nach Duplikaten in der Library...":
        "Searching for duplicates in the library...",
    "Dump wird nachbearbeitet (genreTitleNameAdder)...":
        "Post-processing the dump (genreTitleNameAdder)...",
    "{n} Duplikate in Library gefunden!":
        "{n} duplicates found in library!",
    "Keine Duplikate in Library gefunden.":
        "No duplicates found in library.",
    "Prüfe gefolgte Artists...": "Checking followed artists...",
    "Watcher fertig: {stale} zum Entfolgen / {graced} neu begnadigt / {total} Artists (Schwelle {days} Tage)":
        "Watcher done: {stale} to unfollow / {graced} newly graced / {total} artists (threshold {days} days)",
    "Watcher Fehler: {msg}": "Watcher error: {msg}",
    "Watcher abgebrochen.": "Watcher aborted.",
    "entfolgt": "unfollowed",
    "In dieser Sitzung entfolgt — bleibt bis zum Beenden in der Liste. Rechtsklick: wieder folgen.":
        "Unfollowed in this session — stays in the list until the app closes. Right-click to follow again.",
    "Auf Spotify öffnen": "Open on Spotify",
    "Artist wieder folgen": "Follow artist again",
    "Artist entfolgen": "Unfollow artist",
    "Folge {name} …": "Following {name} …",
    "Entfolge {name} …": "Unfollowing {name} …",
    "Artist gefolgt: {name}": "Artist followed: {name}",
    "Artist entfolgt: {name} — bleibt bis zum Beenden grau in der Liste":
        "Artist unfollowed: {name} — stays greyed in the list until the app closes",
    "Folgen/Entfolgen fehlgeschlagen: {msg}": "Follow/unfollow failed: {msg}",
    "Follow-Status unbekannt — Spotify-Login nötig": "Follow status unknown — Spotify login needed",
    "Folgen/Entfolgen — Follow-Status unbekannt (Spotify-Login nötig)":
        "Follow/unfollow — follow status unknown (Spotify login needed)",
    "Spotify-Login nötig — zuerst „Watcher ausführen“ (öffnet den Login), dann erneut versuchen.":
        "Spotify login needed — run “Run watcher” first (opens the login), then try again.",
    "Follow-Liste aus Cache vom {date} — Spotify-Login nötig für eine frische Liste.":
        "Follow list from cache of {date} — Spotify login needed for a fresh list.",
    "Follow-Liste aus Cache vom {date} — Spotify nicht erreichbar: {msg}":
        "Follow list from cache of {date} — Spotify unreachable: {msg}",
    "Einstellungen": "Settings",
    "Einstellung suchen … z.B. lautstärke, passwort, schrift, duplikate":
        "Search settings … e.g. loudness, password, font, duplicates",
    "Treffer": "match",
    "Fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {dumped} gedumpt, {deleted} gelöscht, {n_errors} Fehler":
        "Done: {copied} new, {overwritten} overwritten, {skipped} skipped, {dumped} dumped, {deleted} deleted, {n_errors} errors",
    "Fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {deleted} gelöscht, {n_errors} Fehler":
        "Done: {copied} new, {overwritten} overwritten, {skipped} skipped, {deleted} deleted, {n_errors} errors",

    # ------------------------------------------------------------------
    # MP3Gain Page
    # ------------------------------------------------------------------
    "\U0001f50a  MP3Gain": "\U0001f50a  MP3Gain",
    "Hebt jede MP3-Datei auf maximale Lautstärke ohne Clipping an":
        "Boosts each MP3 file to maximum volume without clipping",
    "Größe (MB)": "Size (MB)",
    "Vorher (dB)": "Before (dB)",
    "Nachher (dB)": "After (dB)",
    "Anpassung (dB)": "Change (dB)",
    "mp3gain.exe nicht gefunden - bitte Pfad in Einstellungen prüfen":
        "mp3gain.exe not found - please check path in settings",
    "Neue Tracks Verzeichnis nicht konfiguriert oder nicht vorhanden":
        "New tracks directory not configured or missing",
    "Ausstehend": "Pending",
    "Bereits analysiert": "Already analysed",
    "{count} MP3-Dateien gefunden. Klicke 'Ausführen' zum Normalisieren.":
        "{count} MP3 files found. Click 'Execute' to normalize.",
    "Normalisiere...": "Normalizing...",
    "OK": "OK",
    "Keine Änderung": "No change",
    "Fehler: {err}": "Error: {err}",
    "Fertig: {processed} angepasst, {skipped} unverändert, {n_errors} Fehler (von {total} Dateien)":
        "Done: {processed} adjusted, {skipped} unchanged, {n_errors} errors (of {total} files)",
    "Fertig: {processed} angepasst, {skipped} unverändert, {already} bereits, {n_errors} Fehler (von {total} Dateien)":
        "Done: {processed} adjusted, {skipped} unchanged, {already} already done, {n_errors} errors (of {total} files)",
    "Abgebrochen: {processed} angepasst, {skipped} unverändert, {already} bereits, {n_errors} Fehler (von {total} Dateien)":
        "Aborted: {processed} adjusted, {skipped} unchanged, {already} already done, {n_errors} errors (of {total} files)",

    # ------------------------------------------------------------------
    # Download Page  (renamed: Download -> Downloader)
    # ------------------------------------------------------------------
    "⬇  Downloader": "⬇  Downloader",
    "Tracks von Spotify-Playlist via Zotify herunterladen":
        "Download tracks from Spotify playlist via Zotify",
    "Playlist URL:": "Playlist URL:",
    "Downloading...": "Downloading...",
    "Spotify Playlist": "Spotify playlist",
    "Heruntergeladene Dateien": "Downloaded files",
    "Heruntergeladene Dateien anzeigen": "Show downloaded files",
    "Heruntergeladene Dateien ausblenden": "Hide downloaded files",
    "Match": "Match",
    "Score": "Score",
    "Fertig: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt":
        "Done: {downloaded} downloaded, {matched} matched, {removed} removed from playlist",
    "Abgebrochen: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt":
        "Aborted: {downloaded} downloaded, {matched} matched, {removed} removed from playlist",

    # ------------------------------------------------------------------
    # Finder Page  (renamed: Finder -> Extended Finder)
    # ------------------------------------------------------------------
    "\U0001f50d  Extended Finder": "\U0001f50d  Extended Finder",
    "Sucht längere Versionen auf Spotify, SoundCloud, Beatport, Bandcamp, Hardtunes, Blackreaper, Hypeddit":
        "Searches for longer versions on Spotify, SoundCloud, Beatport, Bandcamp, Hardtunes, Blackreaper, Hypeddit",
    "Skip-Liste anzeigen": "Show skip list",
    "Listen anzeigen ▾": "Show lists ▾",
    "Reset Skip-Liste": "Reset skip list",
    # Listen-Klick auf der Finder-Seite (finder_page.py, 01.12.2026)
    "Fund-Liste": "Found list",
    "Skip- & Fund-Liste": "Skip & found list",
    "Auf der Skip-Liste – klicken zum Entfernen": "On the skip list – click to remove",
    "Auf der Fund-Liste – klicken zum Entfernen": "On the found list – click to remove",
    "Von der Skip-Liste entfernen": "Remove from the skip list",
    "Von der Fund-Liste entfernen": "Remove from the found list",
    "{track}: von der {list} entfernt — wird beim nächsten Lauf wieder gesucht.":
        "{track}: removed from the {list} — will be searched again on the next run.",
    "{track}: von der {list} entfernt — wirkt ab dem nächsten Lauf (der laufende Lauf bleibt unverändert), dann wird der Track wieder gesucht.":
        "{track}: removed from the {list} — takes effect from the next run (the current run is unaffected), which will search for the track again.",
    "{track}: stand nicht (mehr) auf der {list}.": "{track}: was no longer on the {list}.",
    "{track}: konnte nicht von der {list} entfernt werden: {msg}":
        "{track}: could not be removed from the {list}: {msg}",
    # Listen-Viewer (skip_list_dialog.py): Skip- und Fund-Liste
    "Skip-Liste": "Skip list",
    "Skip-Liste (ohne Ersatz)": "Skip list (no replacement)",
    "Fund-Liste (bereits gemeldet)": "Found list (already reported)",
    "Aus Skip-Liste entfernen": "Remove from skip list",
    "Aus Liste entfernen": "Remove from list",
    "Neu laden": "Reload",
    "Schließen": "Close",
    "Skip-Liste ist leer.": "Skip list is empty.",
    "Liste ist leer.": "List is empty.",
    "Lade {count} Tracks...": "Loading {count} tracks...",
    "{count} Tracks in der Skip-Liste": "{count} tracks in the skip list",
    "{count} Tracks in der Liste": "{count} tracks in the list",
    "Fehler beim Laden: {msg}": "Error while loading: {msg}",
    "(nicht verfügbar)": "(not available)",
    "Gesucht mit: {sources}": "Searched with: {sources}",
    "Gesucht mit: allen Quellen (älterer Eintrag)": "Searched with: all sources (older entry)",
    "Zuletzt ohne Ersatz: {date}": "Last without replacement: {date}",
    "Wird im nächsten Lauf neu gesucht (ältere Suchlogik)":
        "Searched again in the next run (older search logic)",
    "Übersprungen: {count}": "Skipped: {count}",
    "Übersprungen: {count} · Funde: {found}": "Skipped: {count} · Found: {found}",
    "Skip-Liste zurückgesetzt.": "Skip list reset.",
    "Skip-Liste konnte nicht aktualisiert werden: {err}": "Could not update the skip list: {err}",
    "Gefundene Upgrades (found_upgrades.txt)": "Found upgrades (found_upgrades.txt)",
    "Gefundene Upgrades anzeigen": "Show found upgrades",
    "Gefundene Upgrades ausblenden": "Hide found upgrades",
    "Abgebrochen: {found}/{total} Upgrades gefunden":
        "Aborted: {found}/{total} upgrades found",
    "Fertig: {found}/{total} Upgrades gefunden":
        "Done: {found}/{total} upgrades found",

    # ------------------------------------------------------------------
    # Settings Page
    # ------------------------------------------------------------------
    "⚙  Einstellungen": "⚙  Settings",
    "Konfiguration wird gespeichert in {path}":
        "Configuration is saved in {path}",
    "Pfade": "Paths",
    "Neue Tracks Verzeichnis:": "New tracks directory:",
    "Library-Verzeichnis:": "Library directory:",
    "Handy Lokal Speicher:": "Phone local storage:",
    "Spotify API": "Spotify API",
    "Client ID:": "Client ID:",
    "Client Secret:": "Client Secret:",
    "Redirect URI:": "Redirect URI:",
    "Extended Finder": "Extended Finder",
    "Max Threads:": "Max threads:",
    "Spotify durchsuchen (längere Version desselben Tracks, zuerst)":
        "Search Spotify (longer version of the same track, first)",
    "SoundCloud durchsuchen": "Search SoundCloud",
    "Hypeddit durchsuchen": "Search Hypeddit",
    "Beatport durchsuchen": "Search Beatport",
    "Beatport-Username oder E-Mail": "Beatport username or email",
    "dein beatport.com Passwort": "your beatport.com password",
    "Beatport Login:": "Beatport login:",
    "Beatport Passwort:": "Beatport password:",
    "Bandcamp durchsuchen": "Search Bandcamp",
    "Hardtunes durchsuchen": "Search Hardtunes",
    "Blackreaper durchsuchen": "Search Blackreaper",
    "Track aus Playlist entfernen wenn gefunden":
        "Remove track from playlist when found",
    "Tracks ohne Ersatz merken (Skip-Liste)":
        "Remember tracks without replacement (skip list)",
    "Export": "Export",
    "Handy Lokal Speicher nutzen": "Use phone local storage",
    "Beim Export zusätzlich eine Kopie jedes Tracks in den Ordner darunter legen — gedacht für den Ordner, der aufs Handy synchronisiert wird (Spotify: Lokale Dateien). Das Cover der Kopie wird verkleinert, und liegt dort ein genreTitleNameAdder.pyw, läuft es nach dem Export. Aus: der Export kopiert nur in die Library und fasst den Ordner nie an.":
        "On export, also put a copy of every track into the folder below — meant for the folder that is synced to the phone (Spotify: Local Files). The cover of the copy is reduced, and a genreTitleNameAdder.pyw lying there runs after the export. Off: the export copies into the library only and never touches that folder.",
    " Tage": " days",
    "Artist-Stale-Schwelle:": "Artist stale threshold:",
    "Artist Watcher": "Artist Watcher",
    "So lange ohne Treffer (Downloader/Finder/Export) → einmalig Gnade "
    "(Uhr-Reset); danach noch einmal so lange → Vorschlag zum "
    "Entfolgen. Nie getroffene Artists werden nicht bewertet.":
        "This long without a hit (Downloader/Finder/Export) → one-time grace "
        "(clock reset); then this long again → suggestion to unfollow. "
        "Artists never matched are not rated.",
    "Externe Tools": "External tools",
    "ffmpeg.exe:": "ffmpeg.exe:",
    "mp3gain.exe:": "mp3gain.exe:",
    "geckodriver.exe:": "geckodriver.exe:",
    "zotify.exe:": "zotify.exe:",
    "python.exe:": "python.exe:",
    "leer = automatisch suchen": "leave empty = search automatically",
    "leer = automatisch suchen (~/.wdm Cache)":
        "leave empty = search automatically (~/.wdm cache)",
    "leer = aus PATH (klassisch)": "leave empty = from PATH (classic)",
    "leer = sys.executable (laufende Python-Instanz)":
        "leave empty = sys.executable (running Python instance)",
    "Durchsuchen…": "Browse…",
    "Suchen": "Find",
    "Auto-Detection: PATH + typische Installationsorte durchsuchen und gefundenen Pfad eintragen.":
        "Auto-detection: search PATH and typical install locations, then fill in the found path.",
    "Verzeichnis auswaehlen — {key}": "Choose directory — {key}",
    "Datei auswaehlen — {key}": "Choose file — {key}",
    "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)":
        "Executable (*.exe);;All files (*.*)",
    "Alle Dateien (*.*)": "All files (*.*)",
    "{key}: gefunden -> {path}": "{key}: found -> {path}",
    "{key}: nichts gefunden (PATH + typische Orte ohne Treffer).":
        "{key}: nothing found (PATH and typical locations had no hits).",
    "{key} gespeichert.": "{key} saved.",
    # --- Schriftgrößen (Settings) ---
    "Schriftgrößen": "Font sizes",
    "Menü / Sidebar": "Menu / sidebar",
    "Überschriften": "Headings",
    "Text allgemein": "General text",
    "Eingabefelder": "Input fields",
    "Buttons": "Buttons",
    "Tabellen": "Tables",
    "Konsole / Log": "Console / log",
    "Statuszeilen": "Status lines",

    # ------------------------------------------------------------------
    # LogPanel
    # ------------------------------------------------------------------
    "Log": "Log",
    "Filter...": "Filter...",
    "Nach Modul filtern": "Filter by module",
    "Nach Track filtern": "Filter by track",
    "↓ Ende": "↓ End",
    "Zum Ende der Konsole scrollen": "Scroll to end of console",
    "Clear": "Clear",
    "Log exportieren": "Export log",

    # ------------------------------------------------------------------
    # PlaylistTable
    # ------------------------------------------------------------------
    "Titel": "Title",
    "Artist": "Artist",
    "Remixer": "Remixer",
    "Länge": "Length",

    # ------------------------------------------------------------------
    # Bootstrap / Tool Installer
    # ------------------------------------------------------------------
    "Tool-Bootstrap: pruefe ffmpeg, mp3gain, zotify, geckodriver …":
        "Tool bootstrap: checking ffmpeg, mp3gain, zotify, geckodriver …",
    "Tool-Bootstrap Fehler: {msg}": "Tool bootstrap error: {msg}",
    "Lade: {url}": "Downloading: {url}",
    "  -> {kb} KB heruntergeladen": "  -> {kb} KB downloaded",
    "  WARNUNG: '{exe}' nicht im ZIP gefunden":
        "  WARNING: '{exe}' not found in ZIP",
    "  Entpackt: {path}": "  Extracted: {path}",
    "  Config-Eintrag '{key}' gesetzt -> {path}":
        "  Config entry '{key}' set -> {path}",
    "ffmpeg fehlt — installiere automatisch …":
        "ffmpeg missing — installing automatically …",
    "ffmpeg-Install fehlgeschlagen: {err}":
        "ffmpeg install failed: {err}",
    "geckodriver fehlt — installiere automatisch …":
        "geckodriver missing — installing automatically …",
    "geckodriver-Install fehlgeschlagen: {err}":
        "geckodriver install failed: {err}",
    "mp3gain fehlt — installiere automatisch …":
        "mp3gain missing — installing automatically …",
    "mp3gain-Install fehlgeschlagen: {err}":
        "mp3gain install failed: {err}",
    "Hinweis: Auto-Install fehlgeschlagen. Lade mp3gain manuell von https://mp3gain.sourceforge.net/ und setze den Pfad in den Settings.":
        "Note: auto-install failed. Download mp3gain manually from https://mp3gain.sourceforge.net/ and set the path in the settings.",
    "Hinweis: Lade mp3gain manuell von https://mp3gain.sourceforge.net/ und setze den Pfad in den Settings.":
        "Note: download mp3gain manually from https://mp3gain.sourceforge.net/ and set the path in the settings.",
    "zotify fehlt — installiere via pip aus {url} …":
        "zotify missing — installing via pip from {url} …",
    "zotify-Install: pip-Timeout (10 Minuten) — Abbruch":
        "zotify install: pip timeout (10 minutes) — aborted",
    "zotify-Install: pip nicht aufrufbar: {err}":
        "zotify install: pip not callable: {err}",
    "  pip: {line}": "  pip: {line}",
    "zotify-Install: pip-Exit != 0 — Abbruch":
        "zotify install: pip exit != 0 — aborted",
    "  pip-Install erfolgreich, ermittle zotify-Pfad …":
        "  pip install ok, determining zotify path …",
    "  zotify gefunden: {path}": "  zotify found: {path}",
    "zotify-Install lief durch, aber Executable nicht auffindbar. Pruefe %APPDATA%\\Python\\Scripts oder setze den Pfad manuell.":
        "zotify install completed but executable not found. Check %APPDATA%\\Python\\Scripts or set the path manually.",
    "OK": "OK",
    "FEHLT": "MISSING",

    # ------------------------------------------------------------------
    # GenreDetector core
    # ------------------------------------------------------------------
    "Abgebrochen.": "Aborted.",
    "  Warnung: Format {ext} nicht unterstuetzt für Tag-Schreiben":
        "  Warning: format {ext} not supported for tag writing",
    "  Warnung: Genre-Tag konnte nicht geschrieben werden: {err}":
        "  Warning: could not write genre tag: {err}",
    "  Warnung: Artist-Tag konnte nicht geschrieben werden: {err}":
        "  Warning: could not write artist tag: {err}",

    # ------------------------------------------------------------------
    # CoverArtFetcher core
    # ------------------------------------------------------------------
    "Scanne {dir} (rekursiv)...": "Scanning {dir} (recursive)...",
    "Keine Audio-Dateien gefunden.": "No audio files found.",
    "{count} Audio-Dateien gefunden": "{count} audio files found",
    "Keine verarbeitbaren Dateien uebrig.": "No processable files left.",
    "  {ok} OK, {corrupt} korrupt, {bad} falsch, {missing} fehlend":
        "  {ok} OK, {corrupt} corrupt, {bad} wrong, {missing} missing",
    "Repariere {count} korrupte Cover...":
        "Repairing {count} corrupt covers...",
    "  {repaired}/{count} repariert": "  {repaired}/{count} repaired",
    "Nichts weiter zu tun (Cover Art)!": "Nothing more to do (cover art)!",
    "{count} brauchen Spotify-Suche...":
        "{count} need Spotify search...",
    "Konvertiere {count} MP3s von ID3v2.4 nach v2.3...":
        "Converting {count} MP3s from ID3v2.4 to v2.3...",
    "WARNUNG: ffmpeg nicht gefunden! {count} Dateien werden übersprungen.":
        "WARNING: ffmpeg not found! {count} files will be skipped.",
    "Konvertiere {count} WAV/FLAC/AIFF-Dateien zu MP3 {bitrate}...":
        "Converting {count} WAV/FLAC/AIFF files to MP3 {bitrate}...",
    "  {name} -> MP3": "  {name} -> MP3",
    "  FEHLER: {name}": "  ERROR: {name}",
    "  FEHLER: {name}: {err}": "  ERROR: {name}: {err}",
    "{prefix} [{reason}] {filename}": "{prefix} [{reason}] {filename}",
    "FALSCHES COVER": "WRONG COVER",
    "KORRUPTES COVER": "CORRUPT COVER",
    "KEIN COVER": "NO COVER",
    "{prefix} SKIP (nicht parsebar): {filename}":
        "{prefix} SKIP (not parseable): {filename}",
    "    -> NICHT GEFUNDEN": "    -> NOT FOUND",
    "    -> Match: {sp}": "    -> Match: {sp}",
    "    -> Kein Cover verfügbar": "    -> No cover available",
    "    -> Download-Fehler: {err}": "    -> Download error: {err}",
    "    -> Cover eingebettet! ({kb} KB)": "    -> Cover embedded! ({kb} KB)",
    "    -> Embed-Fehler: {err}": "    -> Embed error: {err}",
    "Fertig! Eingebettet: {found}, Nicht gefunden: {not_found}, Fehler: {errors}":
        "Done! Embedded: {found}, not found: {not_found}, errors: {errors}",

    # ------------------------------------------------------------------
    # Downloader core
    # ------------------------------------------------------------------
    "Lade Playlist-Tracks von Spotify...":
        "Loading playlist tracks from Spotify...",
    "{count} Tracks in Playlist.": "{count} tracks in playlist.",
    "playlist_cb Fehler (ignoriert): {err}":
        "playlist_cb error (ignored): {err}",
    "phase_cb Fehler (ignoriert): {err}":
        "phase_cb error (ignored): {err}",
    "Playlist ist leer — nichts zu tun.": "Playlist is empty — nothing to do.",
    "Starte Zotify Download...": "Starting Zotify download...",
    "{count} neue Datei(en) heruntergeladen. Matche gegen Playlist...":
        "{count} new file(s) downloaded. Matching against playlist...",
    "  [Match {score}] {fname} -> {artist} - {title}":
        "  [Match {score}] {fname} -> {artist} - {title}",
    "  [Kein Match {score}] {fname}": "  [No match {score}] {fname}",
    "Keine neuen Dateien heruntergeladen.":
        "No new files downloaded.",
    "Zotify meldete '{name}' als geladen, die Datei fehlt aber in music_dir — übersprungen.":
        "Zotify reported '{name}' as downloaded, but the file is missing in music_dir — skipped.",
    "{count} Datei(en) während des Runs extern in den Musik-Ordner gelegt — bleiben unangetastet und zählen nicht als Download.":
        "{count} file(s) appeared in the music folder from elsewhere during the run — left untouched, not counted as downloads.",
    "{count} nicht zugeordnete neue Datei(en) im Musik-Ordner — bei Abbruch können sie auch aus dem gestoppten Zotify-Download stammen. Bleiben unangetastet.":
        "{count} unattributed new file(s) in the music folder — after a cancel they may also come from the stopped Zotify download. Left untouched.",
    "Zotify-Config konnte nicht geschrieben werden: {err}":
        "Zotify config could not be written: {err}",
    "zotify gepatcht (Workaround für Issue #226): {path}":
        "zotify patched (workaround for issue #226): {path}",
    "zotify-Patch fehlgeschlagen ({path}): {err}":
        "zotify patch failed ({path}): {err}",
    "zotify-Patch fehlgeschlagen (ignoriert): {err}":
        "zotify patch failed (ignored): {err}",
    "zotify-Jitter-Patch fehlgeschlagen (ignoriert): {err}":
        "zotify jitter patch failed (ignored): {err}",
    "zotify Bulk-Wait-Jitter-Patch fehlgeschlagen ({path}): {err}":
        "zotify bulk-wait jitter patch failed ({path}): {err}",
    "zotify Pro-Track-Zufallspause aktiviert (Basis + {a}-{b}s): {path}":
        "zotify per-track random pause enabled (base + {a}-{b}s): {path}",
    "Download abgebrochen.": "Download aborted.",
    "Zotify Versuch {attempt}/{max}...":
        "Zotify attempt {attempt}/{max}...",
    "[Zotify] Alle Tracks durch — beende Subprocess statt ~70s BULK_WAIT_TIME abzuwarten (3s Grace für Archive-Update).":
        "[Zotify] All tracks done — terminating subprocess instead of waiting ~70s BULK_WAIT_TIME (3s grace for archive update).",
    "[Zotify] {line}": "[Zotify] {line}",
    "Alle Downloads abgeschlossen.": "All downloads completed.",
    "Spotify-Rate-Limit — zotify hat nichts geladen (HTTP 429, oder der Audio-Schlüssel wurde verweigert). Bitte später (Minuten bis Stunde) erneut versuchen.":
        "Spotify rate limit — zotify downloaded nothing (HTTP 429, or the audio key was refused). Please try again later (minutes to an hour).",
    "Die zotify-Zugangsdaten stammen von einem Login mit eigener Client-ID. Solche Zugangsdaten lehnt Spotify für Downloads seit August 2026 ab. Schlägt der Download fehl: {path} löschen und den Download neu starten — MusicAutomate meldet zotify dann ohne eigene Client-ID an.":
        "The zotify credentials come from a login made with an own client ID. Spotify has rejected such credentials for downloads since August 2026. If the download fails: delete {path} and start the download again — MusicAutomate then logs zotify in without an own client ID.",
    "Spotify-Rate-Limit (429) — warte 30s und versuche EINMAL erneut...":
        "Spotify rate limit (429) — waiting 30s and retrying ONCE...",
    "Zotify ist vor dem ersten Download abgestürzt — Abbruch (kein Retry weil Bug/Config-Fehler vermutet).":
        "Zotify crashed before the first download — aborting (no retry, suspected bug or config error).",
    "Zotify nach {max} Versuchen nicht erfolgreich — Abbruch.":
        "Zotify failed after {max} attempts — aborting.",
    "Zotify-Fehler — Neustart in 10 Sekunden...":
        "Zotify error — restarting in 10 seconds...",
    "Umbenannt: {old} -> {new}": "Renamed: {old} -> {new}",
    "mutagen nicht verfügbar — Tag-Fix übersprungen.":
        "mutagen not available — tag fix skipped.",
    "Tag korrigiert: {file} — Title: {old} -> {new}":
        "Tag corrected: {file} — Title: {old} -> {new}",
    "Tag-Update fehlgeschlagen für {file}: {err}":
        "Tag update failed for {file}: {err}",
    "{count} Title-Tag(s) ins Ziel-Format konvertiert.":
        "{count} title tag(s) converted to target format.",
    "{count} Track(s) aus Playlist entfernt.":
        "{count} track(s) removed from playlist.",

    # ------------------------------------------------------------------
    # Genre-Modul: Inline-Umbenennen + neue Settings-Felder
    # ------------------------------------------------------------------
    "Zeile wählen, dann Klick = umbenennen · Doppelklick oder Enter = öffnen":
        "Select row, then click = rename · double-click or Enter = open",
    "Dateiname darf nicht leer sein.": "Filename cannot be empty.",
    "Ungültiger Dateiname: {name}": "Invalid filename: {name}",
    "Datei existiert bereits: {name}": "File already exists: {name}",
    "Umbenennen fehlgeschlagen: {name} ({err})":
        "Rename failed: {name} ({err})",
    "Dateiname bereinigt: {old} -> {new}":
        "Filename cleaned up: {old} -> {new}",
    # Fassung hinter zweitem " - " in Klammern (library_index.bracket_version_tail,
    # Downloader + Genre-Modul, 02.12.2026): Zielname gibt es schon
    "Nicht umbenannt, Zielname existiert schon: {old} -> {new}":
        "Not renamed, target name already exists: {old} -> {new}",
    "Schreibweise wie eingegeben: {name} — ein späterer Genre-Scan setzt die Angabe wieder in Klammern.":
        "Spelling kept as typed: {name} — a later genre scan puts the label back into brackets.",
    "Titel-Tag bereinigt: {old} -> {new}":
        "Title tag cleaned up: {old} -> {new}",
    "Feature aus Titel-Tag entfernt: {old} -> {new}":
        "Removed feature from title tag: {old} -> {new}",
    "Zotify-Pause aktualisiert: {sec}s": "Zotify wait time updated: {sec}s",
    "Spotify Downloader": "Spotify Downloader",
    "Genre-Erkennung": "Genre Detection",
    "Max parallele Browser:": "Max parallel browsers:",
    "Wie viele Firefox-Instanzen gleichzeitig suchen dürfen (Selenium).":
        "How many Firefox instances may search at once (Selenium).",
    "Basis-Pause pro Track:": "Base pause per track:",
    "Basis-Pause nach jedem Zotify-Track. Pro Track werden zufällig {low}–{high} s addiert (Rate-Limit-Schutz, unauffälligeres Wartemuster).":
        "Base pause after each Zotify track. A random {low}–{high} s is added per track (rate-limit protection, less detectable wait pattern).",

    # ------------------------------------------------------------------
    # Vorbestehende Luecken: Spotify/Zotify-Login + Zotify-Archiv
    # ------------------------------------------------------------------
    "Es öffnet sich gleich dein Browser für den Spotify-Login.":
        "Your browser will open shortly for the Spotify login.",
    "Login erkannt — schließe Zotify-Vorgang ab.":
        "Login detected — finishing the Zotify process.",
    "Öffne Spotify-Login im Browser...":
        "Opening Spotify login in the browser...",
    "Falls sich nichts öffnet, diesen Link manuell aufrufen:":
        "If nothing opens, open this link manually:",
    "Spotify-Erstlogin nötig — Browser öffnet sich...":
        "Initial Spotify login required — browser is opening...",
    "Spotify-Login erfolgreich — bereit zum Download.":
        "Spotify login successful — ready to download.",
    "Login nicht abgeschlossen — beim Download erneut versuchen.":
        "Login not completed — try again when downloading.",
    "Login-Fehler: {msg}": "Login error: {msg}",
    "FEHLER beim Erstlogin: {msg}": "ERROR during initial login: {msg}",
    "Login wird abgebrochen...": "Cancelling login...",
    "Duplikat-Check Fehler: {msg}": "Duplicate check error: {msg}",
    # --- Audit-Fix: bisher fehlende EN-Mappings (Cover-/Genre-Page, Zotify) ---
    "{count} Dateien gefunden": "{count} files found",
    " · {n} vorbelegt": " · {n} unverified",
    "Keine Dateien im Verzeichnis": "No files in directory",
    "vorhanden": "present",
    "✔ Cover vorhanden": "✔ Cover present",
    "✘ Kein Cover": "✘ No cover",
    "'Start' sucht auf Spotify": "'Start' searches Spotify",
    "[Zotify-Login] {line}": "[Zotify login] {line}",
    "Zotify-Login Timeout (5 Min) — abgebrochen.": "Zotify login timeout (5 min) — aborted.",
    "Zotify-Archiv-Sanitize fehlgeschlagen (ignoriert): {err}":
        "Zotify archive sanitize failed (ignored): {err}",
    " s": " s",
    # --- Audit-Fix: neue Meldungen aus den Fixes ---
    "Ungültige Playlist-URL — erwarte open.spotify.com/playlist/... oder spotify:playlist:...":
        "Invalid playlist URL — expected open.spotify.com/playlist/... or spotify:playlist:...",
    "Download abgebrochen — Playlist nicht verändert.": "Download cancelled — playlist left unchanged.",
    "{prefix} Ausgefallen: {failed} — die Suche gilt trotzdem als vollständig: {proof} führt den Track, dort ist er nicht länger.":
        "{prefix} Failed: {failed} — the search still counts as complete: {proof} has the track, and it is not longer there.",
    "{prefix} Suche unvollständig (Shop-Fehler) — Track NICHT in Skip-Liste, nächster Lauf versucht erneut.":
        "{prefix} Search incomplete (shop error) — track NOT skip-listed, next run retries.",
    "{prefix} Track nicht durchsuchbar (Titel oder Artist ohne suchbare Wörter) — keine Shop-Suche, Track NICHT in Skip-Liste.":
        "{prefix} Track not searchable (title or artist without searchable words) — no shop search, track NOT skip-listed.",
    "Angaben zur Artist-Aktivität unvollständig (geteilte Ablage im Musikordner nicht erreichbar oder eigene Aktivitätsdatei unlesbar) — in diesem Lauf keine Stale-Hinweise und Entfolgen-Vorschläge.":
        "Artist activity data incomplete (shared store in the music folder not reachable or own activity file unreadable) — no stale hints or unfollow suggestions in this run.",
    "{filename}: Zielordner-Fehler: {err}": "{filename}: target folder error: {err}",
    "Zotify-Config angelegt: {path}": "Zotify config created: {path}",
    "Beschädigte Zotify-Archivdatei repariert (ungültiges UTF-8): {path}":
        "Repaired corrupted Zotify archive file (invalid UTF-8): {path}",
    "Zotify-Archivdatei übersprungen ({path}): {err}":
        "Skipped Zotify archive file ({path}): {err}",

    # ------------------------------------------------------------------
    # ExtendedFinder core
    # ------------------------------------------------------------------
    "Beatport: keine Account-Daten in den Settings — Beatport wird übersprungen.":
        "Beatport: no account credentials in settings — Beatport will be skipped.",
    "STOP: {n} Selenium-Driver gekillt": "STOP: {n} Selenium drivers killed",
    "Fehler beim Zurücksetzen der Skip-Liste: {err}":
        "Error resetting skip list: {err}",
    "Slot-Reset Fehler (ignoriert): {err}":
        "Slot-reset error (ignored): {err}",
    "Lade Playlist...": "Loading playlist...",
    "Lade Dateien...": "Loading files...",
    "{count} Tracks geladen": "{count} tracks loaded",
    "Bereits bekannte Tracks ohne Ersatz: {count}":
        "Already-known tracks without replacement: {count}",
    "{n} Tracks der Playlist stehen aus einer älteren Suchlogik auf der Skip-Liste und werden in diesem Lauf neu gesucht.":
        "{n} tracks of the playlist are on the skip list from an older search logic and are searched again in this run.",
    "Starte Verarbeitung mit {n} Threads...":
        "Starting processing with {n} threads...",
    "THREAD EXCEPTION: {err}": "THREAD EXCEPTION: {err}",
    "Abgebrochen — {n} Tracks nicht abgeschlossen":
        "Aborted — {n} tracks not completed",
    "ABGEBROCHEN — {found} Upgrades gefunden, {skipped} übersprungen, {not_found} ohne Ersatz, {errors} Fehler (von {total} Tracks)":
        "ABORTED — {found} upgrades found, {skipped} skipped, {not_found} without replacement, {errors} errors (of {total} tracks)",
    "FERTIG — {found} Upgrades gefunden, {skipped} übersprungen, {not_found} ohne Ersatz, {errors} Fehler (von {total} Tracks)":
        "DONE — {found} upgrades found, {skipped} skipped, {not_found} without replacement, {errors} errors (of {total} tracks)",
    "CLEANUP: {n} Selenium-Driver gekillt":
        "CLEANUP: {n} Selenium drivers killed",
    "Spotify Track entfernt: {id}": "Spotify track removed: {id}",
    "Playlist-Entfernung für {label} fehlgeschlagen (bleibt in der Playlist, Library: {file}): {err}":
        "Playlist removal of {label} failed (stays in the playlist, library: {file}): {err}",
    "{prefix} Übersprungen (bereits als Fund gemeldet)": "{prefix} Skipped (already reported as a find)",
    "{prefix} Übersprungen (steht mehrfach in der Playlist — in diesem Lauf schon gesucht)":
        "{prefix} Skipped (listed more than once in the playlist — already searched in this run)",
    "{prefix} Suche unvollständig (Beatport ohne Zugangsdaten) — Track NICHT in Skip-Liste, nächster Lauf versucht erneut.":
        "{prefix} Search incomplete (Beatport without credentials) — track NOT put on the skip list, the next run retries.",
    "{prefix} Auf der Skip-Liste, aber noch nicht gesucht mit: {sources} — wird erneut gesucht.":
        "{prefix} On the skip list, but not yet searched with: {sources} — searching again.",
    "{prefix} Auf der Skip-Liste aus einer älteren Suchlogik — wird neu gesucht.":
        "{prefix} On the skip list from an older search logic — searching again.",
    "{prefix} Auf der Skip-Liste, aber kurz nach dem Erscheinen ({release}) gesucht (zuletzt {date}) — wird erneut gesucht.":
        "{prefix} On the skip list, but searched shortly after its release ({release}) (last search {date}) — searching again.",
    "{prefix} Spotify: längere Fassung {id} wurde schon als Fund gemeldet — wird nicht wieder eingefügt.":
        "{prefix} Spotify: longer version {id} was already reported as a find — not adding it back.",
    "{prefix} Übersprungen (keine Quelle aktiv) — Track NICHT in Skip-Liste.":
        "{prefix} Skipped (no source enabled) — track NOT put on the skip list.",
    "{prefix} Fund gemeldet, aber der Track blieb in der Playlist — nicht als Fund vermerkt, nächster Lauf versucht erneut.":
        "{prefix} Find reported, but the track stayed in the playlist — not recorded as a find, the next run retries.",
    "{prefix} Spotify-Extended steht in der Playlist, das Original konnte aber nicht entfernt werden — keine weitere Suche, nächster Lauf versucht erneut.":
        "{prefix} The Spotify extended is in the playlist, but the original could not be removed — no further search, the next run retries.",
    "  [Playlist] {label} entfernt — bereits in Library: {file}":
        "  [Playlist] {label} removed — already in library: {file}",
    "  [Playlist] {label} entfernt — längere Version bereits in Library: {file}":
        "  [Playlist] {label} removed — longer version already in library: {file}",
    "  [Playlist] {label} entfernt — bereits im Download-Ordner: {file}":
        "  [Playlist] {label} removed — already in download folder: {file}",
    "  [Playlist] {label} entfernt — längere Version bereits im Download-Ordner: {file}":
        "  [Playlist] {label} removed — longer version already in download folder: {file}",
    "Konnte Track nicht entfernen: {err}":
        "Could not remove track: {err}",
    "{prefix} Übersprungen (bereits ohne Ersatz)":
        "{prefix} Skipped (already without replacement)",
    "{prefix} Track: {artist} - {name}":
        "{prefix} Track: {artist} - {name}",
    "{prefix} STEP: Spotify": "{prefix} STEP: Spotify",
    "{prefix} STEP: SoundCloud": "{prefix} STEP: SoundCloud",
    "{prefix} STEP: Hypeddit": "{prefix} STEP: Hypeddit",
    "{prefix} STEP: Beatport": "{prefix} STEP: Beatport",
    "{prefix} STEP: Bandcamp": "{prefix} STEP: Bandcamp",
    "{prefix} STEP: Hardtunes": "{prefix} STEP: Hardtunes",
    "{prefix} STEP: Blackreaper": "{prefix} STEP: Blackreaper",
    "{prefix} Tracker-Update fehlgeschlagen: {err}":
        "{prefix} Tracker update failed: {err}",
    "{prefix} Kein Ersatz gefunden.": "{prefix} No replacement found.",
    "{prefix} Kein Ersatz gefunden — Track hat keine Spotify-ID, wird NICHT in Skip-Liste persistiert.":
        "{prefix} No replacement found — track has no Spotify ID, will NOT be persisted in skip list.",
    "{prefix} \U0001f7e1 Treffer gefunden, aber NICHT länger als das Original ({orig}s) — kein Upgrade: {detail}":
        "{prefix} \U0001f7e1 Match found, but NOT longer than the original ({orig}s) — no upgrade: {detail}",
    "{prefix} EXCEPTION: {err}": "{prefix} EXCEPTION: {err}",
    "Spotify: Extended-Mix ist bereits in der Playlist":
        "Spotify: extended mix is already in the playlist",
    "Spotify: Extended-Mix an Position {pos} eingefügt":
        "Spotify: inserted extended mix at position {pos}",
    "Spotify: Extended-Mix ans Playlist-Ende angehängt (alte Position nicht gefunden)":
        "Spotify: appended extended mix to end of playlist (old position not found)",
    "Spotify: Original aus Playlist entfernt":
        "Spotify: removed original from playlist",
    "Spotify: Playlist-Tausch fehlgeschlagen: {err}":
        "Spotify: playlist swap failed: {err}",

    # ------------------------------------------------------------------
    # Exporter core
    # ------------------------------------------------------------------
    "{filename} -> Kein Genre erkannt":
        "{filename} -> no genre detected",
    "Skip: {filename} (bleibt in Quelle, Library unverändert)":
        "Skip: {filename} (kept in source, library unchanged)",
    "Überschrieben: {filename} -> {genre}/":
        "Overwritten: {filename} -> {genre}/",
    "Kopiert: {filename} -> {genre}/":
        "Copied: {filename} -> {genre}/",
    "{filename}: Kopierfehler: {err}":
        "{filename}: copy error: {err}",
    "{filename}: Dump-Fehler: {err}":
        "{filename}: dump error: {err}",
    "{filename}: Loeschfehler: {err}":
        "{filename}: delete error: {err}",
    "Tags aus Dateiname: {name} -> Artist {artist!r}, Titel {title!r}":
        "Tags from filename: {name} -> artist {artist!r}, title {title!r}",
    "  Warnung: Tags aus Dateiname fehlgeschlagen ({name}): {err}":
        "  Warning: writing tags from filename failed ({name}): {err}",
    "Tags aus Dateiname aktualisiert: {name}":
        "Tags updated from filename: {name}",
    "Tags aus Dateiname fehlgeschlagen: {name}":
        "Writing tags from filename failed: {name}",
    "Umbenennung läuft noch — bitte kurz warten: {name}":
        "Rename still in progress — please wait: {name}",
    "Scan nicht gestartet — eine Umbenennung läuft noch. Bitte kurz warten.":
        "Scan not started — a rename is still in progress. Please wait a moment.",
    # Badge-Labels (beatport_widgets.*_BADGES, laufen durch classify_badge -> t())
    "vorhanden": "present",
    "Vorbelegt": "Unverified",
    "fehlt": "missing",
    "Manual": "Manual",
    "Vorhanden": "Exists",
    "Fehlt": "Missing",
    "Neu": "New",
    "Konflikt": "Conflict",
    "Cover OK": "Cover OK",
    "Eingebettet": "Embedded",
    "Kein Cover": "No cover",
    "Nicht gefunden": "Not found",
    "Ausstehend": "Pending",
    "Analysiert": "Analysed",
    "Unverändert": "Unchanged",
    "Match": "Match",
    "Kein Match": "No match",
    "Länger": "Longer",
    "In Library": "In library",
    "Neue Tracks": "New Tracks",
    "Kein Ersatz": "No replacement",
    "Geladen": "Loaded",
    # Lauf-Zustand der Playlist-Kacheln (track_state-Badges, 09.10.2026)
    "Upgrade": "Upgrade",
    "Nicht verfügbar": "Unavailable",
    "Beschädigt": "Corrupt",
    "Unvollständig": "Incomplete",
    "Entfernt": "Removed",
    "Übersprungen": "Skipped",
    "Fehler": "Error",
    # Beatport-Bausteine (Hero-Kennzahl, Player-Leiste, Eyebrows)
    "Fertig": "Done",
    "Gestoppt": "Stopped",
    "Läuft": "Running",
    "Bereit": "Ready",
    "Kein Lauf aktiv": "No run active",
    "Lauf stoppen": "Stop run",
    "Verarbeitung": "Processing",
    "System": "System",
    "Spotify": "Spotify",
    # Einstellungen > Darstellung (Beatport-Redesign, Farbverlaeufe)
    "Darstellung": "Appearance",
    "Farbverläufe:": "Gradients:",
    "Kräftig": "Bold",
    "Dezent": "Subtle",
    "Aus (flach)": "Off (flat)",
    "Grün-Verläufe auf Start-Button, Seitenkopf, aktiver Navigation, Tabellen-Header, Progressbar und Checkboxen.":
        "Green gradients on the start button, page header, active navigation, table headers, progress bar and checkboxes.",
    # Modul-Reihenfolge: Module in der Navigation ziehen (30.11.2026; die
    # Liste in den Einstellungen vom 12.11.2026 ist entfernt)
    "Modul-Reihenfolge gespeichert: {order}": "Module order saved: {order}",
    "Modul-Reihenfolge konnte nicht gespeichert werden: {err}": "Could not save the module order: {err}",
    "  Warnung: Tags nach Konvertierung nicht nachgezogen ({name}): {err}":
        "  Warning: could not re-apply tags after conversion ({name}): {err}",
    "Ungültiger Artist (enthält ' - '): {artist}":
        "Invalid artist (contains ' - '): {artist}",
    "{filename} -> Artist/Titel-Tag passt nicht zum Dateinamen (erst Genre-Scan ausführen)":
        "{filename} -> artist/title tag does not match the filename (run the genre scan first)",
    "Export fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {dumped} gedumpt, {deleted} gelöscht":
        "Export done: {copied} new, {overwritten} overwritten, {skipped} skipped, {dumped} dumped, {deleted} deleted",
    "Export fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {deleted} gelöscht":
        "Export done: {copied} new, {overwritten} overwritten, {skipped} skipped, {deleted} deleted",
    "  {n} Cover für Android Auto verkleinert (≤{px}px).":
        "  {n} covers shrunk for Android Auto (≤{px}px).",
    "Pillow nicht installiert — Cover-Reduktion uebersprungen (pip install pillow)":
        "Pillow not installed — cover reduction skipped (pip install pillow)",
    "Cover-Reduktion fehlgeschlagen ({name}): {err}":
        "Cover reduction failed ({name}): {err}",
    "  FEHLER: {err}": "  ERROR: {err}",
    "genreTitleNameAdder.pyw nicht gefunden: {path}":
        "genreTitleNameAdder.pyw not found: {path}",
    "Starte genreTitleNameAdder.pyw in {dir} ...":
        "Starting genreTitleNameAdder.pyw in {dir} ...",
    "  genreTitleNameAdder: {n} Dateien im Dump — kann auf dem Netzlaufwerk dauern.":
        "  genreTitleNameAdder: {n} files in dump — may take a while on the network drive.",
    "  genreTitleNameAdder: {n} verarbeitet...":
        "  genreTitleNameAdder: {n} processed...",
    "genreTitleNameAdder.pyw fertig.": "genreTitleNameAdder.pyw done.",
    "genreTitleNameAdder.pyw beendet mit Returncode {rc} — Output:":
        "genreTitleNameAdder.pyw exited with returncode {rc} — output:",
    "Fehler beim Ausfuehren von genreTitleNameAdder.pyw: {err}":
        "Error while running genreTitleNameAdder.pyw: {err}",
    "Duplikat-Check: {n} Dateien in der Library — lese Tags...":
        "Duplicate check: {n} files in the library — reading tags...",
    "Duplikat-Check: {done}/{total} geprüft, {dupes} Duplikate bisher...":
        "Duplicate check: {done}/{total} checked, {dupes} duplicates so far...",
    "Duplikat-Check abgebrochen.": "Duplicate check aborted.",
    "Export abgebrochen — {c} kopiert, {d} gelöscht; Rest unangetastet.":
        "Export aborted — {c} copied, {d} deleted; the rest is untouched.",
    "{filename} -> Ungültiges Genre als Pfad: {genre}":
        "{filename} -> Invalid genre as a path: {genre}",

    # ------------------------------------------------------------------
    # FollowedArtistsCheck core
    # ------------------------------------------------------------------
    "Prüfe gefolgte Spotify-Artists auf Aktivität...":
        "Checking followed Spotify artists for activity...",
    "Spotify-Client-ID nicht konfiguriert — Watcher übersprungen.":
        "Spotify client ID not configured — watcher skipped.",
    "Konnte gefolgte Artists nicht laden: {err}":
        "Could not load followed artists: {err}",
    "{count} gefolgte Artists geladen.":
        "{count} followed artists loaded.",
    "Gnade gewährt: {name} ({days} Tage ohne Treffer) — Uhr zurückgesetzt":
        "Grace granted: {name} ({days} days without a hit) — clock reset",
    "{n} Artist(s) auch nach der Gnade >= {days} Tage ohne Treffer — Vorschlag: entfolgen (Watcher-Tabelle, Rechtsklick).":
        "{n} artist(s) still without a hit for >= {days} days after their grace — suggestion: unfollow (watcher table, right-click).",
    "{n} Artist(s) neu auf Gnadenfrist.":
        "{n} artist(s) newly on grace.",
    "Kein gefolgter Artist über der Schwelle von {days} Tagen ({unrated} noch nie getroffen, nicht bewertet).":
        "No followed artist over the {days}-day threshold ({unrated} never matched, not rated).",

    # ------------------------------------------------------------------
    # MP3Gain core
    # ------------------------------------------------------------------
    "Verzeichnis nicht gefunden: {dir}":
        "Directory not found: {dir}",
    "{count} MP3-Dateien gefunden in {dir}":
        "{count} MP3 files found in {dir}",
    "mp3gain.exe nicht gefunden: {path}\nBitte in den Einstellungen den Pfad konfigurieren.":
        "mp3gain.exe not found: {path}\nPlease configure the path in the settings.",
    "{filename}: {before:.1f} dB -> {after:.1f} dB ({applied:+.1f} dB)":
        "{filename}: {before:.1f} dB -> {after:.1f} dB ({applied:+.1f} dB)",
    "{filename}: Gain {applied:+.1f} dB angewendet":
        "{filename}: gain {applied:+.1f} dB applied",
    "{filename}: Keine Änderung noetig":
        "{filename}: no change needed",
    "{filename}: FEHLER - {err}":
        "{filename}: ERROR - {err}",
    "{filename}: bereits analysiert — übersprungen":
        "{filename}: already analysed — skipped",
    "{filename}: kein APEv2-Tag am Dateiende — MP3Gain-Marker nicht geschrieben, nur lokal gemerkt":
        "{filename}: no APEv2 tag at end of file — MP3Gain marker not written, remembered locally only",
    "{filename}: MP3Gain-Marker konnte nicht in die Datei geschrieben werden ({err}) — nur lokal gemerkt":
        "{filename}: MP3Gain marker could not be written to the file ({err}) — remembered locally only",
    "result_cb Fehler (ignoriert): {err}":
        "result_cb error (ignored): {err}",
    "Unbekannter Fehler": "Unknown error",

    # ------------------------------------------------------------------
    # Bootstrap (autoinstall)
    # ------------------------------------------------------------------
    "[bootstrap] fehlendes Modul '{mod}' erkannt, installiere '{pip_name}' via pip ...":
        "[bootstrap] missing module '{mod}' detected, installing '{pip_name}' via pip ...",
    "[bootstrap] 'pip install {pip_name}' fehlgeschlagen. Bitte manuell ausfuehren:\n  {python} -m pip install {pip_name}":
        "[bootstrap] 'pip install {pip_name}' failed. Please run manually:\n  {python} -m pip install {pip_name}",

    # ------------------------------------------------------------------
    # Zotify-Config
    # ------------------------------------------------------------------
    "Zotify-Config geschrieben: {path}":
        "Zotify config written: {path}",
    "Zotify-Erstlogin: noch keine credentials.json vorhanden.":
        "Zotify first-time login: no credentials.json yet.",
    "Es oeffnet sich ein Konsolen-Fenster — dort Username + Passwort eingeben.":
        "A console window will open — enter your username and password there.",
    "Der Download laeuft direkt in dem Fenster durch.":
        "The download runs in the same window.",
    "Zotify nicht startbar: {err}":
        "Zotify cannot be started: {err}",
    "Zotify-Login abgebrochen.":
        "Zotify login aborted.",
    "credentials.json wurde nicht angelegt — Login fehlgeschlagen oder abgebrochen.":
        "credentials.json was not created — login failed or aborted.",
    "Zotify-Login erfolgreich, credentials.json angelegt.":
        "Zotify login successful, credentials.json created.",
    "Zotify-Erstlogin nur unter Windows implementiert — bitte zotify manuell starten.":
        "Zotify first-time login only implemented on Windows — please start zotify manually.",

    # ------------------------------------------------------------------
    # Download-Autofix: Integritaetspruefung + Re-Download (mp3_integrity)
    # ------------------------------------------------------------------
    "kein Audio hinter dem ID3-Tag":
        "no audio after the ID3 tag",
    "kein gültiger MPEG-Frame am Audio-Anfang":
        "no valid MPEG frame at the start of the audio",
    "Frame-Kette bricht bei {pct:.1f}% ab, danach Nullbytes ({kb} KB)":
        "frame chain breaks at {pct:.1f}%, followed by zero bytes ({kb} KB)",
    "Frame-Kette bricht bei {pct:.1f}% ab ({kb} KB Fremddaten/Rest)":
        "frame chain breaks at {pct:.1f}% ({kb} KB foreign data/remainder)",
    "Laufzeit {have:.1f}s statt erwarteter {want:.1f}s":
        "duration {have:.1f}s instead of the expected {want:.1f}s",
    "ffmpeg-Decode nicht möglich":
        "ffmpeg decode not possible",
    "letzter Frame angeschnitten":
        "last frame truncated",
    "Audio-Start um {n} Bytes versetzt":
        "audio start shifted by {n} bytes",
    "keine Referenz-Laufzeit":
        "no reference duration",
    "Info-Header nennt {want} Frames, gefunden {have}":
        "Info header declares {want} frames, found {have}",
    "kein MP3 — Prüfung übersprungen":
        "not an MP3 — check skipped",
    "Prüfung abgebrochen — {count} Datei(en) ungeprüft übernommen.":
        "Check aborted — {count} file(s) kept unchecked.",
    "Beschädigte Datei konnte nicht gelöscht werden ({fname}): {err} — bitte manuell löschen, sonst landet sie beim Export in der Library!":
        "Corrupted file could not be deleted ({fname}): {err} — please delete it manually, otherwise the export will move it into the library!",
    "{count} beschädigte(r) Download(s) konnte(n) nicht gelöscht werden und liegen noch im Musik-Ordner — bitte manuell löschen.":
        "{count} corrupted download(s) could not be deleted and are still in the music folder — please delete them manually.",
    "ffmpeg meldet {n} Dekodierfehler":
        "ffmpeg reports {n} decoding error(s)",
    "Zotify-Archiv-Bereinigung fehlgeschlagen ({path}): {err}":
        "Zotify archive cleanup failed ({path}): {err}",
    "{n} Archiv-Eintrag/-Einträge beschädigter Downloads entfernt — zotify lädt sie erneut.":
        "{n} archive entry/entries of corrupted downloads removed — zotify will download them again.",
    "  [Beschädigt] {fname} — {reason}":
        "  [Corrupted] {fname} — {reason}",
    "  [Prüfung unvollständig] {fname} — {hint}":
        "  [Check incomplete] {fname} — {hint}",
    "{count} beschädigte(r) Download(s) — erneuter Versuch {round}/{max} nach der Rate-Limit-Pause...":
        "{count} corrupted download(s) — retry {round}/{max} after the rate-limit pause...",
    "{count} beschädigte(r) Download(s) durch erneutes Laden repariert.":
        "{count} corrupted download(s) repaired by downloading again.",
    "{count} Download(s) blieben beschädigt und wurden gelöscht — die Tracks bleiben in der Playlist für den nächsten Lauf.":
        "{count} download(s) remained corrupted and were deleted — the tracks stay in the playlist for the next run.",
    "Integritätsprüfung für {fname} nicht möglich (übersprungen): {err}":
        "Integrity check for {fname} not possible (skipped): {err}",
    "Beschädigte Datei gelöscht: {fname}":
        "Corrupted file deleted: {fname}",
    "Beschädigte Datei konnte nicht gelöscht werden ({fname}): {err}":
        "Corrupted file could not be deleted ({fname}): {err}",
    "Zotify-Archiv-Bereinigung fehlgeschlagen (ignoriert): {err}":
        "Zotify archive cleanup failed (ignored): {err}",
    "Rate-Limit-Pause: warte {secs:.0f}s vor dem erneuten Download...":
        "Rate-limit pause: waiting {secs:.0f}s before downloading again...",
    # Live-Countdowns (Statuszeilen, 25.10.2026)
    "Rate-Limit-Pause: noch {left}s von {total}s":
        "Rate-limit pause: {left}s of {total}s left",
    "[Zotify] Pause: noch {left}s von {total}s":
        "[Zotify] Pause: {left}s of {total}s left",
    "[Zotify] Pause abgewartet ({total}s) — nächster Track...":
        "[Zotify] Pause over ({total}s) — next track...",
    "Spotify-Rate-Limit (429): erneuter Versuch in {left}s":
        "Spotify rate limit (429): retrying in {left}s",
    "Zotify-Fehler — Neustart in {left}s":
        "Zotify error — restarting in {left}s",
    "Scanne... (Tags sind während des Laufs gesperrt)":
        "Scanning... (tags are locked while the run is active)",
    "Tabelle ist während des Laufs gesperrt — Änderung verworfen.":
        "Table is locked while the run is active — change discarded.",
    "Spotify antwortet nicht (Zeitüberschreitung)":
        "Spotify is not responding (timeout)",
    "keine Verbindung zu Spotify (Netzwerk/DNS)":
        "no connection to Spotify (network/DNS)",
    " — {n} nach Re-Download ok":
        " — {n} OK after re-download",
    " — {n} beschädigt (gelöscht, bleiben in Playlist)":
        " — {n} corrupted (deleted, stay in playlist)",
    # Nachgezogene Altlasten (Paritaets-Check 2026-09-06: t()-Literale ohne EN)
    "Umbenennen fehlgeschlagen für {file}: {err}":
        "Rename failed for {file}: {err}",
    "Zotify-Config nachgezogen: {keys}":
        "Zotify config updated: {keys}",
    # Sofort-Verarbeitung pro Download (core/downloader.py, 2026-09-09):
    # Track wird direkt nach der DOWNLOADED-Zeile geprueft, gematcht und aus
    # der Playlist entfernt — nicht erst am Ende des Laufs.
    "  [Playlist] {artist} - {title} entfernt":
        "  [Playlist] {artist} - {title} removed",
    "Playlist-Entfernung am Ende fehlgeschlagen — {count} Track(s) bleiben in der Playlist: {err}":
        "Playlist removal at the end failed — {count} track(s) stay in the playlist: {err}",
    "Download abgebrochen — {count} Library-Duplikat(e) sind bereits aus der Playlist entfernt, weitere Playlist-Änderungen unterbleiben.":
        "Download aborted — {count} library duplicate(s) already removed from the playlist, no further playlist changes.",
    "Playlist-Entfernung für {label} fehlgeschlagen — wird am Ende erneut versucht: {err}":
        "Removing {label} from the playlist failed — will retry at the end: {err}",
    "track_removed_cb Fehler (ignoriert): {err}":
        "track_removed_cb error (ignored): {err}",
    "track_inserted_cb Fehler (ignoriert): {err}":
        "track_inserted_cb error (ignored): {err}",
    "track_state_cb Fehler (ignoriert): {err}":
        "track_state_cb error (ignored): {err}",
    "Sofort-Verarbeitung von '{name}' fehlgeschlagen — wird nach dem Zotify-Lauf nachgeholt: {err}":
        "Immediate processing of '{name}' failed — will be handled after the Zotify run: {err}",
    "Download abgebrochen — {count} vor dem Stop geladene Track(s) sind bereits aus der Playlist entfernt, weitere Playlist-Änderungen unterbleiben.":
        "Download cancelled — {count} track(s) downloaded before the stop were already removed from the playlist; no further playlist changes.",
    "Prüfung/Zuordnung von {fname} fehlgeschlagen — Datei ungeprüft übernommen: {err}":
        "Verification/matching of {fname} failed — file kept unverified: {err}",

    # ------------------------------------------------------------------
    # Spotify-Seiten: Playlist-Vorschau beim Oeffnen + Auto-Beenden
    # (gui/pages/spotify_page.py, core/spotify_playlist.py)
    # ------------------------------------------------------------------
    "Lade Spotify-Playlist...": "Loading Spotify playlist...",
    "Playlist: {count} Tracks": "Playlist: {count} tracks",
    "Playlist konnte nicht geladen werden: {msg}": "Could not load playlist: {msg}",
    "Playlist-Vorschau: {msg}": "Playlist preview: {msg}",
    "Spotify-Login nötig — Einstellungen ▸ Spotify API ▸ „Jetzt anmelden“ (oder einen Lauf starten), dann lädt die Playlist.":
        "Spotify login needed — Settings ▸ Spotify API ▸ “Sign in now” (or start a run), then the playlist loads.",
    "Spotify-Login nötig — Einstellungen ▸ Spotify API ▸ „Jetzt anmelden“ (oder „Watcher ausführen“); bis dahin Cache bzw. Tracker-Einträge.":
        "Spotify login needed — Settings ▸ Spotify API ▸ “Sign in now” (or “Run watcher”); cache or tracker entries until then.",
    "Jetzt anmelden": "Sign in now",
    "Spotify-Login:": "Spotify login:",
    "Öffnet den Spotify-Login im Browser mit Konto-Auswahl (auch zum Wechsel eines falsch autorisierten Spotify-Kontos) und erneuert das gespeicherte Token mit allen Berechtigungen der App.":
        "Opens the Spotify login in the browser with account selection (also to switch a wrongly authorized Spotify account) and renews the stored token with all permissions the app needs.",
    "angemeldet — Token mit allen Berechtigungen vorhanden": "signed in — token with all permissions present",
    "Login nötig — kein Token oder Berechtigungen fehlen (Playlist-/Watcher-Vorschau bleibt leer)":
        "Login needed — no token or permissions missing (playlist/watcher preview stays empty)",
    "Browser geöffnet — bitte bei Spotify anmelden …": "Browser opened — please sign in to Spotify …",
    "Spotify-Login erneuert: {user}": "Spotify login renewed: {user}",
    "Spotify-Login fehlgeschlagen: {msg}": "Spotify login failed: {msg}",
    "Spotify-Login nötig — die Playlist wird beim Start eines Laufs geladen.":
        "Spotify login required — the playlist loads when a run starts.",
    "Auto-Beenden wartet, bis die anderen Läufe fertig sind.":
        "Auto-quit is waiting for the other runs to finish.",
    "Auto-Beenden abgebrochen — Kästchen wurde abgewählt.":
        "Auto-quit cancelled — the checkbox was unticked.",
    "Spotify-Session-Lock nach {s} s nicht frei — fahre ohne Lock fort.":
        "Spotify session lock still held after {s} s — continuing without it.",
    "Programm nach Abschluss beenden": "Quit after the run finishes",
    "Beendet MusicAutomate automatisch, sobald der laufende Lauf regulär abgeschlossen ist — nicht nach Stop oder Fehler.":
        "Quits MusicAutomate automatically once the running job has finished normally — not after Stop or an error.",
    "Lauf abgeschlossen — MusicAutomate wird beendet.": "Run finished — quitting MusicAutomate.",

    # ------------------------------------------------------------------
    # Zugangsdaten / Credential Manager (core/config.py, core/spotify_session.py,
    # gui/pages/settings_page.py) — Haertung 26.09.2026
    # ------------------------------------------------------------------
    "Übernehmen": "Apply",
    "Entfernen": "Remove",
    "gespeichert — neuen Wert eingeben und Übernehmen": "saved — enter a new value and Apply",
    "nicht gesetzt — Wert eingeben und Übernehmen": "not set — enter a value and Apply",
    "{key} nicht gespeichert: {reason}": "{key} not saved: {reason}",
    "{key} nicht entfernt: {reason}": "{key} not removed: {reason}",
    "{key} entfernt.": "{key} removed.",
    "Zugangsdaten entfernen": "Remove credentials",
    "{key} wirklich aus dem Credential Manager entfernen?": "Really remove {key} from the Credential Manager?",
    "Zeilenumbruch oder Steuerzeichen im Wert": "line break or control character in the value",
    "Platzhalter ist kein gültiger Wert": "the placeholder is not a valid value",
    "32 Hex-Zeichen (0-9, a-f) erwartet": "expected 32 hex characters (0-9, a-f)",
    "Credential Manager nicht erreichbar": "Credential Manager not reachable",
    "Credential Manager hat den Wert nicht übernommen": "Credential Manager did not store the value",
    "Spotify Client-ID/-Secret fehlt oder ist ungültig — Einstellungen > Spotify API prüfen (Client-ID und Client Secret neu eintragen).":
        "Spotify client ID/secret missing or invalid — check Settings > Spotify API (re-enter client ID and client secret).",
    "fehlt oder Platzhalter": "missing or placeholder",
    "Credential Manager nicht lesbar — Status unbekannt": "Credential Manager not readable — status unknown",
    "{key}: Eingabe noch nicht übernommen — Enter oder 'Übernehmen' zum Speichern":
        "{key}: input not applied yet — press Enter or 'Apply' to save",
    "{key} wirklich aus der config.json entfernen?": "Really remove {key} from config.json?",
    "Spotify-Genre-Suche deaktiviert: {msg}": "Spotify genre lookup disabled: {msg}",
    # Genre-Suche: Fehler der Quellen sichtbar (core/genre_detector.py)
    "{quelle}-Abfrage fehlgeschlagen: {msg}": "{quelle} request failed: {msg}",
    "{n} Fehler in Folge, zuletzt: {msg}": "{n} failures in a row, last: {msg}",
    "Zeitüberschreitung": "timeout",
    "keine Verbindung": "no connection",
    "  {quelle}: nur Tags ohne passende Genre-Regel ({tags})":
        "  {quelle}: only tags without a matching genre rule ({tags})",
    "Credential Manager nicht lesbar": "Credential Manager not readable",
    "Konfiguration wird gespeichert in {path} — Credential Manager nicht verfügbar: Secrets stehen im Klartext in dieser Datei":
        "Configuration is saved in {path} — Credential Manager not available: secrets are kept in plaintext in this file",
    "Zugangsdaten nicht übernommen": "Credentials not applied",
    "Eingaben in {fields} wurden noch nicht übernommen. Jetzt speichern?":
        "Input in {fields} has not been applied yet. Save now?",
    # ------------------------------------------------------------------
    # Export-Kriterien (core/export_criteria, ExportCriteriaDialog)
    # ------------------------------------------------------------------
    "MP3Gain": "MP3Gain",
    "ungültig: {genre}": "invalid: {genre}",
    "nicht lesbar": "unreadable",
    "Platzhalter-Cover": "placeholder cover",
    "beschädigt": "corrupt",
    "keine MP3 – erst Cover-Modul": "not an MP3 – Cover module first",
    "Export geprüft — zum Starten 'Ausführen' erneut klicken.":
        "Export checked — click 'Execute' again to start.",
    "Library-Genres nicht gelesen: {msg}": "Library genres not read: {msg}",
    "Genre-Liste aus der Library übernommen: {n} Genres (Einstellung \"genres\")":
        "Genre list taken from the library: {n} genres (setting \"genres\")",
    "nicht ausgeführt": "not run",
    "Genre-Scan nötig": "genre scan needed",
    "nicht bestätigt": "not confirmed",
    "Nicht gedumpt (erst nach der Kriterien-Prüfung dazugekommen): {filename}":
        "Not dumped (arrived after the criteria check): {filename}",
    "Export nicht möglich": "Export not possible",
    "{n} von {total} Tracks erfüllen die Export-Kriterien nicht. Es wurde nichts exportiert.":
        "{n} of {total} tracks do not meet the export criteria. Nothing was exported.",
    "Offene Schritte in den jeweiligen Modulen nachholen. Welche Kriterien gelten, lässt sich in den Einstellungen unter „Export“ festlegen.":
        "Complete the open steps in the respective modules. Which criteria apply can be set in the settings under \"Export\".",
    "Prüfe Export-Kriterien...": "Checking export criteria...",
    # Dialog "Export nicht möglich": unbestaetigte Genres dort bestaetigen (21.11.2026)
    "Nicht bestätigte Genres lassen sich hier bestätigen: Zeilen markieren und Enter drücken. Doppelklick spielt den Track.":
        "Unconfirmed genres can be confirmed here: select rows and press Enter. Double-click plays the track.",
    "Genre bestätigen": "Confirm genre",
    "Erneut prüfen": "Check again",
    "Alle Tracks erfüllen jetzt die Export-Kriterien. „Erneut prüfen“ startet den Export.":
        "All tracks now meet the export criteria. \"Check again\" starts the export.",
    "Bestätigen gerade nicht möglich: ein Lauf oder ein Speichervorgang im Genre-Modul ändert noch Dateien. Bitte gleich noch einmal versuchen.":
        "Cannot confirm right now: a run or a pending save in the Genre module is still changing files. Please try again in a moment.",
    "Genre inzwischen geändert: {genre}": "Genre has changed in the meantime: {genre}",
    "{n} Bestätigungen abgebrochen – diese Genres sind nicht bestätigt.":
        "{n} confirmations cancelled – these genres are not confirmed.",
    # Dialog "Export nicht möglich": Export startet von selbst (02.12.2026)
    "Alle Genres bestätigt – Export startet.": "All genres confirmed – export starting.",
    "Hier ist alles bestätigt. Noch offen: {n} von {total} Tracks ({criteria}) – im jeweiligen Modul nachholen, dann „Ausführen“.":
        "Everything is confirmed here. Still open: {n} of {total} tracks ({criteria}) – complete them in the respective module, then \"Execute\".",
    # core/trash.py: pywin32 frisch installiert, aber im laufenden Prozess noch nicht ladbar
    "pywin32 wurde installiert, wirkt aber erst nach einem Neustart der App. Bitte MusicAutomate neu starten — bis dahin wird nichts gelöscht.":
        "pywin32 was installed but only takes effect after restarting the app. Please restart MusicAutomate — nothing is deleted until then.",
    "Genre konnte nicht bestätigt werden: {name} ({reason})":
        "Genre could not be confirmed: {name} ({reason})",
    "Export nicht möglich: {n} von {total} Tracks erfüllen die Kriterien nicht":
        "Export not possible: {n} of {total} tracks do not meet the criteria",
    "Export nicht möglich — Export-Kriterien nicht erfüllt:":
        "Export not possible — export criteria not met:",
    "FEHLER: Export-Kriterien nicht prüfbar: {msg}":
        "ERROR: export criteria could not be checked: {msg}",
    "Erfüllt ein Track im Quellordner ein aktiviertes Kriterium nicht, startet der Export nicht — eine Meldung listet die betroffenen Tracks mit ihren offenen Kriterien.":
        "If a track in the source folder does not meet an enabled criterion, the export does not start — a message lists the affected tracks with their open criteria.",
    "Export nur, wenn:": "Export only if:",
    "Genre gesetzt, gültig und bestätigt (Genre-Modul)": "Genre set, valid and confirmed (Genre module)",
    "Cover vorhanden und gültig (Cover-Modul)": "Cover present and valid (Cover module)",
    "MP3Gain ausgeführt (MP3Gain-Modul)": "MP3Gain applied (MP3Gain module)",

    # ------------------------------------------------------------------
    # Artist-Watcher-Seite (gui/pages/watcher_page.py)
    # ------------------------------------------------------------------
    "\U0001f441  Artist Watcher": "\U0001f441  Artist Watcher",
    "Gefolgte Spotify-Artists: wann lief zuletzt ein Track durch Downloader, Finder oder Export (alle Rechner)":
        "Followed Spotify artists: when a track last came through the Downloader, Finder or Export (all computers)",
    "\u25b6  Watcher ausführen": "\u25b6  Run watcher",
    "Tage still": "Days silent",
    "Bis Schwelle": "To threshold",
    "Zuletzt": "Last hit",
    "Gnade": "Grace",
    "Kandidat": "Candidate",
    "Entfolgen?": "Unfollow?",
    "Nicht bewertet": "Not rated",
    "nie": "never",
    "Lade gefolgte Artists...": "Loading followed artists...",
    "Status konnte nicht geladen werden: {msg}": "Status could not be loaded: {msg}",
    "Watcher-Status: {msg}": "Watcher status: {msg}",
    "Nur im Tracker — nicht (mehr) in der Spotify-Follow-Liste":
        "Tracker only — not (or no longer) in the Spotify follow list",
    "Gnade gewährt am {date}": "Grace granted on {date}",
    "Uhr läuft seit letztem Treffer am {date}": "Clock running since the last hit on {date}",
    "Uhr läuft seit Gnade am {date}": "Clock running since grace on {date}",
    "Aktivitätsangaben in dieser Sitzung unvollständig — nicht bewertet, keine Uhr.": "Activity data incomplete in this session — not rated, no clock.",
    "Noch nie durch Downloader, Finder oder Export gelaufen — nicht bewertbar, keine Uhr.":
        "Never came through the Downloader, Finder or Export — cannot be rated, no clock.",
    "Artist-Watcher-Treffer nicht gespeichert: {filename}: {err}":
        "Artist watcher hit not saved: {filename}: {err}",
    "Über der Schwelle: der nächste Watcher-Lauf gewährt die einmalige Gnade (Uhr-Reset).":
        "Over the threshold: the next watcher run grants the one-time grace (clock reset).",
    "Auch nach der Gnade über der Schwelle — Vorschlag: entfolgen (Rechtsklick).":
        "Still over the threshold after the grace — suggestion: unfollow (right-click).",
    "Spotify-Login nötig — Follow-Liste wird beim Watcher-Lauf geladen; bis dahin nur Tracker-Einträge.":
        "Spotify login needed — the follow list is loaded by the watcher run; tracker entries only until then.",
    "Follow-Liste konnte nicht geladen werden: {msg} — zeige {total} Tracker-Einträge.":
        "Follow list could not be loaded: {msg} — showing {total} tracker entries.",
    # Statuszeile, Teile mit " · " verbunden (Einzahl/Mehrzahl je Teil)
    "1 gefolgter Artist": "1 followed artist",
    "{n} gefolgte Artists": "{n} followed artists",
    "{n} zum Entfolgen": "{n} to unfollow",
    "1 Kandidat": "1 candidate",
    "{n} Kandidaten": "{n} candidates",
    "{n} Gnade": "{n} grace",
    "{n} nicht bewertet": "{n} not rated",
    "Schwelle 1 Tag": "threshold 1 day",
    "Schwelle {days} Tage": "threshold {days} days",

    # ------------------------------------------------------------------
    # Auto-Cue: Statussatz (core/autocue_view.strip_view — die Statuszeile im
    # Kopf des Moduls Auto-Cue; bis 29.11.2026 die Leiste der Export-Seite)
    # "Erneut prüfen" steht schon bei den Export-Kriterien.
    # ------------------------------------------------------------------
    # Haupttext
    "Auto-Cue prüft …": "Auto-Cue is checking …",
    "Auto-Cue nicht verfügbar: {reason}": "Auto-Cue not available: {reason}",
    "Auto-Cue setzt Cues …": "Auto-Cue is setting cues …",
    "Auto-Cue setzt Cues … {current}/{total}": "Auto-Cue is setting cues … {current}/{total}",
    "Auto-Cue nimmt Auto-Cues zurück …": "Auto-Cue is taking back auto cues …",
    "Auto-Cue nimmt Auto-Cues zurück … {current}/{total}": "Auto-Cue is taking back auto cues … {current}/{total}",
    "Auto-Cue läuft schon in einem anderen Fenster – später erneut.":
        "Auto-Cue is already running in another window – try again later.",
    "Auto-Cue: Fehler – Details im Log.": "Auto-Cue: error – details in the log.",
    "Serato läuft – {n} Tracks bekommen ihre Cues, sobald Serato geschlossen ist.":
        "Serato is running – {n} tracks get their cues as soon as Serato is closed.",
    "Serato läuft – 1 Track bekommt seine Cues, sobald Serato geschlossen ist.":
        "Serato is running – 1 track gets its cues as soon as Serato is closed.",
    "Serato läuft – zum Setzen der Cues erst Serato schließen.":
        "Serato is running – close Serato first to set the cues.",
    "Auto-Cue: {n} Tracks bereit – mehr als {max} auf einmal, bitte per Klick setzen.":
        "Auto-Cue: {n} tracks ready – more than {max} at once, please set them by click.",
    "Auto-Cue: {n} Tracks bereit für Cues.": "Auto-Cue: {n} tracks ready for cues.",
    "Auto-Cue: 1 Track bereit für Cues.": "Auto-Cue: 1 track ready for cues.",
    "Auto-Cue: {n} Tracks bereit – die Cues werden gleich gesetzt.":
        "Auto-Cue: {n} tracks ready – the cues will be set shortly.",
    "Auto-Cue: 1 Track bereit – die Cues werden gleich gesetzt.":
        "Auto-Cue: 1 track ready – the cues will be set shortly.",
    "Auto-Cue: {n} Tracks warten auf die Serato-Analyse – in Serato importieren und analysieren lassen.":
        "Auto-Cue: {n} tracks are waiting for Serato's analysis – import and analyse them in Serato.",
    "Auto-Cue: 1 Track wartet auf die Serato-Analyse – in Serato importieren und analysieren lassen.":
        "Auto-Cue: 1 track is waiting for Serato's analysis – import and analyse it in Serato.",
    "Auto-Cue: {n} Tracks haben am {date} um {time} Cues bekommen.":
        "Auto-Cue: {n} tracks got cues on {date} at {time}.",
    "Auto-Cue: 1 Track hat am {date} um {time} Cues bekommen.":
        "Auto-Cue: 1 track got cues on {date} at {time}.",
    "Auto-Cue: nichts zu tun.": "Auto-Cue: nothing to do.",
    # Gründe hinter "Auto-Cue nicht verfügbar: "
    "autocue-Ordner nicht gefunden ({path})": "autocue folder not found ({path})",
    "kein Python für autocue gefunden": "no Python found for autocue",
    "Besitzerdatei fehlt – alter autocue-Ordner bleibt aus": "owner file missing – old autocue folder stays off",
    "es fehlen Python-Pakete – unter „Auto-Cue einrichten …“ installieren": "Python packages are missing – install them under “Set up Auto-Cue …”",
    "autocue-Version passt nicht – autocue aktualisieren": "autocue version does not match – update autocue",
    "dieser Rechner ist für autocue nicht freigegeben": "this computer is not cleared for autocue",
    "Auto-Cue ist auf diesem Rechner noch nicht eingerichtet.": "Auto-Cue is not set up on this computer yet.",
    "kein Modell gefunden": "no model found",
    "Fehler – Details im Log": "error – details in the log",
    # Lern-Zusatz hinter " · "
    "{n} Korrekturen von dir gefunden": "found {n} corrections you made",
    "1 Korrektur von dir gefunden": "found 1 correction you made",
    "Lernt gerade im Hintergrund (ca. 1 Stunde)": "Learning in the background (about 1 hour)",
    "Neues Modell übernommen": "New model adopted",
    "Neues Modell war nicht besser – das bisherige bleibt": "The new model was not better – the current one stays",
    "Lernen fehlgeschlagen – Details im Log": "Learning failed – details in the log",
    "Lernen pausiert": "Learning paused",
    "Lernen: {n} von {threshold} neuen Beispielen": "Learning: {n} of {threshold} new examples",
    # ... mitgeliefertes autocue (eigenes Modell bauen)
    "Modell wird gebaut …": "Building model …",
    "Modell wird gebaut – Schritt {n} von {total}: {phase}": "Building model – step {n} of {total}: {phase}",
    "Tracks einlesen": "reading tracks",
    "Merkmale berechnen": "computing features",
    "Modell trainieren": "training the model",
    "Modell prüfen": "checking the model",
    "Modell speichern": "saving the model",
    "Neues Modell gebaut – noch nicht aktiv": "New model built – not active yet",
    "Neues Modell aktiv (aus {n} Tracks)": "New model active (from {n} tracks)",
    "Neues Modell aktiv": "New model active",
    "Modell zu ungenau – mehr Tracks mit sauberen Cues sammeln und neu bauen":
        "Model too inaccurate – collect more tracks with clean cues and build again",
    "Modellbau abgebrochen": "Model build cancelled",
    "Modellbau: zu wenige Tracks mit Cues auf dem Takt": "Model build: too few tracks with cues on the beat",
    "Modellbau unterbrochen – bitte neu starten": "Model build interrupted – please start again",
    "Modellbau: Voraussetzungen fehlen – unter „Auto-Cue einrichten …“ prüfen":
        "Model build: requirements missing – check under “Set up Auto-Cue …”",
    "Modellbau fehlgeschlagen – Details in {path}": "Model build failed – details in {path}",
    "Modellbau fehlgeschlagen – Details im Log": "Model build failed – details in the log",
    "Auto-Cue: neues Modell gebaut – noch nicht aktiv.": "Auto-Cue: new model built – not active yet.",
    "Auto-Cue: noch kein Modell – „Modell bauen …“ baut eins aus deinen Tracks.":
        "Auto-Cue: no model yet – “Build model …” builds one from your tracks.",
    "Auto-Cue: noch kein Modell.": "Auto-Cue: no model yet.",
    "Auto-Cue arbeitet in einer anderen Library ({path}) – unter „Auto-Cue einrichten …“ anpassen.":
        "Auto-Cue works in a different library ({path}) – adjust it under “Set up Auto-Cue …”.",
    # Knöpfe + Tooltips
    "Cues jetzt setzen": "Set cues now",
    "Auto-Cues vom {date} entfernen": "Remove auto cues from {date}",
    "Auto-Cues des letzten Laufs entfernen": "Remove auto cues of the last run",
    "Jetzt lernen": "Learn now",
    "Erst Serato schließen": "Close Serato first",
    "Setzt Cues in die Tracks, die eine Serato-Analyse und noch keine Cues haben.":
        "Sets cues in the tracks that have a Serato analysis and no cues yet.",
    "Tracks, die du in Serato schon geändert hast, bleiben so. Entfernte Auto-Cues werden nicht noch einmal vorgeschlagen.":
        "Tracks you have already changed in Serato stay as they are. Removed auto cues are not proposed again.",
    "Lernt aus deinen Korrekturen – läuft im Hintergrund (ca. 1 Stunde).":
        "Learns from your corrections – runs in the background (about 1 hour).",
    # Serato-Zustand unbekannt, Lernen faellig
    "Auto-Cue kann nicht prüfen, ob Serato läuft": "Auto-Cue cannot check whether Serato is running",
    "Auto-Cue kann nicht prüfen, ob Serato läuft – Cues werden erst gesetzt, wenn das wieder geht.":
        "Auto-Cue cannot check whether Serato is running – cues are set only once that works again.",
    "Auto-Cue kann nicht prüfen, ob Serato läuft – bitte später erneut.":
        "Auto-Cue cannot check whether Serato is running – please try again later.",
    "Lernen fällig: {n} neue Beispiele": "Learning due: {n} new examples",

    # ------------------------------------------------------------------
    # Auto-Cue: Einstellungen (gui/pages/settings_page.py — Gruppe "Auto-Cue")
    # "Durchsuchen…" und "Verzeichnis auswaehlen — {key}" stehen schon bei den Pfaden.
    # ------------------------------------------------------------------
    "Auto-Cue": "Auto-Cue",
    "Auto-Cue verwenden (Cues für exportierte Tracks)": "Use Auto-Cue (cues for exported tracks)",
    "Auf dem Rechner einschalten, auf dem Serato läuft.": "Switch on on the computer that runs Serato.",
    "An: MusicAutomate prüft nach jedem Export, welche Tracks Cues bekommen können, und zeigt es im Modul Auto-Cue.":
        "On: after every export MusicAutomate checks which tracks can get cues and shows it in the Auto-Cue module.",
    "autocue-Ordner:": "autocue folder:",
    "mitgeliefert": "bundled",
    "Leer: das mitgelieferte autocue. Sonst der Ordner eines eigenen autocue (mit dem Unterordner „autocue“). MusicAutomate startet autocue von dort und schreibt selbst nie hinein.":
        "Empty: the bundled autocue. Otherwise the folder of your own autocue (with the “autocue” subfolder). MusicAutomate starts autocue from there and never writes into it itself.",
    "Cues automatisch setzen, sobald Serato geschlossen ist": "Set cues automatically as soon as Serato is closed",
    "An: Auto-Cue setzt die Cues der bereiten Tracks selbst, sobald Serato geschlossen ist.":
        "On: Auto-Cue sets the cues of the ready tracks by itself as soon as Serato is closed.",
    "Aus: Cues nur per Klick auf „Cues setzen“ im Modul Auto-Cue.":
        "Off: cues only by clicking “Set cues” in the Auto-Cue module.",
    "Automatisch dazulernen (im Hintergrund)": "Learn automatically (in the background)",
    "Gilt nur für ein autocue mit automatischer Lernstufe: An: es lernt im Hintergrund aus deinen Korrekturen neu, sobald genug neue Beispiele da sind. Aus: nur per Klick auf „Jetzt lernen“ (Modul Auto-Cue). Das mitgelieferte autocue hat keine Lernstufe – ein eigenes Modell baust du über „Auto-Cue einrichten …“.":
        "Applies only to an autocue with an automatic learning stage: On: it learns again from your corrections in the background as soon as there are enough new examples. Off: only by clicking “Learn now” (Auto-Cue module). The bundled autocue has no learning stage – you build your own model via “Set up Auto-Cue …”.",
    "Lernen ab:": "Learn from:",
    " neuen Beispielen": " new examples",
    "Gilt nur für ein autocue mit automatischer Lernstufe: Dort zeigt das Modul Auto-Cue mit dieser Zahl „Lernen: n von …“, solange autocue keine eigene Schwelle meldet – wann neu gelernt wird, entscheidet autocue selbst. Das mitgelieferte autocue hat keine Lernstufe – dort wirkt diese Zahl nicht.":
        "Applies only to an autocue with an automatic learning stage: there the Auto-Cue module uses this number for “Learning: n of …” as long as autocue reports no threshold of its own – when it learns again is up to autocue. The bundled autocue has no learning stage – this number has no effect there.",
    "Neue Beispiele sind Tracks, die du selbst gecuet hast, und Tracks, deren Auto-Cues du in Serato geändert hast. Unveränderte Auto-Cues zählen nie.":
        "New examples are tracks you cued yourself and tracks whose auto cues you changed in Serato. Unchanged auto cues never count.",

    # ------------------------------------------------------------------
    # Auto-Cue: Log (gui/widgets/autocue_service.py — Log-Modul "Auto-Cue";
    # gui/pages/export_page.py — Schreibsperre; gui/main_window.py;
    # core/exporter.py + core/export_history.py)
    # ------------------------------------------------------------------
    # Setzen
    "{n} Tracks haben Cues bekommen.": "{n} tracks got cues.",
    "1 Track hat Cues bekommen.": "1 track got cues.",
    "  {name}: {k} Cues gesetzt": "  {name}: {k} cues set",
    "  {name}: 1 Cue gesetzt": "  {name}: 1 cue set",
    "  {name}: kein Vorschlag": "  {name}: no proposal",
    "  {name}: nicht geschrieben – {msg}": "  {name}: not written – {msg}",
    # Hinweise des Laufs (autocue_service._log_hints)
    "Auto-Cue-Hinweise: {parts} – in Serato prüfen (Spalte „Hinweis“).":
        "Auto-Cue notes: {parts} – check in Serato (column “Note”).",
    "1 Track ohne sicheres »last 32«": "1 track without a sure “last 32”",
    "{n} Tracks ohne sicheres »last 32«": "{n} tracks without a sure “last 32”",
    "1 Track, dessen Raster nicht zum Audio passt": "1 track whose beatgrid does not match the audio",
    "{n} Tracks, deren Raster nicht zum Audio passt": "{n} tracks whose beatgrid does not match the audio",
    "Auto-Cue lernt gerade – Cues werden erst danach gesetzt.":
        "Auto-Cue is learning right now – cues are set only afterwards.",
    "Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, werden keine Cues gesetzt – danach erneut.":
        "Auto-Cue: no cues are set while something is being installed in the “Set up Auto-Cue” window – try again afterwards.",
    "Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, wird nicht gelernt – danach erneut.":
        "Auto-Cue: no learning while something is being installed in the “Set up Auto-Cue” window – try again afterwards.",
    "Auto-Cue wartet, bis der Export fertig ist.": "Auto-Cue waits until the export has finished.",
    # Serato
    "Serato ist offen – die Cues kommen, sobald Serato geschlossen ist.":
        "Serato is open – the cues follow as soon as Serato is closed.",
    "Serato geschlossen – Auto-Cue prüft in {s} Sekunden.": "Serato closed – Auto-Cue checks in {s} seconds.",
    "Serato gestartet.": "Serato started.",
    "Serato läuft – zum Zurücknehmen der Auto-Cues erst Serato schließen.":
        "Serato is running – close Serato first to take back the auto cues.",
    "Serato läuft – zum Lernen erst Serato schließen.": "Serato is running – close Serato first to learn.",
    # Korrekturen + Lernen
    "{n} Tracks mit Auto-Cues hast du in Serato geändert.":
        "You changed {n} tracks with auto cues in Serato.",
    "1 Track mit Auto-Cues hast du in Serato geändert.":
        "You changed 1 track with auto cues in Serato.",
    "  {name}: von dir geändert ({moved} verschoben, {added} neu, {removed} gelöscht)":
        "  {name}: changed by you ({moved} moved, {added} added, {removed} deleted)",
    "Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde).":
        "Learning started – runs in the background (about 1 hour).",
    "Auto-Cue: der Stand des Modellbaus ließ sich nicht abfragen – „Auto-Cue einrichten …“ zeigt ihn.":
        "Auto-Cue: the state of the model build could not be read – “Set up Auto-Cue …” shows it.",
    "Modell wird gebaut – läuft im Hintergrund.": "Building the model – runs in the background.",
    "Der Einrichtungs-Dialog für Auto-Cue ist in dieser Version noch nicht enthalten.":
        "The Auto-Cue setup dialog is not included in this version yet.",
    "autocue lernt schon im Hintergrund.": "autocue is already learning in the background.",
    "Lernen ist noch nicht fällig – zu wenige neue Beispiele.":
        "Learning is not due yet – too few new examples.",
    "Lernen später – die Grafikkarte ist gerade belegt.":
        "Learning later – the graphics card is busy right now.",
    # Exportliste
    "{n} exportierte Tracks sind keine MP3 – Auto-Cue setzt Cues nur in MP3s.":
        "{n} exported tracks are not MP3 – Auto-Cue sets cues in MP3s only.",
    "1 exportierter Track ist keine MP3 – Auto-Cue setzt Cues nur in MP3s.":
        "1 exported track is not an MP3 – Auto-Cue sets cues in MP3s only.",
    "Exportliste aus dem Log übernommen: {n} Tracks.": "Export list taken over from the log: {n} tracks.",
    "Exportliste nicht gespeichert: {filename}: {err}": "Export list not saved: {filename}: {err}",
    # Zurücknehmen
    "{n} Tracks: Auto-Cues zurückgenommen.": "{n} tracks: auto cues taken back.",
    "1 Track: Auto-Cues zurückgenommen.": "1 track: auto cues taken back.",
    "{n} Tracks hast du in Serato schon geändert – bleiben so.":
        "You already changed {n} tracks in Serato – they stay as they are.",
    "1 Track hast du in Serato schon geändert – bleibt so.":
        "You already changed 1 track in Serato – it stays as it is.",
    "  {name}: nicht zurückgenommen – {msg}": "  {name}: not taken back – {msg}",
    # Fehler, Export-Seite, App
    "Auto-Cue-Fehler: {msg}": "Auto-Cue error: {msg}",
    "Auto-Cue schreibt gerade Cues – bitte gleich noch einmal 'Ausführen'.":
        "Auto-Cue is writing cues – please click 'Execute' again in a moment.",
    "MusicAutomate beendet.": "MusicAutomate closed.",

    # ------------------------------------------------------------------
    # Verlauf auf der Export-Seite (gui/pages/export_page.py,
    # gui/widgets/export_history_view.py, core/exporter.py)
    # "Datei", "Genre", "Status" und "Neu" stehen schon weiter oben.
    # ------------------------------------------------------------------
    "\U0001f552  Verlauf": "\U0001f552  History",
    "Verlauf": "History",
    "Verlauf: was wann in die Library exportiert wurde": "History: what was exported to the library and when",
    "Exportiert": "Exported",
    "Rechner": "Computer",
    "Überschrieben": "Overwritten",
    "Suchen (Artist, Titel, Genre) ...": "Search (artist, title, genre) ...",
    "Lade Verlauf...": "Loading history...",
    "Noch keine Exporte aufgezeichnet.": "No exports recorded yet.",
    "1 Export": "1 export",
    "{n} Exporte": "{n} exports",
    "{shown} von {n} Exporten": "{shown} of {n} exports",
    "1 Datei liegt nicht mehr dort": "1 file is no longer there",
    "{n} Dateien liegen nicht mehr dort": "{n} files are no longer there",
    "Verlauf nicht lesbar: {msg}": "History not readable: {msg}",
    "Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht).":
        "The file is no longer at this location (moved, renamed or deleted).",
    "Library nicht erreichbar – Dateien nicht geprüft": "Library not reachable – files not checked",
    "Auf {host} exportiert – liegt nicht in der Library dieses Rechners.":
        "Exported on {host} – not in this computer's library.",
    # core/export_history.HistoryRow.renamed_note (Tooltip, 02.12.2026)
    "Umbenannt (aufgezeichnet als: {name})": "Renamed (recorded as: {name})",
    "Verlauf nicht mit den anderen Rechnern geteilt: {err}":
        "History not shared with the other computers: {err}",
    # Rechtsklick im Verlauf (gui/widgets/export_history_view.py, 02.12.2026)
    "Im Ordner anzeigen": "Show in folder",
    "Im Ordner anzeigen – Datei liegt nicht mehr dort": "Show in folder – file is no longer there",
    "Im Ordner anzeigen – nicht in der Library dieses Rechners":
        "Show in folder – not in this computer's library",

    # ------------------------------------------------------------------
    # Extended Finder: Fund-Links gesammelt am Lauf-Ende oeffnen
    # (core/extended_finder.py, 28.11.2026)
    # ------------------------------------------------------------------
    "1 Link im Browser geöffnet.": "1 link opened in the browser.",
    "{n} Links im Browser geöffnet.": "{n} links opened in the browser.",
    "Browser konnte den Link nicht öffnen: {url} ({err})": "The browser could not open the link: {url} ({err})",
    "kein Browser gefunden": "no browser found",

    # ------------------------------------------------------------------
    # Auto-Cue: Modul (gui/pages/autocue_page.py, core/autocue_rows.py,
    # core/autocue_view.page_view, gui/widgets/autocue_service.py — Log;
    # 29.11.2026). Die Texte von autocue selbst (Spalte Hinweis) bleiben
    # deutsch (Vertrag autocue-ma/1). Mitbenutzt und schon oben: "Auto-Cue",
    # "Genre", "Exportiert", "fehlt", "Fehler", "nicht lesbar",
    # "Jetzt lernen", "Lernen pausiert", "Abbrechen".
    # ------------------------------------------------------------------
    # Spalte "Waveform" (30.11.2026)
    "Waveform": "Waveform",
    "Waveform wird gelesen …": "Reading waveform …",
    "Keine Cues gesetzt": "No cues set",
    "Noch keine Waveform – erst in Serato analysieren": "No waveform yet – analyse the track in Serato first",
    "Datei gesperrt – wird später erneut gelesen": "File locked – will be read again later",
    "Waveform nicht lesbar": "Waveform not readable",
    "Cue {slot}: {time}": "Cue {slot}: {time}",
    "Cue {slot}: {time} · {name}": "Cue {slot}: {time} · {name}",
    # Abspielen ueber die Waveform (01.12.2026)
    "Abspielen nicht möglich – der eingebaute Player ist nicht verfügbar: {name}":
        "Can't play – the built-in player is not available: {name}",
    # Navigation (Tab)
    "\U0001f3af  Auto-Cue": "\U0001f3af  Auto-Cue",
    # Kopf: Untertitel und Zustands-Chips
    "Setzt Serato-Hot-Cues in deine Tracks – erst nach Seratos Analyse und nur, wenn Serato geschlossen ist.":
        "Sets Serato hot cues in your tracks – only after Serato has analysed them and only while Serato is closed.",
    "Serato geschlossen": "Serato closed",
    "Serato läuft": "Serato running",
    "Cues werden erst gesetzt, wenn Serato geschlossen ist.": "Cues are only set once Serato is closed.",
    "Serato: wird geprüft …": "Serato: checking …",
    "Serato: unbekannt": "Serato: unknown",
    "Modell {version}": "Model {version}",
    "erstellt {date}": "created {date}",
    "Modell vorhanden": "Model available",
    "kein Modell": "no model",
    "Modell: wird geprüft …": "Model: checking …",
    "Lernen: noch nicht verfügbar": "Learning: not available yet",
    "lernt gerade": "learning now",
    "Lernen fällig": "Learning due",
    "Lernen fehlgeschlagen": "Learning failed",
    "Modell wird gebaut": "Building model",
    "Modell nicht aktiv": "Model not active",
    "Modellbau fehlgeschlagen": "Model build failed",
    "Lernen: von Hand": "Learning: by hand",
    "Ein eigenes Modell baust du unter „Auto-Cue einrichten …“.":
        "You build your own model under “Set up Auto-Cue …”.",
    "Lernen: {n} von {threshold}": "Learning: {n} of {threshold}",
    "geprüft {time}": "checked {time}",
    "geprüft {date} {time}": "checked {date} {time}",
    "prüft …": "checking …",
    # Knöpfe und Tooltips
    "Prüfen": "Check",
    "Prüft jetzt, welche Tracks Cues bekommen können.": "Checks now which tracks can get cues.",
    "Cues setzen": "Set cues",
    "Cues setzen ({n})": "Set cues ({n})",
    "Auswahl: Cues setzen ({n})": "Selection: set cues ({n})",
    "Setzt Cues in alle bereiten Tracks (Serato-Analyse da, noch keine Cues).":
        "Sets cues in all ready tracks (analysed by Serato, no cues yet).",
    "Setzt Cues nur in die ausgewählten bereiten Tracks.": "Sets cues only in the selected ready tracks.",
    "Keine Tracks bereit – erst in Serato importieren und analysieren lassen.":
        "No tracks ready – import them into Serato and let it analyse them first.",
    "Auto-Cue arbeitet gerade …": "Auto-Cue is working …",
    "Zurücknehmen": "Take back",
    "Nimmt die Auto-Cues eines Laufs zurück. Tracks, die du in Serato geändert hast, bleiben so. "
    "Zurückgenommene Tracks bekommen keine Auto-Cues mehr.":
        "Takes back the auto cues of one run. Tracks you changed in Serato stay as they are. "
        "Tracks taken back never get auto cues again.",
    "Nichts zurückzunehmen.": "Nothing to take back.",
    "Hält Auto-Cue nach dem aktuellen Track an.": "Stops Auto-Cue after the current track.",
    # Einstieg in die Einrichtung (Modul und Einstellungen)
    "Auto-Cue einrichten …": "Set up Auto-Cue …",
    "Modell bauen …": "Build model …",
    "Modell verwenden …": "Use model …",
    "Bau ansehen …": "View build …",
    "Öffnet die Einrichtung: Library wählen, Voraussetzungen prüfen, eigenes Modell bauen.":
        "Opens the setup: choose the library, check the requirements, build your own model.",
    "Zeigt das neu gebaute Modell und schaltet es ein.": "Shows the newly built model and switches it on.",
    "Baut ein eigenes Modell aus deinen Tracks mit Cues.": "Builds your own model from your tracks with cues.",
    "Zeigt den Fortschritt des Modellbaus.": "Shows the progress of the model build.",
    # Leere Ansicht statt Tabelle
    "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue.":
        "Auto-Cue is turned off – turn it on under Settings ▸ Auto-Cue.",
    "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet.": "Auto-Cue is not set up yet or switched off.",
    "Auto-Cue startet …": "Auto-Cue is starting …",
    # Filterzeile: Filter (mit Zahl) und Zusammenfassung
    "Anzeigen:": "Show:",
    "Alle": "All",
    "Bereit für Cues": "Ready for cues",
    "Wartet auf Serato": "Waiting for Serato",
    "Mit Auto-Cues": "With auto cues",
    "Von dir geändert": "Changed by you",
    "Von dir gecuet": "Cued by you",
    "Schon bearbeitet": "Already handled",
    "Probleme": "Problems",
    "1 Track": "1 track",
    "{n} Tracks": "{n} tracks",
    "{n} exportiert": "{n} exported",
    "{n} aus Auto-Cue-Läufen": "{n} from Auto-Cue runs",
    # Tabelle: Spalten ("Genre" und "Exportiert" stehen schon weiter oben)
    "Track": "Track",
    "Zustand": "State",
    "Cues von": "Cues by",
    "Auto-Cue-Status": "Auto-Cue status",
    "Cues": "Cues",
    "Auto-Cue-Lauf": "Auto-Cue run",
    "Hinweis": "Note",
    # Spalte Zustand ("fehlt" und "Fehler" stehen schon weiter oben)
    "bereit": "ready",
    "wartet auf Serato": "waiting for Serato",
    "hat Cues": "has cues",
    "schon bearbeitet": "already handled",
    "ausgeschlossen": "excluded",
    "kein MP3": "not an MP3",
    "außerhalb der Library": "outside the library",
    "nicht geprüft": "not checked",
    "keine MP3 – Auto-Cue setzt Cues nur in MP3s": "not an MP3 – Auto-Cue sets cues in MP3s only",
    # Zustand live waehrend eines Laufs
    "Cues gesetzt": "cues set",
    "kein Vorschlag": "no proposal",
    "nicht geschrieben": "not written",
    "zurückgenommen": "taken back",
    "schon zurückgenommen": "already taken back",
    "von dir geändert – bleibt": "changed by you – kept",
    # Spalten Cues von / Auto-Cue-Status ("nicht lesbar" steht schon weiter oben)
    "du": "you",
    "unverändert": "unchanged",
    "von dir korrigiert": "corrected by you",
    "eigene Cues": "your own cues",
    "von dir gelöscht": "deleted by you",
    "Beatgrid geändert": "beatgrid changed",
    "Audio ersetzt": "audio replaced",
    "wartet auf Beatgrid": "waiting for beatgrid",
    # Spalte Auto-Cue-Lauf (Tooltip) und Menue Zurücknehmen
    "Lauf {run}": "Run {run}",
    "1 Cue geschrieben": "1 cue written",
    "{n} Cues geschrieben": "{n} cues written",
    "{date} {time} · {origin} · {written} geschrieben, {undoable} zurücknehmbar":
        "{date} {time} · {origin} · {written} written, {undoable} can be taken back",
    "MusicAutomate": "MusicAutomate",
    "Befehlszeile": "command line",
    "nachgetragen": "backfilled",
    "Keine Läufe zum Zurücknehmen": "No runs to take back",
    # Rückfrage vor dem Zurücknehmen ("Abbrechen" steht schon weiter oben)
    "Auto-Cues zurücknehmen": "Take back auto cues",
    "Die Auto-Cues von {n} Tracks aus dem Lauf vom {date} um {time} zurücknehmen? Tracks, die du in Serato schon geändert hast, bleiben so.":
        "Take back the auto cues of {n} tracks from the run on {date} at {time}? Tracks you already changed in Serato stay as they are.",
    "Die Auto-Cues von 1 Track aus dem Lauf vom {date} um {time} zurücknehmen? Hast du ihn in Serato schon geändert, bleibt er so.":
        "Take back the auto cues of 1 track from the run on {date} at {time}? If you already changed it in Serato, it stays as it is.",
    "Die Auto-Cues aus dem Lauf {run} zurücknehmen? Tracks, die du in Serato schon geändert hast, bleiben so.":
        "Take back the auto cues from run {run}? Tracks you already changed in Serato stay as they are.",
    "Diese Tracks bekommen danach keine Auto-Cues mehr.": "These tracks never get auto cues again.",
    "Der Track bekommt danach keine Auto-Cues mehr.": "The track never gets auto cues again.",
    # Log (gui/widgets/autocue_service.py, Modul "Auto-Cue")
    "Auto-Cue: 1 exportierter Track ist bereit für Cues – jetzt im Modul Auto-Cue Cues setzen.":
        "Auto-Cue: 1 exported track is ready for cues – set its cues now in the Auto-Cue module.",
    "Auto-Cue: {n} exportierte Tracks sind bereit für Cues – jetzt im Modul Auto-Cue Cues setzen.":
        "Auto-Cue: {n} exported tracks are ready for cues – set their cues now in the Auto-Cue module.",
    "Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach im Modul Auto-Cue Cues setzen.":
        "Auto-Cue: 1 exported track is waiting for Serato's analysis – then set its cues in the Auto-Cue module.",
    "Auto-Cue: {n} exportierte Tracks warten auf die Serato-Analyse – danach im Modul Auto-Cue Cues setzen.":
        "Auto-Cue: {n} exported tracks are waiting for Serato's analysis – then set their cues in the Auto-Cue module.",
    "Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach setzt Auto-Cue die Cues.":
        "Auto-Cue: 1 exported track is waiting for Serato's analysis – Auto-Cue sets its cues after that.",
    "Auto-Cue: {n} exportierte Tracks warten auf die Serato-Analyse – danach setzt Auto-Cue die Cues.":
        "Auto-Cue: {n} exported tracks are waiting for Serato's analysis – Auto-Cue sets their cues after that.",
    "Keiner der ausgewählten Tracks ist bereit für Cues.": "None of the selected tracks is ready for cues.",
    "Auto-Cue hält nach dem aktuellen Track an …": "Auto-Cue stops after the current track …",
    "Auto-Cue angehalten.": "Auto-Cue stopped.",
    "Dieser Lauf hat nichts mehr zum Zurücknehmen.": "This run has nothing left to take back.",
    "autocue ist älter als MusicAutomate – das Modul Auto-Cue zeigt nur die exportierten Tracks (autocue aktualisieren).":
        "autocue is older than MusicAutomate – the Auto-Cue module only shows the exported tracks (update autocue).",
    "  {name}: nicht geschrieben – der Lauf endete vorher": "  {name}: not written – the run stopped before this track",
    # Zustand live: Probelauf von vorschlag (gibt MusicAutomate nicht, der
    # Vertrag kennt ihn)
    "Vorschlag": "suggestion",
    # Spalte Hinweis (core/autocue_rows.note_text): aus state, provenance,
    # tool.status, tool.changes und tool.label gebaut — nie autocues
    # deutscher Text, ausser fuer unbekannte Fehler
    "noch kein Beatgrid – in Serato analysieren lassen": "no beatgrid yet – let Serato analyse it",
    "Auto-Cues von dir gelöscht – bekommt keine neuen": "auto cues deleted by you – gets no new ones",
    "Auto-Cues zurückgenommen – bekommt keine neuen": "auto cues taken back – gets no new ones",
    "Modell fand keine Cues – kein zweiter Versuch": "the model found no cues – no second try",
    "bekommt keine neuen Auto-Cues": "gets no new auto cues",
    "nicht gefunden – verschoben oder gelöscht?": "not found – moved or deleted?",
    "nicht in der Library – bekommt keine Auto-Cues": "not in the library – gets no auto cues",
    "Ordner „{folder}“ wird nicht bearbeitet": "folder “{folder}” is left out",
    "Ordner wird nicht bearbeitet": "folder is left out",
    "deine Cues statt der Auto-Cues": "your own cues instead of the auto cues",
    "Cues gleich geblieben": "cues stayed the same",
    "zählt als neuer Track": "counts as a new track",
    "Audio nicht lesbar – nächstes Prüfen versucht es neu": "audio unreadable – the next check tries again",
    "{n} verschoben": "{n} moved",
    "{n} gelöscht": "{n} deleted",
    "{n} neu": "{n} new",
    "{n} umbenannt": "{n} renamed",
    "leicht verschoben": "nudged",
    "umbenannt": "renamed",
    "nur {what}": "only {what}",
    "Lernbeispiel": "learning example",
    "kein Lernbeispiel": "not a learning example",
    # Hinweise "last 32" und Raster aus dem Setz-Lauf (autocue_rows.hint_text,
    # note_tooltip) — Taktnummern ab 1 wie in Serato
    "kein »last 32« gesetzt – in Serato prüfen": "no “last 32” set – check in Serato",
    "»last 32« unsicher – in Serato prüfen": "“last 32” uncertain – check in Serato",
    "Raster passt etwa ab Takt {bar} nicht – in Serato prüfen": "beatgrid off from about bar {bar} – check in Serato",
    "Hinweis aus dem Audio, keine Gewissheit – Cues dort und kurz davor können daneben liegen.":
        "A hint from the audio, not a certainty – cues there and shortly before may be off.",
    # Lesefehler (state "fehler"): autocues bekannte Texte, Detail bleibt
    "Datei nicht lesbar": "file unreadable",
    "Datei beim Lesen verschwunden": "file vanished while reading",
    "Datei nicht lesbar – in einem anderen Programm offen oder keine Leserechte":
        "file unreadable – open in another program or no read permission",
    "Datei nicht lesbar ({detail})": "file unreadable ({detail})",
    "keine lesbare MP3": "not a readable MP3",
    "keine lesbare MP3 ({detail})": "not a readable MP3 ({detail})",
    "Serato-Daten beschädigt – in Serato neu analysieren": "Serato data damaged – analyse it again in Serato",
    "Serato-Daten beschädigt – in Serato neu analysieren ({detail})":
        "Serato data damaged – analyse it again in Serato ({detail})",
    # Schreib- und Zuruecknehm-Fehler (autocue/cli.py, predict.py): Log des
    # Dienstes "nicht geschrieben – ..." / "nicht zurückgenommen – ..."
    "Schreiben fehlgeschlagen": "write failed",
    "Datei nicht gefunden": "file not found",
    "Datei schreibgeschützt oder in einem anderen Programm offen – nichts geändert":
        "file is read-only or open in another program – nothing changed",
    "kein Schreibzugriff auf {file} – nichts geändert": "no write access to {file} – nothing changed",
    "Prüfung nach dem Schreiben fehlgeschlagen – Original zurückgeschrieben":
        "check after writing failed – original restored",
    "Prüfung nach dem Schreiben fehlgeschlagen – Original zurückgeschrieben ({detail})":
        "check after writing failed – original restored ({detail})",
    "SCHWERWIEGEND: {detail} – die Sicherung bleibt im Sicherungsordner":
        "SERIOUS: {detail} – the backup stays in the backup folder",
    "Dateifehler bei {file}: {detail}": "file error with {file}: {detail}",
    "Dateifehler: {detail}": "file error: {detail}",
    "Schreiben abgelehnt": "write refused",
    "Schreiben abgelehnt ({detail})": "write refused ({detail})",
    "Vorschlag nicht möglich": "no proposal possible",
    "Vorschlag nicht möglich ({detail})": "no proposal possible ({detail})",
    "autocue hat die Datei danach noch einmal beschrieben": "autocue wrote to the file again later",
    "autocue hat die Datei danach noch einmal beschrieben – erst die neueren Sicherungen zurückspielen, neueste zuerst: {files}":
        "autocue wrote to the file again later – restore the newer backups first, newest first: {files}",

    # ------------------------------------------------------------------
    # Nachgetragen (29.11.2026): t()-Strings ohne englisches Mapping, die
    # die Pruefung ueber die ganze App gefunden hat
    # (gui/pages/base_page.py, core/cover_fetcher.py, core/genre_detector.py)
    # ------------------------------------------------------------------
    "  v2.3-Konvertierung fehlgeschlagen ({name}): {err}": "  v2.3 conversion failed ({name}): {err}",
    "  FEHLER bei {name}: {err} — übersprungen": "  ERROR with {name}: {err} — skipped",
    "Löschen läuft bereits — bitte warten.": "Deleting is already in progress — please wait.",
    "Papierkorb-Fehler bei {name}": "Recycle bin error for {name}",

    # ------------------------------------------------------------------
    # Shops (musicautomate/shops/*): Zeilen im Log des Extended Finder
    # (29.11.2026 — vorher fest deutsch). Shop-Namen bleiben.
    # ------------------------------------------------------------------
    "  -> Seite existiert nicht mehr (HTTP {status})": "  -> page no longer exists (HTTP {status})",
    "DDG Fehler: {err}": "DDG error: {err}",
    # Bandcamp
    "Bandcamp: Suchseite gesperrt (Captcha) -> suche über Artist-Seite und DuckDuckGo":
        "Bandcamp: search page blocked (captcha) -> searching via the artist page and DuckDuckGo",
    "Bandcamp: Suchseite zeigt im neuen Browser Captcha -> nur für diesen Track über Artist-Seite und DuckDuckGo":
        "Bandcamp: search page shows a captcha in the new browser -> this track only via the artist page and DuckDuckGo",
    "Bandcamp: erst {url} (Cookie für die Suchseite), dann die Suche":
        "Bandcamp: loading {url} first (cookie for the search page), then searching",
    "Bandcamp: Suchseite nach HTTP-Fehler gesperrt -> suche über Artist-Seite und DuckDuckGo":
        "Bandcamp: search page blocked after an HTTP error -> searching via the artist page and DuckDuckGo",
    "Bandcamp: Suchseite zeigt Captcha, Artist ohne Bandcamp-Adresse (kein Vorab-Besuch) -> nur für diesen Track über Artist-Seite und DuckDuckGo":
        "Bandcamp: search page shows a captcha, artist has no Bandcamp address (no pre-visit) -> this track only via the artist page and DuckDuckGo",
    "Bandcamp: Suchseite zeigt weder Treffer noch „keine Treffer“ ({title}) -> nur für diesen Track über Artist-Seite und DuckDuckGo":
        "Bandcamp: search page shows neither results nor \"no results\" ({title}) -> this track only via the artist page and DuckDuckGo",
    "Bandcamp: Suchseite nicht nutzbar, Ersatzweg ohne Fund -> Suche unvollständig":
        "Bandcamp: search page unusable, fallback found nothing -> search incomplete",
    "Bandcamp: {n} Suchtreffer mit anderer Remix-Identität übersprungen":
        "Bandcamp: skipped {n} search results with a different remix identity",
    "Bandcamp: mehr als {n} passende Kandidaten, Suche unvollständig":
        "Bandcamp: more than {n} matching candidates, search incomplete",
    "Prüfe Bandcamp (Selenium): {url}": "Checking Bandcamp (Selenium): {url}",
    "Bandcamp: Titel viel zu lang / offensichtlich falsch": "Bandcamp: title far too long / obviously wrong",
    "Bandcamp: Titel passt nicht: {title}": "Bandcamp: title does not match: {title}",
    "Bandcamp: {n} Suchtreffer mit anderem Titel übersprungen":
        "Bandcamp: skipped {n} search results with a different title",
    "Bandcamp: Titel passt nur ohne Zusatz ohne Aussage, Suche unvollständig: {title}":
        "Bandcamp: title only matches without a meaningless addition, search incomplete: {title}",
    "Bandcamp: kein Artist auf der Seite ermittelbar -> verworfen":
        "Bandcamp: no artist found on the page -> discarded",
    "Bandcamp: Artist passt nicht: BC={bc} SP={sp}": "Bandcamp: artist does not match: BC={bc} SP={sp}",
    "Bandcamp: Remix-Identität passt nicht": "Bandcamp: remix identity does not match",
    "Bandcamp: Nicht länger": "Bandcamp: not longer",
    "Bandcamp Fehler: {err}": "Bandcamp error: {err}",
    "Bandcamp Kandidaten: {n}": "Bandcamp candidates: {n}",
    "Bandcamp Seite: {url}": "Bandcamp page: {url}",
    "  -> HTTP {status}, Suche unvollständig": "  -> HTTP {status}, search incomplete",
    "  -> Captcha statt Seite, Suche unvollständig": "  -> captcha instead of the page, search incomplete",
    "Bandcamp: Konnte trackTitle nicht finden": "Bandcamp: could not find trackTitle",
    "Bandcamp: andere Fassung: {title}": "Bandcamp: different version: {title}",
    "Bandcamp: Länge nicht lesbar, Suche unvollständig": "Bandcamp: length unreadable, search incomplete",
    # Beatport
    "Beatport Suche: {query}": "Beatport search: {query}",
    "Beatport Fallback-Suche: {query}": "Beatport fallback search: {query}",
    "Beatport Release-Fallback-Suche: {query}": "Beatport release fallback search: {query}",
    "Beatport Releases nach Artist-Filter (cap {cap}): {n}": "Beatport releases after the artist filter (cap {cap}): {n}",
    "Beatport: kein exakter Titel": "Beatport: no exact title",
    "BP: Instrumental/Acapella passt nicht (sp={sp} bp={bp})": "BP: instrumental/acapella does not match (sp={sp} bp={bp})",
    "BP: Variante passt nicht (sp={sp} bp={bp}) -> kein Ersatz":
        "BP: variant does not match (sp={sp} bp={bp}) -> no replacement",
    "BP: Remix-Author '{mix}' passt nicht zu Spotify Artists": "BP: remix author '{mix}' does not match the Spotify artists",
    "BP: Mix passt nicht zu Spotify": "BP: mix does not match Spotify",
    "BP: Richtiger Track aber nicht länger -> kein Ersatz": "BP: right track but not longer -> no replacement",
    "Beatport: kein Upgrade": "Beatport: no upgrade",
    "Beatport: Token vom Server abgelehnt — versuche Refresh": "Beatport: token rejected by the server — trying a refresh",
    "Beatport (Releases): Token vom Server abgelehnt — versuche Refresh":
        "Beatport (releases): token rejected by the server — trying a refresh",
    "Beatport (Release {release} Tracks): existiert nicht mehr (HTTP {status})":
        "Beatport (release {release} tracks): no longer exists (HTTP {status})",
    "BP: Mix-Typ inkompatibel: sp={sp} bp={bp}": "BP: mix type incompatible: sp={sp} bp={bp}",
    # Beatport-Login
    "Beatport Auth: Token-Cache nicht schreibbar: {err}": "Beatport auth: token cache not writable: {err}",
    "Beatport Auth: Refresh fehlgeschlagen ({status}): {text}": "Beatport auth: refresh failed ({status}): {text}",
    "Beatport Auth: Token refresht": "Beatport auth: token refreshed",
    "Beatport: Suche antwortet {status} — Beatport ruht {sec} s": "Beatport: search answered {status} — Beatport rests for {sec} s",
    "BP: Länge nicht lesbar, Suche unvollständig": "BP: length unreadable, search incomplete",
    "BP: andere Zusammenarbeit [{artists}] -> kein Ersatz": "BP: different collaboration [{artists}] -> no replacement",
    "BP: anderer Artist (Namensvetter) [{artists}] -> kein Ersatz": "BP: different artist (namesake) [{artists}] -> no replacement",
    "BP: Kandidat zu lang ({sec}s) -> kein Ersatz": "BP: candidate too long ({sec}s) -> no replacement",
    "BP: Vorbestellung – erscheint am {day}": "BP: pre-order – out on {day}",
    "BP: Vorbestellung – noch nicht erschienen": "BP: pre-order – not released yet",
    "Beatport (Release {release} Tracks): mehr als {pages} Seiten, Trackliste unvollständig": "Beatport (release {release} tracks): more than {pages} pages, track list incomplete",
    "Beatport: Antwort ohne lesbare Tracks: {data}": "Beatport: answer without readable tracks: {data}",
    "Beatport (Releases): Antwort ohne lesbare Releases: {data}": "Beatport (releases): answer without readable releases: {data}",
    "Beatport Auth: kein Username/Passwort konfiguriert — Beatport-Suche deaktiviert. "
    "Trage 'beatport_username' und 'beatport_password' in den Settings ein.":
        "Beatport auth: no username/password configured — Beatport search turned off. "
        "Enter 'beatport_username' and 'beatport_password' in the settings.",
    "Beatport Auth: Login fehlgeschlagen ({status}): {detail}": "Beatport auth: login failed ({status}): {detail}",
    "Hinweis: Beatport will den Beatport-Username (oder die E-Mail, "
    "mit der du dich auf beatport.com einloggst) und das dazugehoerige "
    "Passwort. Pruefe in den Settings, ob beide Felder exakt deinem "
    "Login auf https://www.beatport.com entsprechen.":
        "Note: Beatport wants the Beatport username (or the e-mail you sign in to beatport.com with) "
        "and its password. Check in the settings that both fields exactly match your login on "
        "https://www.beatport.com.",
    "Beatport Auth: Login antwortete nicht erwartet: {data}": "Beatport auth: unexpected login answer: {data}",
    "Beatport Auth: Authorize lieferte kein Redirect ({status}): {text}":
        "Beatport auth: authorize returned no redirect ({status}): {text}",
    "Beatport Auth: kein Code in Redirect-Location: {location}": "Beatport auth: no code in the redirect location: {location}",
    "Beatport Auth: Token-Tausch fehlgeschlagen ({status}): {text}": "Beatport auth: token exchange failed ({status}): {text}",
    "Beatport Auth: Login erfolgreich (Authorization Code Flow)": "Beatport auth: login successful (authorization code flow)",
    "Beatport Auth: keine weiteren Login-Versuche in diesem Lauf": "Beatport auth: no further login attempts in this run",
    "Beatport Auth: Beatport antwortet {status} — Anmeldung ruht {sec} s":
        "Beatport auth: Beatport answers {status} — sign-in paused for {sec} s",
    # Blackreaper
    "Prüfe Blackreaper: {url}": "Checking Blackreaper: {url}",
    "Blackreaper: {n} Suchtreffer ohne den Titel im Link übersprungen":
        "Blackreaper: skipped {n} search results without the title in their link",
    "Blackreaper: zu viele Anfragen (HTTP 429) – nicht mehr geprüfte Kandidaten: {n}":
        "Blackreaper: too many requests (HTTP 429) – candidates no longer checked: {n}",
    "Blackreaper: kein Produkt-Titel auf der Seite": "Blackreaper: no product title on the page",
    "Blackreaper: Artist passt nicht (Produkt-Titel: {title})": "Blackreaper: artist does not match (product title: {title})",
    "Blackreaper: Titel passt nicht ({title})": "Blackreaper: title does not match ({title})",
    "Blackreaper: Remix-Identitaet passt nicht": "Blackreaper: remix identity does not match",
    "Blackreaper Upgrade (Extended gefunden): {url}": "Blackreaper upgrade (extended found): {url}",
    "Blackreaper: Spotify ist bereits Extended": "Blackreaper: Spotify is already extended",
    "Blackreaper: Keine Extended-Version gefunden": "Blackreaper: no extended version found",
    # Hardtunes
    "Hardtunes Search-Fehler: {err}": "Hardtunes search error: {err}",
    "Prüfe Hardtunes: {url}": "Checking Hardtunes: {url}",
    "Hardtunes: Titel passt nicht": "Hardtunes: title does not match",
    "Hardtunes: Artist nicht im Titel": "Hardtunes: artist not in the title",
    "Hardtunes: Remix-Identitaet passt nicht": "Hardtunes: remix identity does not match",
    "Hardtunes: nicht länger": "Hardtunes: not longer",
    # Hypeddit
    "DDG Treffer gesamt: {n}": "DDG hits in total: {n}",
    "Hypeddit Suche: {query}": "Hypeddit search: {query}",
    "Kandidaten nach URL-Filter: {n}": "Candidates after the URL filter: {n}",
    "  -> keine Track-Seite": "  -> not a track page",
    "  -> kein Free Download": "  -> no free download",
    "  -> Duplikat ({uid})": "  -> duplicate ({uid})",
    "  -> Fehler: {err}": "  -> error: {err}",
    "Exakter Match: {url}": "Exact match: {url}",
    "Strict Match (Remixer als Artist): {url}": "Strict match (remixer as artist): {url}",
    "Strict Match (Collab-Credit im Titel): {url}": "Strict match (collab credit in the title): {url}",
    "Kein Match für: {artist} - {title}": "No match for: {artist} - {title}",
    "Hypeddit Gate-URL existiert nicht mehr (HTTP {status}): {url}": "Hypeddit gate URL no longer exists (HTTP {status}): {url}",
    "Hypeddit Gate-URL Fehler ({url}): {err}": "Hypeddit gate URL error ({url}): {err}",
    "Hypeddit Free-Download-Gate via SoundCloud bestätigt: {url}": "Hypeddit free download gate confirmed via SoundCloud: {url}",
    "Hypeddit Gate-URL ohne erkennbaren Free Download: {url}": "Hypeddit gate URL without a recognizable free download: {url}",
    "Hypeddit: Gate kürzer als das Original ({gate}s < {sp}s): {url}": "Hypeddit: gate shorter than the original ({gate}s < {sp}s): {url}",
    "Hypeddit: Gate zu lang ({gate}s): {url}": "Hypeddit: gate too long ({gate}s): {url}",
    "Bandcamp: Kandidat zu lang: {title} ({sec}s)": "Bandcamp: candidate too long: {title} ({sec}s)",
    "Hardtunes: Kandidat zu lang: {title} ({sec}s)": "Hardtunes: candidate too long: {title} ({sec}s)",
    "Bandcamp: Suchseite ohne Treffer und nicht als Suchseite erkennbar ({title}), Suche unvollständig": "Bandcamp: search page without results and not recognisable as a search page ({title}), search incomplete",
    "Blackreaper: Suchseite ohne Treffer und ohne Leer-Hinweis ({title}), Suche unvollständig": "Blackreaper: search page without results and without a no-results notice ({title}), search incomplete",
    "Hardtunes: Suchseite ohne Treffer und ohne Seitenrahmen ({title})": "Hardtunes: search page without results and without the page frame ({title})",
    "Hypeddit lieferte eine Seite ohne Gate-Daten und ohne Hypeddit-Rahmen": "Hypeddit returned a page without gate data and without the Hypeddit frame",
    "Hypeddit lieferte eine leere Seite": "Hypeddit returned an empty page",
    "Hypeddit lieferte eine Cloudflare-Zwischenseite": "Hypeddit returned a Cloudflare challenge page",
    "Hypeddit Gate-Seite ohne lesbare Gate-Daten (Seitenaufbau geändert?)": "Hypeddit gate page without readable gate data (page layout changed?)",
    "Hypeddit Gate-Seiten mit Free Download (vor Abgleich): {n}": "Hypeddit gate pages with free download (before matching): {n}",
    "  -> Hypeddit blockt oder antwortet nicht, restliche Kandidaten übersprungen": "  -> Hypeddit is blocking or not responding, remaining candidates skipped",
    "  -> exakter Treffer, restliche Kandidaten übersprungen": "  -> exact match, remaining candidates skipped",
    "{prefix} Hypeddit blockt, Websuche übersprungen": "{prefix} Hypeddit is blocking, web search skipped",
    # Websuche mit Versuchen und Ruhe (Audit 04.12.2026, WS-01)
    "Websuche: Versuch {i} von {n} ohne Ergebnis ({reason})": "Web search: attempt {i} of {n} without result ({reason})",
    "keine Treffer": "no results",
    "nur Lexikon-Treffer (Web-Suchmaschinen gedrosselt?)": "only encyclopedia results (web search engines throttled?)",
    "Websuche: {n} Suchen in Folge ohne Antwort, Websuche ruht {sec} s": "Web search: {n} searches in a row without an answer, web search rests for {sec} s",
    "Websuche ruht noch {sec} s, Suche unvollständig": "Web search rests for another {sec} s, search incomplete",
    "Websuche ruht, Prüfsuche läuft, Suche unvollständig": "Web search rests, probe search running, search incomplete",
    "Websuche antwortet wieder, Ruhe beendet": "Web search answers again, rest ended",
    "Hypeddit Gate-URL nicht gegen den Track prüfbar: {url}": "Hypeddit gate URL cannot be checked against the track: {url}",
    "Hypeddit Gate-URL gehört zu einem anderen Track ({artist} - {title}): {url}": "Hypeddit gate URL belongs to a different track ({artist} - {title}): {url}",
    # SoundCloud
    "SoundCloud Search-Fehler: {err}": "SoundCloud search error: {err}",
    "SoundCloud Parse-Fehler ({url}): {err}": "SoundCloud parse error ({url}): {err}",
    "SoundCloud: Titel passt nicht": "SoundCloud: title does not match",
    "SoundCloud: Artist passt nicht": "SoundCloud: artist does not match",
    "SoundCloud: Remix passt nicht": "SoundCloud: remix does not match",
    "SoundCloud: kein direkter Download — Free-Download-Gate erkannt, an Hypeddit übergeben":
        "SoundCloud: no direct download — free download gate found, handed to Hypeddit",
    "SoundCloud: kein Download": "SoundCloud: no download",
    "SoundCloud: direkter Free Download bestaetigt": "SoundCloud: direct free download confirmed",
    "SoundCloud: Gate erkannt ({gate}) — Gate-URL gemerkt: {url}": "SoundCloud: gate found ({gate}) — gate URL noted: {url}",
    "SoundCloud: externer Free-Download via purchase_title={title}": "SoundCloud: external free download via purchase_title={title}",
    "SoundCloud: Free-Download erkannt via Track-Titel ({title})": "SoundCloud: free download found via the track title ({title})",
    "SoundCloud: kein Free Download in hydration": "SoundCloud: no free download in the hydration data",
    "SoundCloud: hydration nicht parsebar, prüfe Buttons": "SoundCloud: hydration data not parsable, checking the buttons",
    "SoundCloud: kein Free Download erkannt": "SoundCloud: no free download found",
    "SoundCloud: andere Fassung": "SoundCloud: different version",
    "SoundCloud: abgebrochen (Stop)": "SoundCloud: cancelled (stop)",
    "SoundCloud: Upload kürzer als das Original ({sc}s < {sp}s)": "SoundCloud: upload shorter than the original ({sc}s < {sp}s)",
    "SoundCloud: Upload zu lang ({sc}s) -> kein Download dieses Tracks": "SoundCloud: upload too long ({sc}s) -> not a download of this track",
    "SoundCloud-Suchseite nicht gerendert oder gesperrt": "SoundCloud search page not rendered or blocked",
    "SoundCloud-Suchseite ohne Treffer und ohne Leer-Hinweis": "SoundCloud search page shows no results and no empty-result notice",
    "SoundCloud-Trackseite ohne Hydration-Daten (nicht geladen oder gesperrt)":
        "SoundCloud track page without hydration data (not loaded or blocked)",
    "SoundCloud-Trackseite: Hydration-Daten nicht lesbar ({err})":
        "SoundCloud track page: hydration data not readable ({err})",
    "SoundCloud-Trackseite ohne Titel (h1) — nicht gerendert oder gesperrt":
        "SoundCloud track page without a title (h1) — not rendered or blocked",
    "SC HYDRATION: window.__sc_hydration nicht gefunden": "SC HYDRATION: window.__sc_hydration not found",
    # Spotify-Suche
    "Spotify Suche: {query}": "Spotify search: {query}",
    "Spotify: keine Suchergebnisse": "Spotify: no search results",
    "Spotify: Antwort ohne lesbare Trefferliste: {data}": "Spotify: answer without a readable result list: {data}",
    "Spotify Treffer: {n}": "Spotify hits: {n}",
    "Spotify: Version passt nicht: {title}": "Spotify: version does not match: {title}",
    "Spotify: keine laengere Version (gleicher Mix)": "Spotify: no version longer than this one (same mix)",
    "Spotify: Such-Exception: {err}": "Spotify: search exception: {err}",
    "Spotify: Kandidat zu lang: {title} ({sec}s)": "Spotify: candidate too long: {title} ({sec}s)",
    # Selenium / Firefox (shops/utils.py)
    "Firefox-Update erkannt - warte auf Abschluss statt abzubrechen ...":
        "Firefox update detected - waiting for it to finish instead of giving up ...",
    "Warten auf Firefox-Update abgebrochen (Stop).": "Waiting for the Firefox update cancelled (Stop).",
    "Firefox-Update abgeschlossen (~{s}s) - starte Browser erneut.": "Firefox update finished (~{s}s) - starting the browser again.",
    "Firefox-Update laeuft nach {s}s noch - letzter Versuch.": "Firefox update still running after {s}s - last attempt.",
    "Selenium-Slots zurueckgesetzt (max {n})": "Selenium slots reset (max {n})",
    "Kein Selenium-Slot verfügbar (max {n} gleichzeitig)": "No Selenium slot available (max {n} at a time)",
    "Firefox ist nicht installiert. Bitte von "
    "https://www.mozilla.org/firefox/ herunterladen und installieren — "
    "die Shop-Suche basiert auf Selenium + Firefox.":
        "Firefox is not installed. Please download and install it from "
        "https://www.mozilla.org/firefox/ — the shop search is based on Selenium + Firefox.",

    # ------------------------------------------------------------------
    # Auto-Cue-Bruecke (core/autocue_bridge.py, ueber _tr): technische
    # Details hinter "Auto-Cue-Fehler: ..." im Log
    # ------------------------------------------------------------------
    "Auto-Cue ist in den Einstellungen ausgeschaltet": "Auto-Cue is turned off in the settings",
    "Besitzerdatei {file} fehlt oder ist unbrauchbar – der alte autocue-Ordner {path} wird ohne sie nicht gestartet":
        "owner file {file} is missing or unusable – the old autocue folder {path} is not started without it",
    "autocue nicht gefunden: {path}": "autocue not found: {path}",
    "mitgeliefertes autocue fehlt ({path})": "bundled autocue missing ({path})",
    "kein Python-Interpreter für autocue gefunden": "no Python interpreter found for autocue",
    "im Python der App fehlen Pakete für autocue: {names}": "the app's Python lacks packages for autocue: {names}",
    "autocue {sub}: {reason} ohne Abbruch (Exit {code})": "autocue {sub}: {reason} although nothing was cancelled (exit {code})",
    "unbekanntes Ergebnisformat {schema} (erwartet {expected})": "unknown result format {schema} (expected {expected})",
    "autocue {sub} antwortete nicht innerhalb von {s} s": "autocue {sub} did not answer within {s} s",
    "autocue {sub} antwortete nicht innerhalb von {s} s – nicht beendet, es läuft womöglich weiter":
        "autocue {sub} did not answer within {s} s – not stopped, it may still be running",
    "autocue {sub} abgebrochen": "autocue {sub} cancelled",
    "autocue {sub}: Ergebnisdokument unlesbar (Exit {code})": "autocue {sub}: result document unreadable (exit {code})",
    "autocue kennt den Befehl {sub} (noch) nicht": "autocue does not know the command {sub} (yet)",
    "autocue {sub} endete mit Exit {code} ohne Ergebnisdokument": "autocue {sub} ended with exit {code} without a result document",
    "autocue {sub} endete ohne Ergebnisdokument (Exit {code})": "autocue {sub} ended without a result document (exit {code})",
    " – der Prozess (PID {pid}) reagiert nicht und läuft womöglich weiter":
        " – the process (PID {pid}) does not respond and may still be running",
    "Arbeitsordner {path} liegt im autocue-Ordner – dort schreibt MusicAutomate nicht":
        "work folder {path} is inside the autocue folder – MusicAutomate does not write there",
    "Arbeitsordner {path} nicht anlegbar ({err})": "work folder {path} cannot be created ({err})",
    "Dateiliste nicht schreibbar ({err})": "file list not writable ({err})",
    "autocue nicht startbar: {err}": "autocue cannot be started: {err}",
    "ungültiges max_tracks: {value}": "invalid max_tracks: {value}",
    "ungültige Lauf-ID: {run}": "invalid run ID: {run}",
    "ungültige Modellversion: {version}": "invalid model version: {version}",
    "kein Library-Ordner angegeben": "no library folder given",
    # Deutung von "nicht verfügbar" bei der Einrichtung (core/autocue_setup.py)
    "autocue hat den Aufruf abgelehnt (Aufruffehler)": "autocue rejected the call (usage error)",
    "dieses autocue kann kein eigenes Modell bauen – in den Einstellungen das Ordnerfeld leeren, um das mitgelieferte zu benutzen":
        "this autocue cannot build its own model – clear the folder field in Settings to use the bundled one",
    # Einrichtungs-Dialog (core/autocue_setup.py, gui/widgets/autocue_setup_dialog.py)
    "Auto-Cue einrichten": "Set up Auto-Cue",
    "Schritt {n} von {total}: {name}": "Step {n} of {total}: {name}",
    "Voraussetzungen": "Requirements",
    "Library prüfen": "Check library",
    "Modell bauen": "Build model",
    "Ergebnis": "Result",
    "Zurück": "Back",
    "Weiter": "Next",
    "Wartet auf Auto-Cue …": "Waiting for Auto-Cue …",
    "autocue hat abgelehnt: {reason}": "autocue refused: {reason}",
    "Auto-Cue setzt gerade Cues (die Schreibsperre ist belegt) – später erneut versuchen.":
        "Auto-Cue is setting cues right now (the write lock is taken) – try again later.",
    "Auto-Cue kann seinen Zustandsordner {path} nicht lesen oder beschreiben – Speicherplatz und Zugriffsrechte prüfen.":
        "Auto-Cue cannot read or write its state folder {path} – check free space and access permissions.",
    "Auto-Cue kann seinen Zustandsordner nicht lesen oder beschreiben – Speicherplatz und Zugriffsrechte prüfen.":
        "Auto-Cue cannot read or write its state folder – check free space and access permissions.",
    "Es läuft schon ein Bau – sein Fortschritt wird angezeigt.": "A build is already running – its progress is shown.",
    "Einstellung nicht gespeichert: {err}": "Setting not saved: {err}",
    # ... Schritt 1: Pflichtsatz (04.12.2026) und Voraussetzungen
    "Training ohne Grafikkarte wird nicht empfohlen.": "Training without a graphics card is not recommended.",
    "Der Bau des Modells rechnet auf einer NVIDIA-Grafikkarte; ohne sie läuft er auf dem Prozessor und dauert deutlich länger (Messwerte in der Anleitung). Gemeint ist eine NVIDIA-Karte – andere Grafikkarten kann das Training nicht nutzen.":
        "Building the model computes on an NVIDIA graphics card; without one it runs on the processor and takes considerably longer (measurements in the guide). This means an NVIDIA card – training cannot use other graphics cards.",
    "Trotzdem ohne Grafikkarte bauen (nicht empfohlen)": "Build without a graphics card anyway (not recommended)",
    "Auto-Cue lernt aus DEINEN von Hand gesetzten Serato-Cues und schlägt für neue Tracks Cues vor. Es braucht MP3s, die Serato analysiert hat. Nur EIN Rechner je Library darf Cues schreiben. Der Bau des Modells läuft im Hintergrund weiter, auch wenn dieses Fenster zu ist.":
        "Auto-Cue learns from the Serato cues YOU set by hand and suggests cues for new tracks. It needs MP3s that Serato has analysed. Only ONE computer per library may write cues. Building the model continues in the background, even when this window is closed.",
    "Python:": "Python:",
    "Pakete:": "Packages:",
    "ffmpeg:": "ffmpeg:",
    "Grafikkarte:": "Graphics card:",
    "Gerät:": "Device:",
    "Python {version}": "Python {version}",
    "Python {version} – Auto-Cue braucht Python {minimum} oder neuer; die App selbst läuft weiter.":
        "Python {version} – Auto-Cue needs Python {minimum} or newer; the app itself keeps working.",
    "alle vorhanden": "all present",
    "es fehlen: {names}": "missing: {names}",
    "keine NVIDIA-Grafikkarte gefunden": "no NVIDIA graphics card found",
    "{name} – Treiber {driver}": "{name} – driver {driver}",
    "{name} – {gb} GB Grafikspeicher, Treiber {driver}": "{name} – {gb} GB graphics memory, driver {driver}",
    "noch nicht prüfbar – wird nach der Installation geprüft":
        "cannot be checked yet – checked after the installation",
    "nicht prüfbar – Auto-Cue braucht Python {minimum} oder neuer":
        "cannot be checked – Auto-Cue needs Python {minimum} or newer",
    "konnte nicht geprüft werden: {err}": "could not be checked: {err}",
    "die Geräteprüfung von Auto-Cue ist abgestürzt": "Auto-Cue's device check crashed",
    "die Geräteprüfung von Auto-Cue hat nicht rechtzeitig geantwortet":
        "Auto-Cue's device check did not answer in time",
    "Gerät erneut prüfen": "Check device again",
    "wird geprüft …": "checking …",
    "unbekannt – ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau":
        "unknown – whether a graphics card is used only shows during the build",
    "Bau nutzt die Grafikkarte {name}": "Build uses the graphics card {name}",
    "Bau würde OHNE Grafikkarte laufen: {reason}": "Build would run WITHOUT a graphics card: {reason}",
    "Das installierte torch ist die Variante ohne Grafikkarten-Unterstützung.":
        "The installed torch is the variant without graphics card support.",
    "Keine nutzbare NVIDIA-Grafikkarte gefunden (keine Karte, oder der NVIDIA-Treiber fehlt oder ist zu alt).":
        "No usable NVIDIA graphics card found (no card, or the NVIDIA driver is missing or too old).",
    "Die Grafikkarte wird von der installierten torch-Variante nicht unterstützt oder der Treiber meldet einen Fehler: {detail}":
        "The graphics card is not supported by the installed torch variant, or the driver reports an error: {detail}",
    "Der Grafikspeicher ist gerade belegt (zum Beispiel durch ein Spiel oder ein anderes Programm). Schließe es und prüfe erneut.":
        "The graphics memory is in use right now (for example by a game or another program). Close it and check again.",
    "torch fehlt": "torch is missing",
    "NVIDIA-Treiber aktualisieren ({driver} oder neuer), dann erneut prüfen.":
        "Update the NVIDIA driver ({driver} or newer), then check again.",
    "Installiert wird die Variante für ältere Karten und Treiber. Ein aktueller NVIDIA-Treiber ({driver} oder neuer) erlaubt die neuere Variante.":
        "The variant for older cards and drivers will be installed. A current NVIDIA driver ({driver} or newer) allows the newer variant.",
    "Installiert wird die Variante für ältere Karten.": "The variant for older cards will be installed.",
    "Ohne NVIDIA-Grafikkarte installiert Auto-Cue die Variante für den Prozessor – nur mit dem Häkchen.":
        "Without an NVIDIA graphics card Auto-Cue installs the processor variant – only with the checkbox.",
    "Fehlendes installieren": "Install missing",
    "Fehlendes installieren (mit Grafikkarten-Unterstützung, lädt rund {gb} GB)":
        "Install missing (with graphics card support, downloads about {gb} GB)",
    "Fehlendes installieren (ohne Grafikkarte – nicht empfohlen)":
        "Install missing (without graphics card – not recommended)",
    "Grafikkarten-Unterstützung installieren (ersetzt das vorhandene torch, lädt rund {gb} GB)":
        "Install graphics card support (replaces the existing torch, downloads about {gb} GB)",
    "Größen: Stand {date}": "Sizes: as of {date}",
    "ffmpeg installieren": "Install ffmpeg",
    "Laden abbrechen": "Cancel download",
    "Prüfung fehlgeschlagen: {err}": "Check failed: {err}",
    "Während Auto-Cue arbeitet (Bau, Cues setzen), wird nichts installiert.":
        "Nothing is installed while Auto-Cue is working (build, setting cues).",
    "Während Auto-Cue das Gerät prüft, wird nichts installiert – danach erneut versuchen.":
        "Nothing is installed while Auto-Cue is checking the device – try again afterwards.",
    "Während Auto-Cue prüft, ob neu gelernt wird, wird nichts installiert – danach erneut versuchen.":
        "Nothing is installed while Auto-Cue is checking whether to learn again – try again afterwards.",
    "torch ersetzen?": "Replace torch?",
    "Das vorhandene torch wird durch die Variante mit Grafikkarten-Unterstützung ersetzt (lädt rund {gb} GB). Fortfahren?":
        "The existing torch will be replaced by the variant with graphics card support (downloads about {gb} GB). Continue?",
    "Lade Pakete … (abbrechbar, es wird noch nichts installiert; Schließen des Fensters bricht das Laden ab)":
        "Downloading packages … (can be cancelled, nothing is installed yet; closing the window cancels the download)",
    "Installiere … (nicht abbrechbar – bitte warten, bis es fertig ist)":
        "Installing … (cannot be cancelled – please wait until it is done)",
    "Installiert.": "Installed.",
    "Installieren fehlgeschlagen: {err}": "Installation failed: {err}",
    "Laden abgebrochen – es wurde nichts installiert.": "Download cancelled – nothing was installed.",
    "Laden fehlgeschlagen – es wurde nichts installiert. Häufige Ursachen: keine Internetverbindung; oder für diese Python-Version gibt es von einem der Pakete noch kein fertiges Paket – dann eine andere Python-Version ab {minimum} benutzen. Die Befehle zum Installieren von Hand stehen in der Anleitung.":
        "Download failed – nothing was installed. Common causes: no internet connection; or one of the packages has no ready-made package for this Python version yet – then use another Python version from {minimum}. The commands for installing by hand are in the guide.",
    "Installieren fehlgeschlagen – die geladenen Pakete bleiben liegen, du kannst es erneut versuchen.":
        "Installation failed – the downloaded packages are kept, you can try again.",
    "Kein Neustart der App nötig: Auto-Cue läuft jedes Mal in einem frischen Prozess.":
        "No app restart needed: Auto-Cue runs in a fresh process every time.",
    "Installiere ffmpeg …": "Installing ffmpeg …",
    "ffmpeg installiert.": "ffmpeg installed.",
    "ffmpeg konnte nicht installiert werden – Details oben.": "ffmpeg could not be installed – details above.",
    "Die Installation läuft – bitte warten, bis sie fertig ist (jetzt nicht mehr abbrechbar).":
        "The installation is running – please wait until it is done (it can no longer be cancelled).",
    # ... Schritt 2: Library
    "Library-Ordner:": "Library folder:",
    "Library-Ordner wählen": "Choose library folder",
    "Anderen Ordner wählen …": "Choose another folder …",
    "(kein Ordner gewählt)": "(no folder chosen)",
    "Die Wahl wird auch als Library-Ordner der App gespeichert (Ziel des Exports).":
        "The choice is also saved as the app's library folder (the export target).",
    "Prüfung abbrechen": "Cancel check",
    "Library wird geprüft …": "Checking library …",
    "Library wird geprüft … (Schließen des Fensters bricht die Prüfung ab)":
        "Checking library … (closing the window cancels the check)",
    "Dateien werden gesucht …": "Looking for files …",
    "Prüfung abgebrochen.": "Check cancelled.",
    "Erst Schritt 1 abschließen: es fehlen noch Voraussetzungen.":
        "Finish step 1 first: requirements are still missing.",
    "Die Library ist bereit: {n} Lernbeispiele.": "The library is ready: {n} learning examples.",
    "{n} MP3s": "{n} MP3s",
    "{n} MP3": "{n} MP3",
    "davon {n} von Serato analysiert": "{n} of them analysed by Serato",
    "davon {n} mit Hot Cues": "{n} of them with hot cues",
    "davon {n} Lernbeispiel (mindestens ein Cue auf einem Taktanfang von Seratos Raster)":
        "{n} of them a learning example (at least one cue on a bar start of Serato's grid)",
    "davon {n} Lernbeispiele (mindestens ein Cue auf einem Taktanfang von Seratos Raster)":
        "{n} of them learning examples (at least one cue on a bar start of Serato's grid)",
    "{n} Cues auf einem Taktanfang, {off} daneben": "{n} cues on a bar start, {off} off the beat",
    "{n} Cue auf einem Taktanfang, {off} daneben": "{n} cue on a bar start, {off} off the beat",
    "{n} Cues auf einem Taktanfang": "{n} cues on a bar start",
    "{n} Cue auf einem Taktanfang": "{n} cue on a bar start",
    "benannte End-Cues: {list}": "named end cues: {list}",
    "häufigste Cue-Namen: {list}": "most common cue names: {list}",
    "{n} nur mit Cues von Auto-Cue (zählen nicht als Handarbeit)":
        "{n} only with cues from Auto-Cue (do not count as handwork)",
    "{n} in ausgeschlossenen Ordnern": "{n} in excluded folders",
    "{n} nicht lesbar": "{n} unreadable",
    "{n} Datei in einem anderen Format ({list}) bleibt außen vor – Auto-Cue kann nur MP3":
        "{n} file in another format ({list}) is left out – Auto-Cue can only do MP3",
    "{n} Dateien in anderen Formaten ({list}) bleiben außen vor – Auto-Cue kann nur MP3":
        "{n} files in other formats ({list}) are left out – Auto-Cue can only do MP3",
    "Zu wenige Lernbeispiele: {n}, nötig sind mindestens {minimum}. Setze in Serato von Hand Cues in mehr Tracks (auf Taktanfänge). Das ist nur die technische Untergrenze – mehr Beispiele geben ein besseres Modell; wie viele es für ein gutes braucht, ist nicht gemessen.":
        "Too few learning examples: {n}, at least {minimum} are needed. Set cues by hand in Serato in more tracks (on bar starts). This is only the technical minimum – more examples give a better model; how many a good one needs has not been measured.",
    "Deine Cues sitzen meist nicht auf einem Taktanfang von Seratos Raster – Auto-Cue lernt nur Cues auf Taktanfängen. Prüfe in Serato das Raster der Tracks.":
        "Your cues mostly do not sit on a bar start of Serato's grid – Auto-Cue only learns cues on bar starts. Check the tracks' grid in Serato.",
    "Diese Library wird schon auf einem anderen Rechner von Auto-Cue beschrieben. Je Library darf das nur EIN Rechner.":
        "This library is already written by Auto-Cue on another computer. Only ONE computer per library may do that.",
    "{reason} – anderen Ordner wählen": "{reason} – choose another folder",
    "Diesen Ordner gibt es nicht – anderen Ordner wählen.": "This folder does not exist – choose another folder.",
    "Auto-Cue baut Modelle nur unter Windows.": "Auto-Cue builds models only on Windows.",
    "Es fehlen noch: {names} – in Schritt 1 installieren.": "Still missing: {names} – install them in step 1.",
    "Die Library ist noch nicht bereit.": "The library is not ready yet.",
    "Serato muss die Tracks analysiert haben (Raster).": "Serato must have analysed the tracks (grid).",
    "Nicht gelernt werden: Farben und Slot-Reihenfolge der Cues, Cue-Namen außer „last 32/24/16“, Loops und Flips. Cues, die ein anderes Werkzeug gesetzt hat, zählen wie deine Handarbeit.":
        "Not learned: colours and slot order of the cues, cue names other than “last 32/24/16”, loops and flips. Cues set by another tool count like your handwork.",
    # ... Schritt 3: Bau
    "Auto-Cue richtet DIESEN Rechner ein und baut das Modell aus {n} Tracks.":
        "Auto-Cue sets up THIS computer and builds the model from {n} tracks.",
    "Auto-Cue schreibt für diese Library nur auf DIESEM Rechner. Auf keinem anderen Rechner setzt Auto-Cue Cues in dieselbe Library.":
        "Auto-Cue writes for this library only on THIS computer. On no other computer does Auto-Cue set cues in the same library.",
    "Das Protokoll, welche Cues von Auto-Cue stammen, liegt je Rechner; ein zweiter Rechner würde mit fremden Auto-Cues lernen und Tracks doppelt anfassen.":
        "The record of which cues come from Auto-Cue is kept per computer; a second computer would learn from foreign Auto-Cues and touch tracks twice.",
    "Auto-Cue schreibt künftig in {path} (bisher {old}).":
        "From now on Auto-Cue writes to {path} (previously {old}).",
    "Der Bau würde ohne Grafikkarte laufen: {reason}": "The build would run without a graphics card: {reason}",
    "Gerät wird geprüft …": "Checking device …",
    "Das Gerät konnte nicht geprüft werden ({err}) – der Bau könnte ohne Grafikkarte laufen.":
        "The device could not be checked ({err}) – the build might run without a graphics card.",
    "Zuerst in Schritt 2 die Library prüfen.": "Check the library in step 2 first.",
    "Ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau.":
        "Whether a graphics card is used only shows during the build.",
    "Serato muss für den Bau nicht geschlossen sein – der Bau liest nur. Erst „Cues setzen“ braucht ein geschlossenes Serato. Der Bau kann je nach Größe der Library und Rechner lange dauern (Messwerte stehen in der Anleitung).":
        "Serato does not have to be closed for the build – the build only reads. Only “Set cues” needs a closed Serato. Depending on the size of the library and the computer, the build can take a long time (measurements are in the guide).",
    "Fortschritt": "Progress",
    "Du kannst das Fenster schließen – der Bau läuft weiter.": "You can close the window – the build keeps running.",
    "Bau abbrechen": "Cancel build",
    "Bau abbrechen?": "Cancel build?",
    "Der Bau hält am nächsten Haltepunkt an; es wird nichts eingeschaltet. Abbrechen?":
        "The build stops at the next checkpoint; nothing is switched on. Cancel?",
    "Der Bau startet …": "The build is starting …",
    "Schritt {n} von {total}: {phase}": "Step {n} of {total}: {phase}",
    "läuft seit {time}": "running for {time}",
    "noch etwa {time}": "about {time} left",
    "{h} h {m} min": "{h} h {m} min",
    "{m} min": "{m} min",
    "mit Grafikkarte": "with graphics card",
    "ohne Grafikkarte – nicht empfohlen": "without graphics card – not recommended",
    "torch ohne Grafikkarten-Unterstützung": "torch without graphics card support",
    "keine nutzbare NVIDIA-Grafikkarte": "no usable NVIDIA graphics card",
    "Grafikkarte nicht nutzbar": "graphics card not usable",
    "Grafikspeicher war beim Start belegt": "graphics memory was in use at the start",
    "ausdrücklich ohne Grafikkarte gestartet": "explicitly started without graphics card",
    "Der Grafikspeicher reichte nicht für alles – ein Teil läuft ohne Grafikkarte und dauert länger.":
        "The graphics memory was not enough for everything – part of it runs without the graphics card and takes longer.",
    "Der Grafikspeicher reichte nicht für alles – ein Teil wurde ohne Grafikkarte gerechnet.":
        "The graphics memory was not enough for everything – part of it was computed without the graphics card.",
    "Der Grafikspeicher reichte nicht für alles – ein Teil sollte ohne Grafikkarte gerechnet werden.":
        "The graphics memory was not enough for everything – part of it was to be computed without the graphics card.",
    "wird beendet …": "stopping …",
    # ... Schritt 4: Ergebnis
    "Noch kein Ergebnis – zuerst ein Modell bauen.": "No result yet – build a model first.",
    "Neues Modell {version}": "New model {version}",
    "gebaut aus {trained} Tracks, geprüft an {held} zurückgehaltenen":
        "built from {trained} tracks, checked on {held} held back",
    "gebaut aus {trained} Tracks": "built from {trained} tracks",
    "{n} Tracks konnten nicht gelesen werden oder hatten nach dem Einlesen keinen Cue auf einem Takt":
        "{n} tracks could not be read or had no cue on a bar after reading",
    "Qualität konnte nicht gemessen werden.": "Quality could not be measured.",
    "Von 100 vorgeschlagenen Cues lagen {p} genau auf einem Takt, auf dem auch du einen gesetzt hast; von 100 deiner Cues wurden {r} getroffen.":
        "Of 100 suggested cues, {p} were exactly on a bar where you had set one too; of 100 of your cues, {r} were hit.",
    "Zum Vergleich die einfache Regel „Cues immer an den häufigsten Stellen“: {p} von 100 bzw. {r} von 100.":
        "For comparison, the simple rule “cues always at the most common spots”: {p} of 100 and {r} of 100.",
    "Vergleich mit der einfachen Regel konnte nicht gemessen werden.":
        "The comparison with the simple rule could not be measured.",
    "Das Modell schlägt im Mittel {p} Cues je Track vor, du hast im Mittel {c} gesetzt.":
        "On average the model suggests {p} cues per track; you set {c} on average.",
    "Der Vorsprung vor der Vergleichsregel ist gesichert.": "The lead over the comparison rule is certain.",
    "Das Modell ist schlechter als die Vergleichsregel – Verwenden wird nicht empfohlen.":
        "The model is worse than the comparison rule – using it is not recommended.",
    "Ein Vorsprung vor der Vergleichsregel ist nicht gesichert.": "A lead over the comparison rule is not certain.",
    "Geprüft an {n} zurückgehaltenen Tracks – bei wenigen Tracks schwanken diese Zahlen stark.":
        "Checked on {n} held-back tracks – with few tracks these numbers vary a lot.",
    "Bisheriges Modell {version}: {p} von 100 bzw. {r} von 100 – gemessen an verschiedenen zurückgehaltenen Tracks, deshalb nur ein Anhalt.":
        "Previous model {version}: {p} of 100 and {r} of 100 – measured on different held-back tracks, so only a rough guide.",
    "Bisheriges Modell {version}: keine gespeicherten Zahlen.": "Previous model {version}: no stored numbers.",
    "Modell zu ungenau – mehr Tracks mit sauberen Cues sammeln und neu bauen.":
        "Model too inaccurate – collect more tracks with clean cues and rebuild.",
    "Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet.": "The build was cancelled. Nothing was switched on.",
    "Es gab zu wenige Tracks mit Cues auf dem Takt – in Serato mehr Tracks cuen und neu bauen.":
        "There were too few tracks with cues on the bar – cue more tracks in Serato and rebuild.",
    "Der Bau wurde unterbrochen (z. B. Rechner neu gestartet) – bitte neu starten.":
        "The build was interrupted (e.g. the computer restarted) – please start it again.",
    "Voraussetzungen fehlen – in Schritt 1 prüfen und installieren.":
        "Requirements are missing – check and install them in step 1.",
    "Der Bau ist fehlgeschlagen.": "The build failed.",
    "Modell verwenden": "Use model",
    "Später entscheiden": "Decide later",
    "Verwenden wird nicht empfohlen – das Modell ist schlechter als die Vergleichsregel.":
        "Using it is not recommended – the model is worse than the comparison rule.",
    "Auto-Cue ist eingeschaltet. So geht es weiter: Tracks im Modul Export in die Library exportieren → Serato analysiert sie → Serato schließen → im Modul Auto-Cue „Cues setzen“.":
        "Auto-Cue is switched on. Next steps: export tracks to the library in the Export module → Serato analyses them → close Serato → “Set cues” in the Auto-Cue module.",
    "Zum vorherigen Modell ({version}) kannst du jederzeit zurück – wie, steht in der Anleitung.":
        "You can go back to the previous model ({version}) at any time – the guide explains how.",

    # ------------------------------------------------------------------
    # Fehlertexte, die im Log landen ("... {err}"): Papierkorb, Tool-
    # Download, MP3Gain, Genre, Bootstrap (29.11.2026)
    # ------------------------------------------------------------------
    "send2trash nicht verfuegbar (Installation fehlgeschlagen; "
    "App-Neustart versucht es erneut)":
        "send2trash not available (installation failed; restarting the app tries again)",
    "send2trash nutzt das Legacy-Backend (pywin32 fehlt) — auf "
    "Netzlaufwerken wuerde das ENDGUELTIG loeschen statt in den "
    "Papierkorb. Bitte 'pip install pywin32' und App neu starten.":
        "send2trash uses the legacy backend (pywin32 is missing) — on network drives that would "
        "delete PERMANENTLY instead of moving to the recycle bin. Please run 'pip install pywin32' "
        "and restart the app.",
    "Nur https-Downloads erlaubt: {url}": "Only https downloads are allowed: {url}",
    "Redirect auf nicht-https abgelehnt: {url}": "Redirect to non-https refused: {url}",
    "Download ueberschreitet das Limit ({n} Bytes): {url}": "Download exceeds the limit ({n} bytes): {url}",
    "SHA256-Mismatch fuer {url}: erwartet {expected}, erhalten {actual}":
        "SHA256 mismatch for {url}: expected {expected}, got {actual}",
    "mp3gain Apply-Output nicht parsebar": "mp3gain apply output not parsable",
    "Datei nicht gefunden: {path}": "File not found: {path}",
    "[bootstrap] Modul '{mod}' ist nicht in der Autoinstall-Allowlist — bitte manuell pruefen/installieren.":
        "[bootstrap] module '{mod}' is not on the auto-install allowlist — please check/install it manually.",
    # Genre-Ergebnis im Log (core/genre_detector.GenreResult.__str__)
    "  (weitere: {genres})": "  (more: {genres})",
    "  (Abfrage unvollständig: {sources})": "  (lookup incomplete: {sources})",
    # Hardtunes/Blackreaper: Fehlerseiten (Audit 30.11.2026)
    "Blackreaper: Shop sperrt Anfragen (HTTP {status}) – nicht mehr geprüfte Kandidaten: {n}":
        "Blackreaper: shop is blocking requests (HTTP {status}) – candidates no longer checked: {n}",
    "Blackreaper: Suchseite meldet HTTP {status}": "Blackreaper: search page returned HTTP {status}",
    "Blackreaper: Suchseite ist eine Bot-Abfrage ({title})": "Blackreaper: search page is a bot check ({title})",
    "Hardtunes: Länge nicht lesbar": "Hardtunes: length not readable",
    "Hardtunes: Suchseite ist eine Bot-Abfrage ({title})": "Hardtunes: search page is a bot check ({title})",
    "Blackreaper: Fassung passt nicht ({title})": "Blackreaper: version does not match ({title})",
    "Hardtunes: Tunes-Seite ist eine Bot-Abfrage ({title})": "Hardtunes: track page is a bot check ({title})",
    "Hardtunes: Fassung passt nicht": "Hardtunes: version does not match",
    # Blackreaper-Varianten, Hardtunes-Artist (Echtlauf 01.12.2026)
    "Blackreaper: Varianten nicht lesbar": "Blackreaper: variants not readable",
    "Blackreaper Upgrade (Variante {variant}): {url}": "Blackreaper upgrade (variant {variant}): {url}",
    # Blackreaper: EPs, Original Mix, Vorfilter (Audit 04.12.2026)
    "Blackreaper Upgrade (EP, Variante {variant}): {url}": "Blackreaper upgrade (EP, variant {variant}): {url}",
    "Blackreaper: EP ohne Kurzfassung des Tracks – Extended-Variante nicht gesichert ({variant})":
        "Blackreaper: EP has no short version of the track – extended variant not confirmed ({variant})",
    "Blackreaper: Original Mix ({n} s) ist vermutlich schon die Langfassung":
        "Blackreaper: original mix ({n} s) is probably already the long version",
    "Hardtunes: Artist passt nicht ({credit})": "Hardtunes: artist does not match ({credit})",
    # Hardtunes: weitere Ergebnisseiten (01.12.2026)
    "Hardtunes: weitere Ergebnisseiten nicht geprüft (Obergrenze {n})": "Hardtunes: further result pages not checked (limit {n})",
    "Hardtunes: Folgeseite leitet unerwartet um (HTTP {status})": "Hardtunes: follow-up result page redirects unexpectedly (HTTP {status})",
    # Hardtunes: Sperre beendet Track und Lauf (Audit 04.12.2026, QU-03)
    "Bot-Abfrage": "bot check",
    "Hardtunes: Sperre ({reason}) – Hardtunes ruht für den Rest des Laufs, nicht mehr geprüfte Kandidaten: {n}":
        "Hardtunes: blocked ({reason}) – Hardtunes rests for the rest of the run, candidates not checked: {n}",
    "Hardtunes: Sperre ({reason}) – Hardtunes ruht für den Rest des Laufs":
        "Hardtunes: blocked ({reason}) – Hardtunes rests for the rest of the run",
    "Hardtunes ruht nach einer Sperre für den Rest des Laufs – Suche unvollständig":
        "Hardtunes rests after a block for the rest of the run – search incomplete",
    # Blackreaper: EP-Kandidat ueber 'variant=', Rast nach Sperre (Audit 04.12.2026, dritte Welle)
    "Blackreaper: {n} Suchtreffer mit passender Variante ohne den Titel im Link als mögliche EP geprüft":
        "Blackreaper: checked {n} search results with a matching variant but without the title in their link as a possible EP",
    "Blackreaper: {n} mögliche EPs über der Obergrenze ({max}) nicht geprüft":
        "Blackreaper: {n} possible EPs above the limit ({max}) not checked",
    "Blackreaper: Abruf ohne Browser abgewiesen (Cloudflare-Prüfseite) – Produktseiten laufen für den Rest des Laufs über den Browser":
        "Blackreaper: request without a browser was rejected (Cloudflare check page) – product pages go through the browser for the rest of the run",
    "Blackreaper: Sperre ({reason}) – Blackreaper ruht für den Rest des Laufs":
        "Blackreaper: blocked ({reason}) – Blackreaper rests for the rest of the run",
    "Blackreaper ruht nach einer Sperre für den Rest des Laufs – Suche unvollständig":
        "Blackreaper rests after a block for the rest of the run – search incomplete",
    # Beatport-Genre fuer die Genre-Abstimmung (find_genre, 15.12.2026)
    "Beatport Genre-Suche: {query}": "Beatport genre search: {query}",
    "Beatport Genre: kein passender Track": "Beatport genre: no matching track",
    "Beatport Genre: Track ohne Genre-Angabe": "Beatport genre: track has no genre",
    "Beatport Genre: {genre}": "Beatport genre: {genre}",
    # Klang-Modell: Client der App (core/genre_sound_client, 15.12.2026)
    "Kein Python-Interpreter für das Klang-Modell gefunden": "No Python interpreter found for the sound model",
    "Geräteprüfung ohne Antwort (Zeitlimit)": "Device check did not answer (time limit)",
    "Geräteprüfung startet nicht: {reason}": "Device check does not start: {reason}",
    "Geräteprüfung ohne Ergebnis (Code {code})": "Device check gave no result (code {code})",
    "Klang-Modell startet nicht ({reason}) – Lauf geht ohne Klang weiter":
        "Sound model does not start ({reason}) – the run continues without sound",
    "Klang-Modell antwortet nicht (Zeitlimit {n} s) – Rest des Laufs ohne Klang":
        "Sound model does not answer (time limit {n} s) – rest of the run without sound",
    "Klang-Modell beendet (Code {code}) – Rest des Laufs ohne Klang":
        "Sound model ended (code {code}) – rest of the run without sound",
    "Klang-Modell beendet – Rest des Laufs ohne Klang": "Sound model ended – rest of the run without sound",
    "Klang-Modell: {name} nicht auswertbar ({reason})": "Sound model: {name} could not be analysed ({reason})",
    "Anfrage ungültig": "invalid request",
    # Klang-Modell: feste Saetze des Kindprozesses in status.json "message" (musicautomate/genre_sound)
    "Modell fertig": "Model ready",
    "Bau abgebrochen": "Build cancelled",
    "Bau wurde unterbrochen": "Build was interrupted",
    "Arbeitsspeicher reicht nicht": "Not enough memory",
    "Kein Speicherplatz mehr frei": "No disk space left",
    "Zu wenige lesbare Beispiele: mindestens zwei Genres nötig":
        "Too few readable examples: at least two genres are needed",
    "Beispieldatei nicht lesbar": "Example file not readable",
    "Beispieldatei hat ein unbekanntes Format": "Example file has an unknown format",
    "Der Grafikspeicher ist gerade belegt": "The graphics memory is in use right now",
    "Die Grafikkarte ist nicht nutzbar": "The graphics card cannot be used",
    "Der Grafikspeicher reicht für das Grundmodell nicht": "Not enough graphics memory for the base model",
    "Der Grafikspeicher ist voll – der Bau lässt sich fortsetzen, sobald er frei ist":
        "The graphics memory is full – the build can be resumed once it is free",
    "Keine Verbindung zum Download des Grundmodells": "No connection for downloading the base model",
    "Prüfsumme des Grundmodells passt nicht": "Checksum of the base model does not match",
    "Kein Speicherplatz für das Grundmodell": "No disk space for the base model",
    "Proberechnung auf der Grafikkarte ergab ein falsches Ergebnis":
        "Test calculation on the graphics card gave a wrong result",
    # Klang-Modell einrichten: Assistent, Dienst, Sperren (Genre-Abstimmung Task 3, 15.12.2026)
    "Klang-Modell einrichten": "Set up sound model",
    "Grundmodell laden": "Loading the base model",
    "Das Klang-Modell lernt aus den Genres DEINER Library, wie deine Genres klingen. Bei Tracks, bei denen sich Beatport, Spotify und deine Library nicht einig sind, ordnet es die Genre-Vorschläge – selbst gesetzt wird dadurch nie ein Genre. Der Bau läuft im Hintergrund weiter, auch wenn dieses Fenster oder die App zu ist.":
        "The sound model learns from the genres of YOUR library what your genres sound like. For tracks where Beatport, Spotify and your library disagree, it orders the genre suggestions – it never sets a genre by itself. Building continues in the background, even when this window or the app is closed.",
    "Kein Neustart der App nötig: das Klang-Modell läuft jedes Mal in einem eigenen Prozess.":
        "No restart of the app needed: the sound model runs in a separate process every time.",
    "Während das Klang-Modell der Genre-Erkennung rechnet (Bau, Geräteprüfung oder Genre-Lauf), wird nichts installiert – danach erneut versuchen.":
        "Nothing is installed while the sound model of the genre detection is computing (build, device check or genre run) – try again afterwards.",
    "Verwenden wird nicht empfohlen – das Modell trifft nicht öfter als die Vergleichsregel.":
        "Using it is not recommended – the model is not right more often than the comparison rule.",
    "Das Klang-Modell ist eingeschaltet. Es wirkt beim nächsten Lauf im Modul Genre: Tracks, bei denen sich die Quellen nicht einig sind, bekommen Vorschläge, die auch nach dem Klang geordnet sind. Ausschalten in den Einstellungen unter Genre-Erkennung.":
        "The sound model is switched on. It takes effect with the next run in the Genre module: tracks where the sources disagree get suggestions that are also ordered by sound. Switch it off in the settings under genre detection.",
    "unter einer Minute": "less than a minute",
    "rund {time}": "about {time}",
    "Dazu kommt das Lesen der Dateien, von einem Netzlaufwerk länger als das Rechnen (gemessen: rund {tracks} Tracks von einem Netzlaufwerk mit Grafikkarte zusammen knapp {min} min). Schon berechnete Tracks rechnet ein neuer Bau nicht noch einmal.":
        "Reading the files comes on top; from a network drive it takes longer than the computing (measured: about {tracks} tracks from a network drive with a graphics card, just under {min} min in total). A new build does not compute tracks again that are already done.",
    "Auto-Cue baut gerade ein Modell – der Klang-Bau startet erst danach.":
        "Auto-Cue is building a model – the sound build only starts afterwards.",
    "Während in einem Einrichtungsfenster etwas installiert wird, startet kein Bau – danach erneut versuchen.":
        "No build starts while something is being installed in a setup window – try again afterwards.",
    "Während ein Genre-Lauf das Klang-Modell nutzt, startet kein Bau – danach erneut versuchen.":
        "No build starts while a genre run is using the sound model – try again afterwards.",
    "Während das Gerät geprüft wird, startet kein Bau – danach erneut versuchen.":
        "No build starts while the device is being checked – try again afterwards.",
    "Die App wird beendet – es startet kein neuer Bau.": "The app is closing – no new build starts.",
    "Python {version} – das Klang-Modell braucht Python {minimum} oder neuer.":
        "Python {version} – the sound model needs Python {minimum} or newer.",
    "nicht prüfbar – das Klang-Modell braucht Python {minimum} oder neuer":
        "cannot be checked – the sound model needs Python {minimum} or newer",
    "Der Bau hört sich jeden Track an (drei Ausschnitte zu 30 s) und rechnet dafür ein großes Grundmodell. Gemessen auf einer Einstiegs-Laptop-Grafikkarte von NVIDIA mit 4 GB: rund {gpu} s je Track mit der Grafikkarte, rund {cpu} s nur mit dem Prozessor – dazu kommt jeweils das Lesen der Datei. Eine kleine Karte reicht: der Bau belegt rund {mem} GB Grafikspeicher. Gemeint ist eine NVIDIA-Karte – andere Grafikkarten kann der Bau nicht nutzen.":
        "The build listens to every track (three excerpts of 30 s) and runs a large base model for it. Measured on an entry-level NVIDIA laptop graphics card with 4 GB: about {gpu} s per track with the graphics card, about {cpu} s with the processor alone – plus reading the file in each case. A small card is enough: the build uses about {mem} GB of graphics memory. This means an NVIDIA card – the build cannot use other graphics cards.",
    "Zu wenige Genres: {n} mit mindestens {min} Tracks, nötig sind mindestens {genres}. Gib mehr Tracks ein Genre (in Serato oder im Modul Genre) und prüfe erneut.":
        "Too few genres: {n} with at least {min} tracks, at least {genres} are needed. Give more tracks a genre (in Serato or in the Genre module) and check again.",
    "Gebaut wird aus {n} Tracks in {k} Genres (höchstens {max} je Genre, die neuesten zuerst).":
        "The model is built from {n} tracks in {k} genres (at most {max} per genre, newest first).",
    "Beim ersten Bau wird das Grundmodell MAEST geladen ({mb} MB von Hugging Face, einmalig). MAEST stammt von der Music Technology Group der Universitat Pompeu Fabra (Barcelona) und steht unter der Lizenz CC BY-NC-SA 4.0: Nutzung nur nicht kommerziell. Das gebaute Modell und die Merkmale bleiben auf diesem Rechner.":
        "The first build downloads the base model MAEST ({mb} MB from Hugging Face, once). MAEST comes from the Music Technology Group of Universitat Pompeu Fabra (Barcelona) and is licensed under CC BY-NC-SA 4.0: non-commercial use only. The built model and the features stay on this computer.",
    "wird nach dem laufenden Track beendet …": "stopping after the current track …",
    "Je Genre, von 100 Tracks:": "Per genre, out of 100 tracks:",
    "Das Modell setzt nie selbst ein Genre – es ordnet nur die Vorschläge.":
        "The model never sets a genre by itself – it only orders the suggestions.",
    "Die Library ist bereit: {n} Tracks in {k} Genres.": "The library is ready: {n} tracks in {k} genres.",
    "Rechenzeit für {n} Tracks: {time} mit Grafikkarte (gemessen rund {per} s je Track auf einer Einstiegs-Laptop-Grafikkarte).":
        "Computing time for {n} tracks: {time} with a graphics card (measured about {per} s per track on an entry-level laptop graphics card).",
    "Rechenzeit für {n} Tracks: {time} ohne Grafikkarte (gemessen rund {per} s je Track auf dem Prozessor eines Laptops).":
        "Computing time for {n} tracks: {time} without a graphics card (measured about {per} s per track on a laptop processor).",
    "Rechenzeit für {n} Tracks: {gpu} mit Grafikkarte oder {cpu} ohne (gemessen rund {g} s bzw. {c} s je Track auf einem Laptop mit Einstiegs-Grafikkarte).":
        "Computing time for {n} tracks: {gpu} with a graphics card or {cpu} without (measured about {g} s or {c} s per track on a laptop with an entry-level graphics card).",
    "Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet; fertig berechnete Merkmale bleiben für den nächsten Bau.":
        "The build was cancelled. Nothing was switched on; features already computed are kept for the next build.",
    "Genres aus der Serato-Datenbank: {n} Tracks mit Genre": "Genres from the Serato database: {n} tracks with a genre",
    "Genres aus den Tags der Dateien: {n} Tracks mit Genre": "Genres from the file tags: {n} tracks with a genre",
    "Genres mit genug Tracks (für den Bau höchstens {max} je Genre, die neuesten zuerst):":
        "Genres with enough tracks (for the build at most {max} per genre, newest first):",
    "Zu wenige Tracks (mindestens {min}), nicht gelernt: {list}": "Too few tracks (at least {min}), not learned: {list}",
    "Gebaut aus {n} Tracks; {u} konnten nicht gelesen werden.": "Built from {n} tracks; {u} could not be read.",
    "Gebaut aus {n} Tracks.": "Built from {n} tracks.",
    "Geprüft per fünffacher Kreuzprüfung (jeder Track von einem Modell, das ihn nicht kannte): trifft genau bei {top1} von 100 Tracks; das richtige Genre ist bei {top3} von 100 unter den ersten drei Vorschlägen.":
        "Checked by five-fold cross-validation (each track by a model that did not know it): exactly right for {top1} out of 100 tracks; the right genre is among the first three suggestions for {top3} out of 100.",
    "Zum Vergleich die Regel „immer das häufigste Genre“ ({genre}): {b} von 100.":
        "For comparison, the rule “always the most common genre” ({genre}): {b} out of 100.",
    "Nicht gelernt (zu wenige Tracks): {list}": "Not learned (too few tracks): {list}",
    "Dauer: {time}": "Duration: {time}",
    "{genre}: {n} Tracks": "{genre}: {n} tracks",
    "{genre} ({n} Tracks): {top1} genau, {top3} unter den ersten drei":
        "{genre} ({n} tracks): {top1} exactly, {top3} among the first three",
    "Der Grafikspeicher war voll (ein anderes Programm belegt ihn). Schließe es und starte den Bau neu – er macht mit den fertigen Merkmalen weiter.":
        "The graphics memory was full (another program is using it). Close it and start the build again – it continues with the features already computed.",
    "Der Bau wurde unterbrochen (z. B. Rechner neu gestartet) – bitte neu starten; fertig berechnete Merkmale bleiben.":
        "The build was interrupted (e.g. computer restarted) – please start it again; features already computed are kept.",
    "Kein Speicherplatz mehr frei – Platz schaffen und den Bau neu starten.":
        "No disk space left – free up space and start the build again.",
    "Das Grundmodell konnte nicht geladen werden – Internetverbindung prüfen und neu starten.":
        "The base model could not be downloaded – check the internet connection and start again.",
    "Das geladene Grundmodell war beschädigt (Prüfsumme falsch) und wurde verworfen – neu starten.":
        "The downloaded base model was damaged (wrong checksum) and was discarded – start again.",
    "Nach dem Einlesen blieben zu wenige lesbare Tracks je Genre – mehr Tracks mit Genre sammeln und neu bauen.":
        "After reading, too few readable tracks per genre were left – collect more tracks with a genre and build again.",
    "Einzelheiten stehen in {path}.": "Details are in {path}.",
    "Das Klang-Paket (musicautomate.genre_sound) fehlt in dieser Installation.":
        "The sound package (musicautomate.genre_sound) is missing from this installation.",
    "Gelernt wird aus den Genres deiner Library; Platzhalter wie CONFLICT und Genres, die als Export-Ordner nicht taugen, zählen nicht. Die Prüfung liest nur.":
        "Learning uses the genres of your library; placeholders such as CONFLICT and genres that are not usable as export folders do not count. The check only reads.",
    "Du kannst das Fenster und die App schließen – der Bau läuft weiter.":
        "You can close the window and the app – the build continues.",
    "keine verwertbare Antwort": "no usable answer",
    "Der Bau konnte nicht starten: {err}": "The build could not start: {err}",
    "Der Bau hält nach dem laufenden Track an; es wird nichts eingeschaltet. Abbrechen?":
        "The build stops after the current track; nothing is switched on. Cancel?",
    "Modell konnte nicht eingeschaltet werden: {err}": "The model could not be switched on: {err}",
    "Ohne NVIDIA-Grafikkarte wird die Variante für den Prozessor installiert – nur mit dem Häkchen.":
        "Without an NVIDIA graphics card, the processor version is installed – only with the checkbox.",
    # Task 4 Genre-Abstimmung: Detektor-Log und Einstellungen > Genre-Erkennung
    # (core/genre_detector.py, gui/pages/settings_page.py, 15.12.2026)
    "  (Vorschläge: {genres})": "  (suggestions: {genres})",
    "{quelle}-Genre-Suche deaktiviert: {msg}": "{quelle} genre lookup disabled: {msg}",
    "Library-Genres nicht lesbar ({err}) – Library zählt in diesem Lauf nicht mit":
        "Library genres not readable ({err}) – the library does not count in this run",
    "Library: keine Serato-Datenbank zum Library-Ordner und kein Klang-Modell mit Zählung – Library zählt in diesem Lauf nicht mit":
        "Library: no Serato database for the library folder and no sound model with counts – the library does not count in this run",
    "Library-Genres aus der Serato-Datenbank": "Library genres from the Serato database",
    "Library-Genres aus dem letzten Bau des Klang-Modells": "Library genres from the last build of the sound model",
    "Beatport: kein Login in den Einstellungen – die App setzt kein Genre selbst, es gibt nur Vorschläge":
        "Beatport: no login in the settings – the app sets no genre by itself, there are only suggestions",
    "Anmeldung oder Verbindung gestört": "login or connection failed",
    "Klang-Modell: noch kein Modell verwendet – Vorschläge ohne Klang":
        "Sound model: no model in use yet – suggestions without sound",
    "Klang-Modell: Pakete fehlen (Klang-Modell einrichten …) – Vorschläge ohne Klang":
        "Sound model: packages missing (Set up sound model …) – suggestions without sound",
    "Klang-Modell: ein Bau läuft gerade – Vorschläge ohne Klang":
        "Sound model: a build is running – suggestions without sound",
    "Klang-Modell nicht nutzbar ({reason}) – Vorschläge ohne Klang":
        "Sound model not usable ({reason}) – suggestions without sound",
    "Klang-Modell wird gerade installiert oder gebaut – Rest des Laufs ohne Klang":
        "Sound model is being installed or built – rest of the run without sound",
    "Klang-Modell ließ sich nicht sauber beenden ({reason})": "Sound model did not shut down cleanly ({reason})",
    "Konfiguration wird gespeichert in {path} — Client Secret und Beatport-Passwort im Windows Credential Manager":
        "Configuration is saved in {path} — client secret and Beatport password in the Windows Credential Manager",
    "Spotify abfragen": "Query Spotify",
    "Spotify-Genres der Artists zählen als eine Stimme. Allein setzt Spotify nie ein Genre; gesetzt wird nur, wenn Beatport und Spotify oder deine Library dasselbe sagen.":
        "Spotify artist genres count as one vote. Spotify alone never sets a genre; a genre is only set when Beatport and Spotify or your library say the same.",
    "Klang-Modell für Vorschläge nutzen": "Use sound model for suggestions",
    "Ein eigenes Modell, gelernt aus den Genres deiner Library, hört sich Tracks ohne Einigkeit an und verbessert die Reihenfolge der Vorschläge. Es setzt nie selbst ein Genre.":
        "A model of your own, learned from the genres of your library, listens to tracks without agreement and improves the order of the suggestions. It never sets a genre by itself.",
    "Klang-Modell einrichten …": "Set up sound model …",
    "Öffnet die Einrichtung: Voraussetzungen prüfen, Library prüfen, eigenes Modell bauen.":
        "Opens the setup: check requirements, check the library, build your own model.",
    # Task 5 Genre-Abstimmung: Genre-Seite mit Vorschlaegen, Abgestimmt und
    # Hinweis Klang-Modell (gui/pages/genre_page.py, 15.12.2026)
    "Genre aus Beatport, Spotify, deiner Library und Klang-Modell":
        "Genre from Beatport, Spotify, your library and sound model",
    "Abgestimmt": "Agreed",
    " · {n} mit Vorschlag": " · {n} with suggestion",
    "Vorschläge: {genres}": "Suggestions: {genres}",
    "In der Datei: {genre}": "In the file: {genre}",
    "{filename} -> Genre noch nicht entschieden": "{filename} -> genre not decided yet",
    "{n} Tracks waren nicht lesbar – ist das Laufwerk mit der Library erreichbar?":
        "{n} tracks could not be read – is the drive with the library reachable?",
    "In einem anderen Einrichtungsfenster wird gerade installiert – danach erneut versuchen.":
        "Another setup window is installing right now – try again afterwards.",
    "Die Quellen waren sich nicht einig – Enter im Genre-Feld bestätigt den angezeigten Vorschlag, Pfeil + Enter nimmt eine Alternative.":
        "The sources did not agree – Enter in the genre field confirms the suggestion shown, arrow + Enter takes an alternative.",
    "Von der App gesetzt: {sources} nennen dasselbe Genre.": "Set by the app: {sources} name the same genre.",
    "Klang-Modell wird gebaut: {progress}": "Sound model is being built: {progress}",
    "Fortschritt ansehen …": "View progress …",
    "Ein neues Klang-Modell ist fertig gebaut – sieh dir das Ergebnis an und entscheide, ob es verwendet wird.":
        "A new sound model has been built – look at the result and decide whether to use it.",
    "Ergebnis ansehen …": "View result …",
    "Vorschläge werden genauer mit einem eigenen Klang-Modell, gelernt aus den Genres deiner Library.":
        "Suggestions get more accurate with a sound model of your own, learned from the genres of your library.",
}
