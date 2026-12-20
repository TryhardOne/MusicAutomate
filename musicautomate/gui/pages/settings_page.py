"""
Settings Page - Zentrale Konfiguration für alle Module.
"""

from pathlib import Path

from PySide6.QtWidgets import (
    QLabel, QLineEdit, QSpinBox, QCheckBox, QGroupBox,
    QFormLayout, QVBoxLayout, QScrollArea, QWidget,
    QHBoxLayout, QPushButton, QFileDialog, QComboBox, QMessageBox,
)
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut

from musicautomate.core.settings_search import SettingsEntry
from musicautomate.core.spotify_playlist import has_cached_spotify_token
from musicautomate.gui.widgets.workers import SpotifyLoginWorker
from musicautomate.gui.widgets.settings_search import SettingsSearchBar
from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.styles import FONT_GROUPS, GRADIENT_CHOICES
from musicautomate.core.config import (
    Config, DEFAULTS, APP_DATA_DIR, SECRET_KEYS, CREDENTIAL_FORMATS, SecretError,
    resolve_executable_path, validate_credential, vault_active,
)
from musicautomate.core import autocue_bridge
from musicautomate.core.i18n import t
from musicautomate.core.zotify_config import _ZOTIFY_JITTER_MAX, _ZOTIFY_JITTER_MIN

ROW_SPACING = 14

# Welche Settings-Keys sind Pfade — und welche Art?
#   dir  = Verzeichnis (QFileDialog.getExistingDirectory)
#   file = Datei (QFileDialog.getOpenFileName, optional Filter)
PATH_FIELDS: dict[str, dict] = {
    "music_dir":        {"mode": "dir"},
    "library_dir":      {"mode": "dir"},
    "dump_dir":         {"mode": "dir"},
    "autocue_dir":      {"mode": "dir"},  # Auto-Cue: Ordner des autocue-Tools (nicht auto-erkennbar)
    # Filter wird zur Render-Zeit durch t() geleitet (siehe _browse_path).
    "ffmpeg_path":      {"mode": "file", "filter": "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)"},
    "mp3gain_path":     {"mode": "file", "filter": "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)"},
    "geckodriver_path": {"mode": "file", "filter": "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)"},
    "zotify_path":      {"mode": "file", "filter": "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)"},
    "python_path":      {"mode": "file", "filter": "Ausfuehrbare Datei (*.exe);;Alle Dateien (*.*)"},
}

# Externe Tools, fuer die der Auto-Detect-Button "Suchen" ihre Auto-Detection
# ueber resolve_executable_path() triggern soll.
AUTO_DETECTABLE = {"ffmpeg_path", "mp3gain_path", "geckodriver_path", "zotify_path", "python_path"}


class SettingsPage(BasePage):
    MODULE_NAME = "Settings"

    # Knopf "Auto-Cue einrichten …" (04.12.2026): Schritt der
    # Einrichtung ("" = Anfang). MainWindow verbindet es mit
    # open_autocue_setup — derselbe Weg wie AutoCuePage.autocue_setup_requested.
    autocue_setup_requested = Signal(str)
    # Knopf "Klang-Modell einrichten …" (15.12.2026): wie oben, MainWindow
    # verbindet es mit open_genre_setup ("" = Anfang).
    genre_setup_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._inputs = {}
        self._loading = False  # Guard damit _load_values kein Auto-Save triggert
        self._secret_apply_buttons: dict[str, QPushButton] = {}
        self._secret_remove_buttons: dict[str, QPushButton] = {}
        # Suchleiste: Index ueber alle Zeilen (Label/Gruppe/Tooltip + Synonyme);
        # _search_hits = gerade hervorgehobene Widgets (Timer setzt zurueck).
        self._search_hits: list = []
        self._search_hit_timer = QTimer(self)
        self._search_hit_timer.setSingleShot(True)
        self._search_hit_timer.setInterval(2500)
        self._search_hit_timer.timeout.connect(self._clear_search_highlight)
        # Widgets ausserhalb von _inputs, die die Suche trotzdem finden soll
        # (Pseudo-Key -> Widget), z.B. der Spotify-Login-Button.
        self._search_extras: dict[str, QWidget] = {}
        self._login_worker = None
        self._setup_ui()
        self._connect_auto_save()
        self._load_values()
        self._search.set_entries(self._build_search_index())
        self._search.set_entry_filter(self._setting_visible)

    def refresh(self):
        self._load_values()
        self._refresh_spotify_login_status()
        # Seite geoeffnet: Fokus in die Suche — sonst bleibt er auf dem
        # Nav-Button und Strg+F (Seiten-Kontext) greift nicht.
        if self.isVisible():
            self._search.focus()

    def reload_field(self, key: str) -> None:
        """Ein Haekchen neu aus der Config laden (von aussen geaendert), ohne
        refresh(): das setzte den Fokus in die Suche."""
        widget = self._inputs.get(key)
        if not isinstance(widget, QCheckBox):
            return
        self._loading = True
        try:
            widget.setChecked(bool(Config().get(key)))
        finally:
            self._loading = False

    @staticmethod
    def _make_group(title_de: str) -> QGroupBox:
        """QGroupBox mit uebersetztem Titel; der deutsche Quelltitel bleibt als
        Property haengen (Schluessel fuer settings_search.GROUP_SYNONYMS)."""
        group = QGroupBox(t(title_de))
        group.setProperty("group_source", title_de)
        return group

    def _make_form(self) -> QFormLayout:
        form = QFormLayout()
        form.setSpacing(ROW_SPACING)
        form.setContentsMargins(12, 12, 12, 12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        return form

    def _setup_ui(self):
        self._make_header(
            t("\u2699  Einstellungen"),
            (t("Konfiguration wird gespeichert in {path} — Client Secret und Beatport-Passwort im Windows Credential Manager")
             if vault_active() else
             t("Konfiguration wird gespeichert in {path} — Credential Manager nicht verfügbar: Secrets stehen im Klartext in dieser Datei")).format(
                path=APP_DATA_DIR / "config.json",
            )
        )

        # Suchleiste: tippen -> Vorschlaege -> Enter/Klick springt zur Zeile.
        self._search = SettingsSearchBar()
        self._search.activated.connect(self._jump_to_setting)
        self._layout.addWidget(self._search)
        shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self._search.focus)

        # Scroll area for all settings
        scroll = QScrollArea()
        self._scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(16)

        # --- Schriftgrößen (nach Funktion gruppiert, live anwendbar) — ganz oben ---
        fonts_group = self._make_group("Schriftgrößen")
        fonts_layout = self._make_form()
        for key, label in FONT_GROUPS:
            spin = QSpinBox()
            spin.setRange(8, 48)
            spin.setSuffix(" px")
            self._inputs[key] = spin
            fonts_layout.addRow(t(label), spin)
        fonts_group.setLayout(fonts_layout)
        scroll_layout.addWidget(fonts_group)

        # --- Darstellung (Beatport-Theme): Farbverlaeufe, live anwendbar ---
        look_group = self._make_group("Darstellung")
        look_layout = self._make_form()
        gradients_combo = QComboBox()
        for level_key, level_label in GRADIENT_CHOICES:
            gradients_combo.addItem(t(level_label), level_key)
        gradients_combo.setToolTip(
            t("Grün-Verläufe auf Start-Button, Seitenkopf, aktiver Navigation, Tabellen-Header, Progressbar und Checkboxen.")
        )
        self._inputs["ui_gradients"] = gradients_combo
        look_layout.addRow(t("Farbverläufe:"), gradients_combo)
        look_group.setLayout(look_layout)
        scroll_layout.addWidget(look_group)

        # --- Paths (Verzeichnisse) ---
        paths_group = self._make_group("Pfade")
        paths_layout = self._make_form()
        paths_layout.addRow(t("Neue Tracks Verzeichnis:"), self._make_path_row("music_dir"))
        paths_layout.addRow(t("Library-Verzeichnis:"), self._make_path_row("library_dir"))
        # Handy Lokal Speicher (05.12.2026: grundsaetzlich abschaltbar,
        # standardmaessig aus): der Hauptschalter steht direkt
        # ueber seinem Ordner. Aus = der Export kopiert nichts dorthin (kein
        # verkleinertes Cover, kein genreTitleNameAdder.pyw) und die
        # Ordner-Zeile verschwindet (_sync_dump_dir_visible).
        phone_box = QCheckBox(t("Handy Lokal Speicher nutzen"))
        phone_box.setToolTip(
            t("Beim Export zusätzlich eine Kopie jedes Tracks in den Ordner darunter legen — gedacht für den Ordner, der aufs Handy synchronisiert wird (Spotify: Lokale Dateien). Das Cover der Kopie wird verkleinert, und liegt dort ein genreTitleNameAdder.pyw, läuft es nach dem Export. Aus: der Export kopiert nur in die Library und fasst den Ordner nie an.")
        )
        self._inputs["export_copy_to_dump"] = phone_box
        paths_layout.addRow("", phone_box)
        self._dump_dir_label = QLabel(t("Handy Lokal Speicher:"))
        self._dump_dir_row = self._make_path_row("dump_dir")
        paths_layout.addRow(self._dump_dir_label, self._dump_dir_row)
        self._paths_form = paths_layout
        phone_box.toggled.connect(self._sync_dump_dir_visible)
        paths_group.setLayout(paths_layout)
        scroll_layout.addWidget(paths_group)

        # --- Spotify ---
        spotify_group = self._make_group("Spotify API")
        spotify_layout = self._make_form()

        self._inputs["spotify_client_id"] = QLineEdit()
        spotify_layout.addRow(t("Client ID:"), self._inputs["spotify_client_id"])

        spotify_layout.addRow(t("Client Secret:"), self._make_secret_row("spotify_client_secret"))

        self._inputs["spotify_redirect_uri"] = QLineEdit()
        spotify_layout.addRow(t("Redirect URI:"), self._inputs["spotify_redirect_uri"])

        self._inputs["playlist_url"] = QLineEdit()
        spotify_layout.addRow(t("Playlist URL:"), self._inputs["playlist_url"])

        # Spotify-Login: Status des Cache-Tokens + "Jetzt anmelden" (Browser,
        # erzwungen, mit Konto-Dialog). Braucht man, sobald die App neue
        # Berechtigungen verlangt oder das falsche Spotify-Konto autorisiert
        # wurde — die Vorschauen oeffnen bewusst nie selbst einen Browser.
        login_row = QWidget()
        login_row.setObjectName("pathRow")
        login_h = QHBoxLayout(login_row)
        login_h.setContentsMargins(0, 0, 0, 0)
        login_h.setSpacing(6)
        self._login_status = QLabel("")
        self._login_status.setObjectName("statusLabel")
        login_h.addWidget(self._login_status, 1)
        self._login_btn = QPushButton(t("Jetzt anmelden"))
        self._login_btn.setToolTip(t(
            "Öffnet den Spotify-Login im Browser mit Konto-Auswahl (auch zum Wechsel eines falsch autorisierten Spotify-Kontos) und erneuert das gespeicherte Token mit allen Berechtigungen der App."
        ))
        self._login_btn.clicked.connect(self._spotify_login)
        login_h.addWidget(self._login_btn)
        self._search_extras["spotify_login"] = self._login_btn
        spotify_layout.addRow(t("Spotify-Login:"), login_row)

        spotify_group.setLayout(spotify_layout)
        scroll_layout.addWidget(spotify_group)

        # --- Download (Zotify) ---
        download_group = self._make_group("Spotify Downloader")
        download_layout = self._make_form()

        self._inputs["zotify_bulk_wait_time"] = QSpinBox()
        self._inputs["zotify_bulk_wait_time"].setRange(0, 600)
        self._inputs["zotify_bulk_wait_time"].setSuffix(t(" s"))
        self._inputs["zotify_bulk_wait_time"].setToolTip(
            # Die Spanne kommt aus dem Patch selbst, damit Text und Verhalten nicht auseinanderlaufen.
            t("Basis-Pause nach jedem Zotify-Track. Pro Track werden zufällig {low}–{high} s addiert (Rate-Limit-Schutz, unauffälligeres Wartemuster).").format(
                low=_ZOTIFY_JITTER_MIN, high=_ZOTIFY_JITTER_MAX)
        )
        download_layout.addRow(t("Basis-Pause pro Track:"), self._inputs["zotify_bulk_wait_time"])
        # (Die zwei Einstellungen fuer eine eigene Client-ID sind am 05.12.2026
        # entfernt worden — Begruendung: core/config.py bei zotify_bulk_wait_time.)

        download_group.setLayout(download_layout)
        scroll_layout.addWidget(download_group)

        # --- Library-Abgleich (zentraler Duplikat-Check) ---
        # Gilt fuer Downloader UND Extended Finder: die Playlist wird in EINEM
        # Batch-Schritt gegen die Library gematcht, bevor geladen/gesucht wird.
        dedup_group = self._make_group("Library-Abgleich")
        dedup_layout = self._make_form()

        self._inputs["library_dedup_enabled"] = QCheckBox(
            t("Playlist vor Download/Finder mit Library abgleichen (Duplikate überspringen)")
        )
        self._inputs["library_dedup_enabled"].setToolTip(
            t("Alle Playlist-Tracks werden in einem Schritt gegen die Library gematcht (Dateiname 'Artist - Title (Mix)'). Treffer werden weder von Zotify geladen noch vom Extended Finder gesucht.")
        )
        dedup_layout.addRow("", self._inputs["library_dedup_enabled"])

        self._inputs["library_dedup_threshold"] = QSpinBox()
        self._inputs["library_dedup_threshold"].setRange(50, 100)
        self._inputs["library_dedup_threshold"].setToolTip(
            t("Fuzzy-Schwelle (0-100) für den Artist. Der Titel muss wortgleich sein (Akzente, Apostrophe und Groß-/Kleinschreibung egal), die Mix-Bezeichnung muss passen. Höher = strenger (weniger False-Positives). Nur im Extended Finder zählt zusätzlich die längere Version derselben Fassung (Extended / DJ Edit) als vorhanden.")
        )
        dedup_layout.addRow(t("Match-Schwelle:"), self._inputs["library_dedup_threshold"])

        self._inputs["library_dedup_remove_from_playlist"] = QCheckBox(
            t("Duplikate zusätzlich aus der Spotify-Playlist entfernen")
        )
        self._inputs["library_dedup_remove_from_playlist"].setToolTip(
            t("Sofort nach dem Abgleich (Downloader: vor Zotify, Finder: vor der Shop-Suche); das Log nennt die Library-Datei. Vorsicht: bei einem False-Positive-Match verschwindet der Track aus der Playlist, ohne geladen worden zu sein.")
        )
        dedup_layout.addRow("", self._inputs["library_dedup_remove_from_playlist"])

        dedup_group.setLayout(dedup_layout)
        scroll_layout.addWidget(dedup_group)

        # --- Genre-Erkennung ---
        # Last.fm ist seit 15.12.2026 raus (nur noch fuer Pro-Konten); die
        # Quellen stimmen ab (core/genre_vote). Beatport nutzt den Login aus
        # "Extended Finder", die Library den Library-Ordner aus "Pfade".
        genre_group = self._make_group("Genre-Erkennung")
        genre_layout = self._make_form()

        self._inputs["genre_spotify_fallback"] = QCheckBox(t("Spotify abfragen"))
        self._inputs["genre_spotify_fallback"].setToolTip(
            t("Spotify-Genres der Artists zählen als eine Stimme. Allein setzt Spotify nie ein Genre; "
              "gesetzt wird nur, wenn Beatport und Spotify oder deine Library dasselbe sagen.")
        )
        genre_layout.addRow("", self._inputs["genre_spotify_fallback"])

        self._inputs["genre_sound_enabled"] = QCheckBox(t("Klang-Modell für Vorschläge nutzen"))
        self._inputs["genre_sound_enabled"].setToolTip(
            t("Ein eigenes Modell, gelernt aus den Genres deiner Library, hört sich Tracks ohne "
              "Einigkeit an und verbessert die Reihenfolge der Vorschläge. Es setzt nie selbst ein Genre.")
        )
        genre_layout.addRow("", self._inputs["genre_sound_enabled"])

        genre_setup_btn = QPushButton(t("Klang-Modell einrichten …"))
        genre_setup_btn.setObjectName("genreSetupBtn")
        genre_setup_btn.setToolTip(
            t("Öffnet die Einrichtung: Voraussetzungen prüfen, Library prüfen, eigenes Modell bauen.")
        )
        genre_setup_btn.clicked.connect(self._request_genre_setup)
        genre_layout.addRow("", genre_setup_btn)
        self._search_extras["genre_setup"] = genre_setup_btn

        genre_group.setLayout(genre_layout)
        scroll_layout.addWidget(genre_group)

        # --- Finder ---
        finder_group = self._make_group("Extended Finder")
        finder_layout = self._make_form()

        self._inputs["finder_max_workers"] = QSpinBox()
        self._inputs["finder_max_workers"].setRange(1, 32)
        finder_layout.addRow(t("Max Threads:"), self._inputs["finder_max_workers"])

        self._inputs["finder_max_browsers"] = QSpinBox()
        self._inputs["finder_max_browsers"].setRange(1, 16)
        self._inputs["finder_max_browsers"].setToolTip(
            t("Wie viele Firefox-Instanzen gleichzeitig suchen dürfen (Selenium).")
        )
        finder_layout.addRow(t("Max parallele Browser:"), self._inputs["finder_max_browsers"])

        # Extra spacing before checkboxes
        spacer = QLabel("")
        spacer.setFixedHeight(4)
        finder_layout.addRow(spacer)

        self._inputs["finder_spotify_active"] = QCheckBox(t("Spotify durchsuchen (längere Version desselben Tracks, zuerst)"))
        finder_layout.addRow("", self._inputs["finder_spotify_active"])

        self._inputs["finder_soundcloud_active"] = QCheckBox(t("SoundCloud durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_soundcloud_active"])

        self._inputs["finder_hypeddit_active"] = QCheckBox(t("Hypeddit durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_hypeddit_active"])

        self._inputs["finder_beatport_active"] = QCheckBox(t("Beatport durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_beatport_active"])

        # Beatport-API braucht dein normales Account-Login (Beatport hat kein
        # oeffentliches Developer-Portal). Username = Beatport-Username ODER
        # die E-Mail, mit der du auf beatport.com eingeloggt bist. Wenn der
        # Login "Incorrect username or password" wirft, probier beide Felder.
        self._inputs["beatport_username"] = QLineEdit()
        self._inputs["beatport_username"].setPlaceholderText(t("Beatport-Username oder E-Mail"))
        finder_layout.addRow(t("Beatport Login:"), self._inputs["beatport_username"])

        finder_layout.addRow(t("Beatport Passwort:"), self._make_secret_row("beatport_password"))

        # Shops einzeln schaltbar (25.10.2026): jede Quelle der Suche hat
        # ihren eigenen Haken, Default alle an.
        self._inputs["finder_bandcamp_active"] = QCheckBox(t("Bandcamp durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_bandcamp_active"])

        self._inputs["finder_hardtunes_active"] = QCheckBox(t("Hardtunes durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_hardtunes_active"])

        self._inputs["finder_blackreaper_active"] = QCheckBox(t("Blackreaper durchsuchen"))
        finder_layout.addRow("", self._inputs["finder_blackreaper_active"])

        self._inputs["finder_remove_on_found"] = QCheckBox(t("Track aus Playlist entfernen wenn gefunden"))
        finder_layout.addRow("", self._inputs["finder_remove_on_found"])

        self._inputs["finder_save_no_match"] = QCheckBox(t("Tracks ohne Ersatz merken (Skip-Liste)"))
        finder_layout.addRow("", self._inputs["finder_save_no_match"])

        finder_group.setLayout(finder_layout)
        scroll_layout.addWidget(finder_group)

        # --- Export ---
        export_group = self._make_group("Export")
        export_layout = self._make_form()

        # Der Schalter fuer den Handy Lokal Speicher (export_copy_to_dump) steht
        # seit dem 05.12.2026 unter "Pfade", direkt ueber seinem Ordner.

        # Export-Kriterien: erfuellt ein Track im Quellordner ein aktiviertes
        # Kriterium nicht, startet der Export nicht (core/export_criteria).
        criteria_tip = t(
            "Erfüllt ein Track im Quellordner ein aktiviertes Kriterium nicht, "
            "startet der Export nicht — eine Meldung listet die betroffenen "
            "Tracks mit ihren offenen Kriterien."
        )
        for row_label, key, text in (
            (t("Export nur, wenn:"), "export_require_genre",
             t("Genre gesetzt, gültig und bestätigt (Genre-Modul)")),
            ("", "export_require_cover",
             t("Cover vorhanden und gültig (Cover-Modul)")),
            ("", "export_require_mp3gain",
             t("MP3Gain ausgeführt (MP3Gain-Modul)")),
        ):
            self._inputs[key] = QCheckBox(text)
            self._inputs[key].setToolTip(criteria_tip)
            export_layout.addRow(row_label, self._inputs[key])

        export_group.setLayout(export_layout)
        scroll_layout.addWidget(export_group)

        # --- Auto-Cue (11/2026): Serato-Hot-Cues fuer exportierte Tracks ---
        # autocue (eigenes Tool) setzt die Cues; das Modul Auto-Cue (direkt
        # nach Export) zeigt den Stand und loest die Aktionen aus. Alle fuenf
        # Felder speichern sofort (Auto-Save); der Auto-Cue-Dienst liest die
        # Config bei jedem Anlass neu, also kein Neustart. Dazu der Knopf
        # "Auto-Cue einrichten …" (kein Eingabefeld, Signal
        # autocue_setup_requested). Diese Strings deckt die i18n-Paritaetspruefung in
        # tests/test_settings_autocue.py ab (alles bis "Artist Watcher").
        autocue_group = self._make_group("Auto-Cue")
        autocue_layout = self._make_form()

        self._inputs["autocue_enabled"] = QCheckBox(
            t("Auto-Cue verwenden (Cues für exportierte Tracks)")
        )
        self._inputs["autocue_enabled"].setToolTip(
            t("Auf dem Rechner einschalten, auf dem Serato läuft.")
            + " " + t("An: MusicAutomate prüft nach jedem Export, welche Tracks Cues bekommen können, "
                      "und zeigt es im Modul Auto-Cue.")
        )
        autocue_layout.addRow("", self._inputs["autocue_enabled"])

        # Leer = das mitgelieferte autocue (autocue_bridge.uses_bundled; der
        # alte Vorgabewert erscheint ausserhalb von AUTOCUE_HOST leer, ohne
        # Besitzerdatei seine namensfreie Form, wenn der Ordner hier fehlt; _load_values).
        autocue_layout.addRow(t("autocue-Ordner:"),
                              self._make_path_row("autocue_dir", t("mitgeliefert")))
        self._inputs["autocue_dir"].setToolTip(
            t("Leer: das mitgelieferte autocue. Sonst der Ordner eines eigenen autocue (mit dem "
              "Unterordner „autocue“). MusicAutomate startet autocue von dort und schreibt selbst "
              "nie hinein.")
        )

        self._inputs["autocue_auto_write"] = QCheckBox(
            t("Cues automatisch setzen, sobald Serato geschlossen ist")
        )
        self._inputs["autocue_auto_write"].setToolTip(
            t("An: Auto-Cue setzt die Cues der bereiten Tracks selbst, sobald Serato geschlossen ist.")
            + " " + t("Aus: Cues nur per Klick auf „Cues setzen“ im Modul Auto-Cue.")
        )
        autocue_layout.addRow("", self._inputs["autocue_auto_write"])

        self._inputs["autocue_auto_learn"] = QCheckBox(
            t("Automatisch dazulernen (im Hintergrund)")
        )
        self._inputs["autocue_auto_learn"].setToolTip(
            t("Gilt nur für ein autocue mit automatischer Lernstufe: An: es lernt im Hintergrund aus "
              "deinen Korrekturen neu, sobald genug neue Beispiele da sind. Aus: nur per Klick auf "
              "„Jetzt lernen“ (Modul Auto-Cue). Das mitgelieferte autocue hat keine Lernstufe – "
              "ein eigenes Modell baust du über „Auto-Cue einrichten …“.")
        )
        autocue_layout.addRow("", self._inputs["autocue_auto_learn"])

        self._inputs["autocue_learn_threshold"] = QSpinBox()
        self._inputs["autocue_learn_threshold"].setRange(20, 1000)
        self._inputs["autocue_learn_threshold"].setSuffix(t(" neuen Beispielen"))
        self._inputs["autocue_learn_threshold"].setToolTip(
            t("Gilt nur für ein autocue mit automatischer Lernstufe: Dort zeigt das Modul Auto-Cue mit "
              "dieser Zahl „Lernen: n von …“, solange autocue keine eigene Schwelle meldet – wann neu "
              "gelernt wird, entscheidet autocue selbst. Das mitgelieferte autocue hat keine Lernstufe – "
              "dort wirkt diese Zahl nicht.")
            + " " + t("Neue Beispiele sind Tracks, die du selbst gecuet hast, und Tracks, deren "
                      "Auto-Cues du in Serato geändert hast. Unveränderte Auto-Cues zählen nie.")
        )
        autocue_layout.addRow(t("Lernen ab:"), self._inputs["autocue_learn_threshold"])

        setup_btn = QPushButton(t("Auto-Cue einrichten …"))
        setup_btn.setObjectName("autocueSetupBtn")
        setup_btn.setToolTip(
            t("Öffnet die Einrichtung: Library wählen, Voraussetzungen prüfen, eigenes Modell bauen.")
        )
        setup_btn.clicked.connect(self._request_autocue_setup)
        autocue_layout.addRow("", setup_btn)

        autocue_group.setLayout(autocue_layout)
        scroll_layout.addWidget(autocue_group)

        # --- Artist Watcher ---
        # Eigener Block seit 08.11.2026: der Watcher laeuft nicht mehr nach
        # dem Export, sondern nur im Watcher-Modul.
        watcher_group = self._make_group("Artist Watcher")
        watcher_layout = self._make_form()
        self._inputs["artist_stale_days"] = QSpinBox()
        self._inputs["artist_stale_days"].setRange(1, 3650)
        self._inputs["artist_stale_days"].setSuffix(t(" Tage"))
        self._inputs["artist_stale_days"].setToolTip(
            t("So lange ohne Treffer (Downloader/Finder/Export) → einmalig Gnade "
              "(Uhr-Reset); danach noch einmal so lange → Vorschlag zum "
              "Entfolgen. Nie getroffene Artists werden nicht bewertet.")
        )
        watcher_layout.addRow(t("Artist-Stale-Schwelle:"), self._inputs["artist_stale_days"])
        watcher_group.setLayout(watcher_layout)
        scroll_layout.addWidget(watcher_group)

        # --- Externe Tools ---
        # Alle Executables sind konfigurierbar. Leer lassen = Auto-Detection
        # beim ersten Aufruf (PATH + typische Installationsorte). Der gefundene
        # Pfad wird automatisch in die Settings zurueckgeschrieben.
        tools_group = self._make_group("Externe Tools")
        tools_layout = self._make_form()
        tools_layout.addRow(
            t("ffmpeg.exe:"),
            self._make_path_row("ffmpeg_path", placeholder=t("leer = automatisch suchen")),
        )
        tools_layout.addRow(
            t("mp3gain.exe:"),
            self._make_path_row("mp3gain_path", placeholder=t("leer = automatisch suchen")),
        )
        tools_layout.addRow(
            t("geckodriver.exe:"),
            self._make_path_row(
                "geckodriver_path",
                placeholder=t("leer = automatisch suchen (~/.wdm Cache)"),
            ),
        )
        tools_layout.addRow(
            t("zotify.exe:"),
            self._make_path_row(
                "zotify_path",
                placeholder=t("leer = aus PATH (klassisch)"),
            ),
        )
        tools_layout.addRow(
            t("python.exe:"),
            self._make_path_row(
                "python_path",
                placeholder=t("leer = sys.executable (laufende Python-Instanz)"),
            ),
        )
        tools_group.setLayout(tools_layout)
        scroll_layout.addWidget(tools_group)

        scroll_layout.addStretch()

        scroll.setWidget(scroll_content)
        self._layout.addWidget(scroll, 1)

    # ------------------------------------------------------------------
    # Suche: Index + Sprung
    # ------------------------------------------------------------------

    def _row_context(self, widget: QWidget):
        """(QGroupBox, Zeilen-Label-Text, Feld-Widget der Formularzeile) zu
        einem Input-Widget — ueber die Eltern bis zur Gruppe, dann die
        Formularzeile, deren Feld das Widget ist oder enthaelt."""
        group = widget.parentWidget()
        while group is not None and not isinstance(group, QGroupBox):
            group = group.parentWidget()
        if group is None:
            return None, "", widget
        form = group.layout()
        if isinstance(form, QFormLayout):
            for row in range(form.rowCount()):
                field_item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
                field = field_item.widget() if field_item is not None else None
                if field is None or not (field is widget or field.isAncestorOf(widget)):
                    continue
                label_item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                label = label_item.widget() if label_item is not None else None
                text = label.text() if isinstance(label, QLabel) else ""
                return group, text, field
        return group, "", widget

    def _build_search_index(self) -> list[SettingsEntry]:
        entries = []
        for key, widget in list(self._inputs.items()) + list(self._search_extras.items()):
            group, row_label, _field = self._row_context(widget)
            row_label = row_label.rstrip(":").strip()
            terms = [row_label]
            if isinstance(widget, (QCheckBox, QPushButton)):
                label = widget.text() if isinstance(widget, QCheckBox) else (row_label or widget.text())
                if isinstance(widget, QPushButton):
                    terms.append(widget.text())
            else:
                label = row_label or key
            for attr in ("toolTip", "placeholderText", "suffix"):
                getter = getattr(widget, attr, None)
                if callable(getter):
                    terms.append(str(getter() or ""))
            if isinstance(widget, QComboBox):
                terms.extend(widget.itemText(i) for i in range(widget.count()))
            entries.append(SettingsEntry(
                key=key,
                label=label,
                group=group.title() if group is not None else "",
                group_source=str(group.property("group_source") or "") if group is not None else "",
                terms=tuple(term for term in terms if term),
            ))
        return entries

    def _setting_visible(self, key: str) -> bool:
        """Versteckte Zeilen (setRowVisible False, z.B. die abweichende
        zotify-Client-ID oder der Ordner des abgeschalteten Handy Lokal
        Speichers) nicht vorschlagen — ein Sprung dorthin ginge ins Leere.
        isVisibleTo statt isHidden: beim Pfad-Feld ist die ZEILE versteckt
        (der Container um Feld und Knopf), nicht das Feld selbst."""
        widget = self._search_widget(key)
        return widget is not None and widget.isVisibleTo(self)

    def _search_widget(self, key: str):
        return self._inputs.get(key) or self._search_extras.get(key)

    # ------------------------------------------------------------------
    # Spotify-Login
    # ------------------------------------------------------------------

    def _refresh_spotify_login_status(self) -> None:
        worker = self._login_worker
        if worker is not None and worker.isRunning():
            return
        if has_cached_spotify_token():
            text = t("angemeldet — Token mit allen Berechtigungen vorhanden")
        else:
            text = t("Login nötig — kein Token oder Berechtigungen fehlen (Playlist-/Watcher-Vorschau bleibt leer)")
        self._login_status.setText(text)

    def _spotify_login(self) -> None:
        if self._login_worker is not None and self._login_worker.isRunning():
            return
        self._login_status.setText(t("Browser geöffnet — bitte bei Spotify anmelden …"))
        self._login_btn.setEnabled(False)
        worker = SpotifyLoginWorker()
        worker.log_message.connect(self._log)
        worker.finished_result.connect(self._on_login_finished)
        worker.error.connect(self._on_login_error)
        self._login_worker = worker
        worker.start()

    def _on_login_finished(self, result: dict) -> None:
        self._login_btn.setEnabled(True)
        self._log(t("Spotify-Login erneuert: {user}").format(user=result.get("user", "?")))
        self._refresh_spotify_login_status()

    def _on_login_error(self, msg: str) -> None:
        self._login_btn.setEnabled(True)
        self._log_alert(t("Spotify-Login fehlgeschlagen: {msg}").format(msg=msg))
        self._login_status.setText(t("Spotify-Login fehlgeschlagen: {msg}").format(msg=msg))

    def _jump_to_setting(self, key: str) -> None:
        """Vorschlag gewaehlt: Zeile in den sichtbaren Bereich scrollen,
        Feld fokussieren und Label + Feld kurz gruen hervorheben."""
        widget = self._search_widget(key)
        if widget is None:
            return
        group, _label, field = self._row_context(widget)
        self._clear_search_highlight()
        targets = [widget]
        if field is not widget:
            targets.append(field)
        if group is not None and isinstance(group.layout(), QFormLayout):
            form = group.layout()
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
                if item is not None and item.widget() is field:
                    label_item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                    if label_item is not None and label_item.widget() is not None:
                        targets.append(label_item.widget())
                    break
        for w in targets:
            w.setProperty("searchHit", True)
            w.style().unpolish(w)
            w.style().polish(w)
        self._search_hits = targets
        self._search_hit_timer.start()
        self._scroll.ensureWidgetVisible(field, 50, 120)
        if widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
            widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def _clear_search_highlight(self) -> None:
        for w in self._search_hits:
            try:
                w.setProperty("searchHit", False)
                w.style().unpolish(w)
                w.style().polish(w)
            except RuntimeError:
                pass  # Widget schon abgebaut (Sprachwechsel)
        self._search_hits = []

    def _request_autocue_setup(self) -> None:
        self.autocue_setup_requested.emit("")

    def _request_genre_setup(self) -> None:
        self.genre_setup_requested.emit("")

    def _make_path_row(self, key: str, placeholder: str = "") -> QWidget:
        """Erstellt eine Pfad-Zeile: QLineEdit + Durchsuchen-Button (+ ggf. Suchen).

        - mode 'dir'  -> QFileDialog.getExistingDirectory
        - mode 'file' -> QFileDialog.getOpenFileName (mit optionalem Filter)
        - Tools in AUTO_DETECTABLE bekommen zusaetzlich einen "Suchen"-Button,
          der resolve_executable_path() triggert (Auto-Detection live).
        """
        spec = PATH_FIELDS.get(key, {"mode": "dir"})
        mode = spec.get("mode", "dir")
        file_filter = spec.get("filter", "")

        container = QWidget()
        container.setObjectName("pathRow")  # QSS: transparent auf der GroupBox-Karte
        h = QHBoxLayout(container)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        line = QLineEdit()
        if placeholder:
            line.setPlaceholderText(placeholder)
        self._inputs[key] = line
        h.addWidget(line, 1)

        browse_btn = QPushButton(t("Durchsuchen…"))
        browse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        browse_btn.clicked.connect(lambda _checked=False, k=key, m=mode, f=file_filter:
                                   self._browse_path(k, m, f))
        h.addWidget(browse_btn)

        if key in AUTO_DETECTABLE:
            detect_btn = QPushButton(t("Suchen"))
            detect_btn.setToolTip(
                t("Auto-Detection: PATH + typische Installationsorte durchsuchen und gefundenen Pfad eintragen.")
            )
            detect_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            detect_btn.clicked.connect(lambda _checked=False, k=key:
                                       self._auto_detect(k))
            h.addWidget(detect_btn)

        return container

    def _browse_path(self, key: str, mode: str, file_filter: str):
        """Oeffnet einen QFileDialog und setzt das Ergebnis ins LineEdit."""
        line: QLineEdit = self._inputs[key]
        current = line.text().strip()
        # Startverzeichnis: aktueller Wert wenn vorhanden, sonst Home.
        start = current if current else str(Path.home())
        if mode == "dir":
            result = QFileDialog.getExistingDirectory(
                self, t("Verzeichnis auswaehlen — {key}").format(key=key), start
            )
        else:
            # Bei Datei-Pickern auf das Verzeichnis des aktuellen Wertes
            # vorpositionieren, damit der User nicht in Home landet wenn er
            # nur nochmal in /Program Files schauen will.
            if current:
                start_dir = str(Path(current).parent) if Path(current).parent.exists() else current
            else:
                start_dir = str(Path.home())
            result, _ = QFileDialog.getOpenFileName(
                self,
                t("Datei auswaehlen — {key}").format(key=key),
                start_dir,
                t(file_filter) if file_filter else t("Alle Dateien (*.*)"),
            )
        if not result:
            return
        # Windows liefert Forward-Slashes — konvertieren damit Pfade einheitlich
        # mit Backslashes in der Config landen.
        result = str(Path(result))
        line.setText(result)
        # setText() loest editingFinished nicht aus -> manuell speichern.
        self._save_field(key)

    def _auto_detect(self, key: str):
        """Triggert resolve_executable_path und uebernimmt das Ergebnis."""
        line: QLineEdit = self._inputs[key]
        # Aktuellen Wert temporaer leeren, damit Auto-Detection nicht den
        # bestehenden (existierenden) Pfad einfach zurueckgibt.
        current = line.text().strip()
        cfg = Config()
        prev = cfg.get(key, "")
        found: str | None = None
        try:
            cfg[key] = ""
            cfg.save()
            found = resolve_executable_path(key)
        finally:
            # resolve_executable_path() schreibt bei Treffer selbst zurueck —
            # bei Misserfolg vorherigen User-Wert wiederherstellen.
            if not found:
                cfg[key] = prev
                cfg.save()
        if found:
            line.setText(found)
            self._log(t("{key}: gefunden -> {path}").format(key=key, path=found))
        else:
            # Ursprung wiederherstellen falls vorhanden.
            if current:
                line.setText(current)
            self._log(t("{key}: nichts gefunden (PATH + typische Orte ohne Treffer).").format(key=key))

    def _sync_dump_dir_visible(self, enabled: bool):
        """Die Ordner-Zeile "Handy Lokal Speicher:" nur zeigen, solange der
        Hauptschalter darueber an ist (Stand 05.12.2026)."""
        row = getattr(self, "_dump_dir_row", None)
        if row is None:
            return
        self._set_form_row_visible(getattr(self, "_paths_form", None), row,
                                   getattr(self, "_dump_dir_label", None), bool(enabled))

    @staticmethod
    def _set_form_row_visible(form, field, label, visible: bool) -> None:
        """Eine ganze Formular-Zeile (Label + Feld) aus- oder einblenden."""
        # Qt 6.4+: ganze Form-Zeile (Label + Feld) sauber aus-/einblenden.
        if form is not None and hasattr(form, "setRowVisible"):
            try:
                form.setRowVisible(field, visible)
                return
            except Exception:
                pass
        # Fallback fuer aeltere Qt: Feld + Label einzeln verstecken.
        field.setVisible(visible)
        if label is not None:
            label.setVisible(visible)

    # ------------------------------------------------------------------
    # Secrets (Credential Manager): eigene Zeile, kein Auto-Save
    # ------------------------------------------------------------------

    def _make_secret_row(self, key: str) -> QWidget:
        """Secret-Feld: leer und maskiert, der Status steht als Platzhaltertext.
        Gespeichert wird nur per Enter oder "Übernehmen" nach Validierung,
        geloescht nur per "Entfernen" mit Rueckfrage — nie per Fokuswechsel.
        (Review 26.09.2026: editingFinished schrieb Platzhalter und Teil-
        Eingaben in den Vault und loeschte bei leerem Feld sofort.)"""
        container = QWidget()
        container.setObjectName("pathRow")  # QSS: transparent auf der GroupBox-Karte (wie _make_path_row)
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        line = QLineEdit()
        line.setEchoMode(QLineEdit.EchoMode.Password)
        line.returnPressed.connect(lambda k=key: self._save_secret_field(k))
        self._inputs[key] = line
        apply_btn = QPushButton(t("Übernehmen"))
        apply_btn.setEnabled(False)  # erst mit Eingabe aktiv — zeigt 'noch nicht uebernommen'
        line.textChanged.connect(lambda text, b=apply_btn: b.setEnabled(bool(text.strip())))
        apply_btn.clicked.connect(lambda _checked=False, k=key: self._save_secret_field(k))
        remove_btn = QPushButton(t("Entfernen"))
        remove_btn.setEnabled(False)
        remove_btn.clicked.connect(lambda _checked=False, k=key: self._remove_secret(k))
        self._secret_apply_buttons[key] = apply_btn
        self._secret_remove_buttons[key] = remove_btn
        row.addWidget(line, 1)
        row.addWidget(apply_btn)
        row.addWidget(remove_btn)
        return container

    def _refresh_secret_status(self, key: str, cfg=None):
        """Statustext + Entfernen-Button nachziehen. Eine getippte, noch nicht
        uebernommene Eingabe bleibt stehen (refresh() laeuft bei jedem
        Seitenwechsel)."""
        cfg = cfg or Config()
        line: QLineEdit = self._inputs[key]
        state = cfg.secret_state(key)
        if not line.text().strip():
            line.clear()
        if state == "unreadable":
            line.setPlaceholderText(t("Credential Manager nicht lesbar — Status unbekannt"))
        elif state == "set":
            line.setPlaceholderText(t("gespeichert — neuen Wert eingeben und Übernehmen"))
        else:
            line.setPlaceholderText(t("nicht gesetzt — Wert eingeben und Übernehmen"))
        self._secret_remove_buttons[key].setEnabled(state != "unset")

    @staticmethod
    def _secret_error_text(exc: SecretError) -> str:
        text = t(exc.message)
        return f"{text} ({exc.detail})" if exc.detail else text

    def _save_secret_field(self, key: str) -> bool:
        """Eingabe des Secret-Feldes uebernehmen. True = gespeichert."""
        if self._loading:
            return False
        line: QLineEdit = self._inputs[key]
        if not line.text().strip():
            return False  # leeres Feld = unveraendert; Loeschen nur ueber "Entfernen"
        cfg = Config()
        try:
            cfg[key] = line.text()
            cfg.save()
        except SecretError as exc:
            self._log_alert(t("{key} nicht gespeichert: {reason}").format(
                key=key, reason=self._secret_error_text(exc)))
            return False
        line.clear()
        self._refresh_secret_status(key, cfg)
        self._log(t("{key} gespeichert.").format(key=key))
        return True

    def pending_secret_keys(self) -> list[str]:
        """Secret-Felder mit getippter, noch nicht uebernommener Eingabe."""
        return [k for k in SECRET_KEYS if k in self._inputs and self._inputs[k].text().strip()]

    def pending_secret_texts(self) -> dict[str, str]:
        return {k: self._inputs[k].text() for k in self.pending_secret_keys()}

    def restore_pending_secret_texts(self, texts: dict) -> None:
        """Nach einem Seiten-Neubau (Sprachwechsel) die getippten Eingaben
        zurueckholen."""
        for key, text in (texts or {}).items():
            line = self._inputs.get(key)
            if line is not None and text:
                line.setText(text)

    def _remove_secret(self, key: str):
        question = (t("{key} wirklich aus dem Credential Manager entfernen?") if vault_active()
                    else t("{key} wirklich aus der config.json entfernen?"))
        answer = QMessageBox.question(
            self, t("Zugangsdaten entfernen"),
            question.format(key=key),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        cfg = Config()
        try:
            cfg[key] = ""
            cfg.save()
        except SecretError as exc:
            self._log_alert(t("{key} nicht entfernt: {reason}").format(
                key=key, reason=self._secret_error_text(exc)))
            return
        self._refresh_secret_status(key, cfg)
        self._log(t("{key} entfernt.").format(key=key))

    def on_leave(self):
        """Seitenwechsel: getippte, nicht uebernommene Secrets sichtbar machen —
        sie stehen weiter im Feld, gespeichert ist aber nichts."""
        for key in SECRET_KEYS:
            line = self._inputs.get(key)
            if line is not None and line.text().strip():
                self._log_alert(t("{key}: Eingabe noch nicht übernommen — Enter oder 'Übernehmen' zum Speichern").format(key=key))
        super().on_leave()

    def _connect_auto_save(self):
        """Verbindet jedes Input-Widget mit dem Auto-Save-Handler."""
        for key, widget in self._inputs.items():
            if key in SECRET_KEYS:
                continue  # Secrets: nur Enter/"Übernehmen" (siehe _make_secret_row)
            if isinstance(widget, QLineEdit):
                # editingFinished feuert bei Enter oder Focus-Loss — vermeidet
                # Save-Spam bei jedem Tastendruck.
                widget.editingFinished.connect(lambda k=key: self._save_field(k))
            elif isinstance(widget, QSpinBox):
                widget.valueChanged.connect(lambda _v, k=key: self._save_field(k))
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(lambda _v, k=key: self._save_field(k))
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(lambda _i, k=key: self._save_field(k))

    def _load_values(self):
        self._loading = True
        try:
            cfg = Config()
            for key, widget in self._inputs.items():
                if key in SECRET_KEYS:
                    # Secrets nie ins Feld laden — nur den Status anzeigen.
                    self._refresh_secret_status(key, cfg)
                    continue
                value = cfg.get(key)
                if key == "autocue_dir" and autocue_bridge.uses_bundled(value):
                    # Leer bzw. der alte Vorgabewert ausserhalb von AUTOCUE_HOST
                    # (ohne Besitzerdatei die namensfreie Form, Ordner fehlt hier):
                    # gemeint ist das mitgelieferte autocue (Platzhalter).
                    value = ""
                if isinstance(widget, QLineEdit):
                    widget.setText(str(value or ""))
                elif isinstance(widget, QSpinBox):
                    # NICHT `int(value or 1)`: ein legitim gespeichertes 0
                    # (z.B. zotify_bulk_wait_time = "keine Pause") ist falsy und
                    # wuerde faelschlich als 1 angezeigt. None-aware laden.
                    widget.setValue(int(value) if value is not None else widget.value())
                elif isinstance(widget, QCheckBox):
                    widget.setChecked(bool(value))
                elif isinstance(widget, QComboBox):
                    # Verlaufsstufe: Default (Index 0 = kräftig), wenn noch nichts gespeichert.
                    found = widget.findData(value) if value is not None else -1
                    widget.setCurrentIndex(found if found >= 0 else 0)
            # Ordner-Zeile des Handy Lokal Speichers an seinen Hauptschalter koppeln.
            self._sync_dump_dir_visible(bool(cfg.get("export_copy_to_dump", DEFAULTS["export_copy_to_dump"])))
        finally:
            self._loading = False

    def _save_field(self, key: str):
        """Speichert ein einzelnes geaendertes Feld sofort."""
        if self._loading:
            return
        widget = self._inputs.get(key)
        if widget is None:
            return
        if key in SECRET_KEYS:
            self._save_secret_field(key)  # nie roh in den Vault schreiben
            return
        cfg = Config()
        old_value = cfg.get(key)
        if isinstance(widget, QLineEdit):
            new_value = widget.text()
        elif isinstance(widget, QSpinBox):
            new_value = widget.value()
        elif isinstance(widget, QCheckBox):
            new_value = widget.isChecked()
        elif isinstance(widget, QComboBox):
            new_value = widget.currentData()
        else:
            return
        if key in CREDENTIAL_FORMATS and not str(new_value).strip():
            new_value = ""  # nur Whitespace = leer (normalisiert anzeigen)
            widget.setText("")
        if key in CREDENTIAL_FORMATS and str(new_value).strip():
            if str(new_value).strip() == str(old_value or "").strip():
                return  # unveraendert (auch der Platzhalter) -> keine Meldung
            # Client-ID: gleiche 32-Hex-Regel wie das Secret (strip, klein).
            try:
                new_value = validate_credential(key, new_value)
            except SecretError as exc:
                self._log_alert(t("{key} nicht gespeichert: {reason}").format(
                    key=key, reason=self._secret_error_text(exc)))
                return
            widget.setText(new_value)  # normalisiert anzeigen (setText feuert kein editingFinished)
        if (key == "autocue_dir" and not str(new_value).strip()
                and autocue_bridge.uses_bundled(old_value)):
            return  # leer angezeigt, weil es schon das mitgelieferte meint: nie zurueckschreiben
        if new_value == old_value:
            return  # Kein unnoetiges Schreiben wenn nichts geaendert wurde
        cfg[key] = new_value
        cfg.save()
        self._log(t("{key} gespeichert.").format(key=key))
        # Schriftgrößen live auf die gesamte App anwenden (ohne Neustart).
        if key.startswith("font_") or key == "ui_gradients":
            self._reapply_theme()

    def _reapply_theme(self):
        """Wendet das QSS mit den aktuellen Schriftgrößen sofort auf die
        gesamte App an (live, kein Neustart noetig)."""
        from PySide6.QtWidgets import QApplication
        from musicautomate.gui.styles import themed_stylesheet
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(themed_stylesheet())
