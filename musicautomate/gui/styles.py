"""
Dark Theme Stylesheet fuer MusicAutomate — BEATPORT REDESIGN.

Oeffentliche API:
(FONT_DEFAULTS, FONT_GROUPS, build_theme(), themed_stylesheet(), DARK_THEME,
BEATPORT_GREEN, start_button_fg()) — dazu load_bundled_fonts(), ui_font(),
FONT_FAMILY / FONT_FALLBACKS / MONO_FAMILY.

==> BAUSTEINE <==
    gui/widgets/beatport_widgets.py: HeroHeader, PlayButton, Badge-/PillDelegate,
    PlaylistTiles, PlayerBar. Schalter unten: PLAYER_BAR, PLAYLIST_TILES.

==> LAYOUT <==
    LAYOUT = "topbar"    # Module als Tabs oben (Default)
    LAYOUT = "sidebar"   # klassische Seitenleiste

==> DREI THEMES <==
    ACTIVE_THEME = "beatport"  # Beatport-Look (Default): Near-Black, Gruen-Verlaeufe, Aeonik
    ACTIVE_THEME = "clean"     # voriges Redesign (Anthrazit + Coral)
    ACTIVE_THEME = "classic"   # Original (Marine-Blau)

Schrift: FONT_FAMILY ("Aeonik") ist Beatports Hausschrift. Die .ttf-Dateien
liegen in musicautomate/resources/fonts/;
load_bundled_fonts() registriert sie beim Start. Fehlen sie, faellt Qt auf
FONT_FALLBACKS (Geist, Segoe UI) zurueck.
Anderen Namen? Nur FONT_FAMILY aendern — das QSS liest __FONT_FAMILY__.
"""

# Welches Theme aktiv ist. "beatport" = Beatport-Redesign, "clean" = voriges Redesign, "classic" = Original.
ACTIVE_THEME = "beatport"

# Das EINE Gruen der App: Beatport-Gruen (hsl 155/100%/50%). Pages und Widgets
# importieren die Konstante (Cover-Log, Finder-Marker, Export-Tabelle,
# Progress-Done); im Classic-QSS unten steht derselbe Wert als Literal plus
# daraus abgeleitete Hover-/Disabled-Toene (gleicher Farbton 155).
# Regressionsbremse: tests/test_gui_beatport_green.py.
BEATPORT_GREEN = "#01ff95"

# Schriftfarbe des Start-Buttons je Theme — clean: roter Akzent mit weisser
# Schrift, classic: Beatport-Gruen mit dunkler Schrift (wie bei Beatport
# selbst). base_page tintet das Button-Icon damit; ein weisses Glyph saesse
# sonst unsichtbar auf Neon-Gruen.
START_BTN_FG = {"beatport": "#0e0e10", "clean": "#ffffff", "classic": "#0e0e10"}


def start_button_fg() -> str:
    return START_BTN_FG.get(ACTIVE_THEME, "#ffffff")


# Grundlayout (Beatport-Theme): "topbar" = Module als Tabs in einer Leiste oben
# (wie beatport.com), "sidebar" = klassische Seitenleiste. main_window._setup_ui
# liest die Konstante; Umstellen + App-Neustart genuegt.
LAYOUT = "topbar"

# Beatport-Bausteine (gui/widgets/beatport_widgets.py), einzeln abschaltbar:
PLAYER_BAR = True       # Player-artige Leiste unter dem Log (Lauf, Fortschritt, Stop)
PLAYLIST_TILES = True   # Downloader/Finder: Cover-Kacheln statt Playlist-Zeilen

# Schrift-Route (Beatport-Theme). Aeonik = Beatports Hausschrift (kommerziell,
# nicht im Repo). Dateien nach resources/fonts/ legen -> load_bundled_fonts().
# Fehlt sie, greift der naechste Fallback (Geist ist frei/OFL, sonst Segoe UI).
FONT_FAMILY = "Aeonik"
FONT_FALLBACKS: tuple[str, ...] = ("Geist", "Segoe UI")
MONO_FAMILY = "Geist Mono"
MONO_FALLBACKS: tuple[str, ...] = ("Cascadia Code", "Consolas")

# Beatport-Gruen-Verlauf (Start-Button, Progress, Checkbox, aktive Nav).
BEATPORT_GRADIENT = ("#01ff95", "#00e3c2")

# ----------------------------------------------------------------------
# Farbverlaeufe (Beatport-Theme). Drei Stufen, live umschaltbar ueber
# Einstellungen > Darstellung (Config-Key "ui_gradients"). Das QSS traegt pro
# Rolle einen Platzhalter (__G_*__); build_theme() setzt die Werte der Stufe
# ein. "aus" liefert flache Farben — so bleibt jede Stelle im QSS gueltig.
# Qt-Hinweise: rgba() nimmt Alpha als 0-255; Verlaeufe brauchen die
# Kurzform "background:" (nicht background-color); plain QWidget-Container
# malen QSS-Hintergruende nur mit WA_StyledBackground (base_page/main_window).
# ----------------------------------------------------------------------
ACTIVE_GRADIENTS = "kräftig"
GRADIENT_CHOICES: list[tuple[str, str]] = [
    ("kräftig", "Kräftig"),
    ("dezent", "Dezent"),
    ("aus", "Aus (flach)"),
]


def _lg(x1, y1, x2, y2, *stops) -> str:
    """qlineargradient(...)-String; stops = (position, farbe)."""
    s = ", ".join(f"stop:{p} {c}" for p, c in stops)
    return f"qlineargradient(x1:{x1}, y1:{y1}, x2:{x2}, y2:{y2}, {s})"


GRADIENT_ROLES: dict[str, dict[str, str]] = {
    "kräftig": {
        "__G_PRIMARY__":       _lg(0, 0, 1, 1, (0, "#01ff95"), (1, "#00d4d8")),   # Start/Ausfuehren
        "__G_PRIMARY_HOVER__": _lg(0, 0, 1, 1, (0, "#33ffaa"), (1, "#2fe3e6")),
        "__G_NAV_ACTIVE__":    _lg(0, 0, 1, 0, (0, "rgba(1,255,149,56)"), (1, "rgba(1,255,149,0)")),
        "__G_HERO__":          _lg(0, 0, 1, 0, (0, "rgba(1,255,149,56)"), (0.45, "rgba(1,255,149,15)"), (1, "rgba(1,255,149,0)")),
        "__G_THEAD__":         _lg(0, 0, 0, 1, (0, "rgba(1,255,149,38)"), (1, "rgba(1,255,149,8)")),
        "__G_PROGRESS__":      _lg(0, 0, 1, 0, (0, "#01ff95"), (1, "#00d4d8")),
        "__G_CHECK__":         _lg(0, 0, 1, 1, (0, "#01ff95"), (1, "#00d4d8")),
        "__G_SIDEBAR__":       _lg(0, 0, 0, 1, (0, "rgba(1,255,149,46)"), (0.14, "#141414"), (1, "#141414")),
    },
    "dezent": {
        "__G_PRIMARY__":       _lg(0, 0, 1, 1, (0, "#01ff95"), (1, "#01f0b0")),
        "__G_PRIMARY_HOVER__": _lg(0, 0, 1, 1, (0, "#33ffaa"), (1, "#33f5c0")),
        "__G_NAV_ACTIVE__":    _lg(0, 0, 1, 0, (0, "rgba(1,255,149,28)"), (1, "rgba(1,255,149,0)")),
        "__G_HERO__":          _lg(0, 0, 1, 0, (0, "rgba(1,255,149,22)"), (0.6, "rgba(1,255,149,0)"), (1, "rgba(1,255,149,0)")),
        "__G_THEAD__":         _lg(0, 0, 0, 1, (0, "rgba(1,255,149,18)"), (1, "rgba(1,255,149,3)")),
        "__G_PROGRESS__":      _lg(0, 0, 1, 0, (0, "#01ff95"), (1, "#01f0b0")),
        "__G_CHECK__":         "#01ff95",
        "__G_SIDEBAR__":       _lg(0, 0, 0, 1, (0, "rgba(1,255,149,20)"), (0.14, "#141414"), (1, "#141414")),
    },
    "aus": {
        "__G_PRIMARY__":       "#01ff95",
        "__G_PRIMARY_HOVER__": "#33ffaa",
        "__G_NAV_ACTIVE__":    "rgba(1,255,149,25)",
        "__G_HERO__":          "#141414",
        "__G_THEAD__":         "#1a1a1a",
        "__G_PROGRESS__":      "#01ff95",
        "__G_CHECK__":         "#01ff95",
        "__G_SIDEBAR__":       "#141414",
    },
}


def _apply_gradients(css: str, level: str | None) -> str:
    roles = GRADIENT_ROLES.get(level or ACTIVE_GRADIENTS) or GRADIENT_ROLES[ACTIVE_GRADIENTS]
    for key, value in roles.items():
        css = css.replace(key, value)
    return css


def _families_css(primary: str, fallbacks: tuple[str, ...], generic: str) -> str:
    return ", ".join(f"'{f}'" for f in (primary, *fallbacks)) + f", {generic}"


def load_bundled_fonts() -> list[str]:
    """Registriert alle .otf/.ttf aus musicautomate/resources/fonts/ in der
    QFontDatabase (Qt kann kein woff/woff2). Vor dem ersten setFont() aufrufen
    (app.py). Gibt die geladenen Familiennamen zurueck; fehlender Ordner = []."""
    from pathlib import Path
    try:
        from PySide6.QtGui import QFontDatabase
    except ImportError:
        return []
    fonts_dir = Path(__file__).resolve().parent.parent / "resources" / "fonts"
    loaded: list[str] = []
    if not fonts_dir.is_dir():
        return loaded
    for f in sorted(fonts_dir.iterdir()):
        if f.suffix.lower() not in (".otf", ".ttf"):
            continue
        fid = QFontDatabase.addApplicationFont(str(f))
        if fid >= 0:
            loaded.extend(QFontDatabase.applicationFontFamilies(fid))
    return loaded


def ui_font(point_size: int = 10):
    """App-Font mit Fallback-Kette (QFont.setFamilies): Aeonik -> Geist -> Segoe UI."""
    from PySide6.QtGui import QFont
    font = QFont()
    font.setFamilies([FONT_FAMILY, *FONT_FALLBACKS])
    font.setPointSize(point_size)
    return font


# Schriftgrößen-Gruppen: key -> Default-px. (Unverändert — beide Themes teilen sie.)
FONT_DEFAULTS: dict[str, int] = {
    "font_menu": 17,     # Sidebar-Navigation (Buttons)
    "font_title": 20,    # Seiten-Überschriften (pageTitle)
    "font_body": 13,     # Allgemeiner Text / Basis, Sidebar-Abschnitte, GroupBox
    "font_input": 13,    # Eingabefelder: Textfeld / Spinner / Dropdown / Checkbox
    "font_button": 13,   # Buttons (generisch)
    "font_table": 12,    # Tabellen + Spaltenköpfe
    "font_console": 12,  # Log-/Konsolen-Ausgabe
    "font_status": 12,   # Status-/Untertitel-Zeilen + Progressbar
}

FONT_GROUPS: list[tuple[str, str]] = [
    ("font_menu", "Menü / Sidebar"),
    ("font_title", "Überschriften"),
    ("font_body", "Text allgemein"),
    ("font_input", "Eingabefelder"),
    ("font_button", "Buttons"),
    ("font_table", "Tabellen"),
    ("font_console", "Konsole / Log"),
    ("font_status", "Statuszeilen"),
]


# ======================================================================
# CLEAN — minimalistisches Redesign
# Neutrale Anthrazit-Flächen statt Marine-Blau, eine zurückhaltende Akzent-
# farbe (Coral #e94560, aus dem App-Icon), Haarlinien statt 2px-Kanten,
# mehr Luft, flachere Hierarchie. Start = gefüllter Akzent, Stop/Danger =
# ruhiger Neutral-Button mit farbiger Schrift.
# ======================================================================
_THEME_CLEAN = """
QMainWindow, QWidget {
    background-color: #141417;
    color: #ececed;
    font-family: 'Segoe UI', sans-serif;
    font-size: __FONT_BODY__px;
}

/* Sidebar */
#sidebar {
    background-color: #1b1b1f;
    border-right: 1px solid #2a2a30;
    min-width: 260px;
    max-width: 260px;
}

#sidebar QPushButton {
    background-color: transparent;
    color: #9b9ba3;
    border: none;
    border-radius: 7px;
    padding: 10px 14px;
    text-align: left;
    font-size: __FONT_MENU__px;
    font-weight: 500;
}

#sidebar QPushButton:hover {
    background-color: #222227;
    color: #ececed;
}

#sidebar QPushButton:checked {
    background-color: #241a1e;
    color: #e94560;
    font-weight: 600;
    border-left: 2px solid #e94560;
    padding-left: 12px;
}

#sidebar QLabel#sidebarHeader {
    color: #56565d;
    font-size: __FONT_BODY__px;
    font-weight: 700;
    text-transform: uppercase;
    padding: 16px 14px 5px 14px;
    letter-spacing: 1px;
}

#sidebar QLabel#sidebarSeparator {
    background-color: #232328;
    min-height: 1px;
    max-height: 1px;
    margin: 8px 14px;
}

/* Content area */
#contentArea {
    background-color: #141417;
}

/* Log Panel */
#logPanel {
    background-color: #1b1b1f;
    border-top: 1px solid #2a2a30;
}

#logPanel QTextEdit {
    background-color: #0e0e10;
    color: #b8b8c0;
    border: 1px solid #2a2a30;
    border-radius: 6px;
    font-family: 'Cascadia Code', 'Consolas', monospace;
    font-size: __FONT_CONSOLE__px;
    padding: 6px;
    selection-background-color: #e94560;
}

/* Buttons — generisch: ruhiger Neutral-Button mit Haarlinie */
QPushButton {
    background-color: #222227;
    color: #dcdce0;
    border: 1px solid #2a2a30;
    border-radius: 7px;
    padding: 9px 18px;
    font-weight: 500;
    font-size: __FONT_BUTTON__px;
    min-height: 20px;
}

QPushButton:hover {
    background-color: #2b2b31;
    border-color: #34343b;
}

QPushButton:pressed {
    background-color: #1a1a1e;
}

QPushButton:disabled {
    background-color: #18181b;
    color: #45454d;
    border-color: #232328;
}

/* Start / primäre Aktion = gefüllter Akzent */
QPushButton#startBtn, QPushButton#execBtn {
    background-color: #e94560;
    color: #ffffff;
    border: none;
    font-weight: 600;
}
QPushButton#startBtn:hover, QPushButton#execBtn:hover {
    background-color: #f25670;
}
QPushButton#startBtn:pressed, QPushButton#execBtn:pressed {
    background-color: #d23a53;
}
QPushButton#startBtn:disabled, QPushButton#execBtn:disabled {
    background-color: #3a2329;
    color: #b67e87;
}

/* Stop = ruhiger Neutral-Button, rote Schrift als Signal */
QPushButton#stopBtn {
    background-color: #222227;
    color: #e8848c;
    border: 1px solid #2a2a30;
}
QPushButton#stopBtn:hover {
    background-color: #2b2b31;
    border-color: #4a2a30;
}
QPushButton#stopBtn:disabled {
    background-color: #18181b;
    color: #5a4549;
    border-color: #232328;
}

/* Danger (z.B. Reset Skip-Liste) = wie Stop, dezent rot */
QPushButton#dangerBtn {
    background-color: #222227;
    color: #e8848c;
    border: 1px solid #2a2a30;
}
QPushButton#dangerBtn:hover {
    background-color: #2e2024;
    border-color: #5a2a32;
    color: #f29aa1;
}
QPushButton#dangerBtn:disabled {
    background-color: #18181b;
    color: #5a4549;
    border-color: #232328;
}

/* Tables */
QTableWidget {
    background-color: #0e0e10;
    color: #ececed;
    border: 1px solid #2a2a30;
    border-radius: 7px;
    gridline-color: #1f1f24;
    selection-background-color: #2c2c34;
    font-size: __FONT_TABLE__px;
}

QTableWidget::item {
    padding: 5px 8px;
}

QHeaderView::section {
    background-color: #1b1b1f;
    color: #9b9ba3;
    border: none;
    border-bottom: 1px solid #2a2a30;
    padding: 8px 8px;
    font-weight: 600;
    font-size: __FONT_TABLE__px;
}

/* Inputs (siehe Original-Hinweis zu Drag-Select: minimales Padding,
   Höhe über min-height, beim :focus nur Farbe wechseln) */
QLineEdit, QSpinBox {
    background-color: #0e0e10;
    color: #ececed;
    border: 1px solid #2a2a30;
    border-radius: 5px;
    padding: 2px 9px;
    font-size: __FONT_INPUT__px;
    min-height: 28px;
    selection-background-color: #e94560;
}

QLineEdit:focus, QSpinBox:focus {
    border: 1px solid #e94560;
}

/* Hinweis: ::placeholder ist KEIN gueltiger Qt-QSS-Selektor (wurde still
   ignoriert). Die Placeholder-Farbe wird stattdessen ueber die QPalette-Rolle
   PlaceholderText beim App-Start gesetzt (musicautomate/app.py). */

/* ComboBox */
QComboBox {
    background-color: #0e0e10;
    color: #ececed;
    border: 1px solid #2a2a30;
    border-radius: 5px;
    padding: 0px 10px;  /* vertikal 0: Padding wuerde das Popup abschneiden */
    min-height: 28px;
    font-size: __FONT_INPUT__px;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #1b1b1f;
    color: #ececed;
    border: 1px solid #2a2a30;
    selection-background-color: #241a1e;
}

/* Progress Bar */
QProgressBar {
    background-color: #0e0e10;
    border: 1px solid #2a2a30;
    border-radius: 5px;
    text-align: center;
    color: #ececed;
    font-size: __FONT_STATUS__px;
    font-weight: 600;
    min-height: 22px;
}

QProgressBar::chunk {
    background-color: #e94560;
    border-radius: 4px;
}

/* Scroll bars */
QScrollBar:vertical {
    background-color: transparent;
    width: 10px;
    border: none;
}

QScrollBar::handle:vertical {
    background-color: #34343b;
    border-radius: 5px;
    min-height: 30px;
}

QScrollBar::handle:vertical:hover {
    background-color: #45454d;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background-color: transparent;
    height: 10px;
    border: none;
}

QScrollBar::handle:horizontal {
    background-color: #34343b;
    border-radius: 5px;
    min-width: 30px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

/* Splitter */
QSplitter::handle {
    background-color: #2a2a30;
}

QSplitter::handle:vertical {
    height: 2px;
}

/* Labels */
QLabel#pageTitle {
    color: #ececed;
    font-size: __FONT_TITLE__px;
    font-weight: 600;
    padding: 0px;
}

QLabel#subtitle {
    color: #67676f;
    font-size: __FONT_STATUS__px;
}

QLabel#statusLabel {
    color: #9b9ba3;
    font-size: __FONT_STATUS__px;
}

/* Checkbox */
QCheckBox {
    color: #ececed;
    spacing: 8px;
    font-size: __FONT_INPUT__px;
}

QCheckBox::indicator {
    width: __CB_IND__px;
    height: __CB_IND__px;
    border: 1px solid #2a2a30;
    border-radius: 4px;
    background-color: #0e0e10;
}

QCheckBox::indicator:hover {
    border-color: #45454d;
}

QCheckBox::indicator:checked {
    background-color: #e94560;
    border-color: #e94560;
}

/* Group box */
QGroupBox {
    border: 1px solid #2a2a30;
    border-radius: 10px;
    margin-top: __GB_MARGIN__px;
    padding-top: __GB_PADTOP__px;
    font-weight: 600;
    font-size: __FONT_BODY__px;
    color: #ececed;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
}
"""


# ======================================================================
# CLASSIC — unverändertes Original (1:1 aus dem alten styles.py).
# Hier nur, damit man per ACTIVE_THEME zurückschalten kann.
# ======================================================================
_THEME_CLASSIC = """
QMainWindow, QWidget {
    background-color: #1a1a2e;
    color: #e0e0e0;
    font-family: 'Segoe UI', sans-serif;
    font-size: __FONT_BODY__px;
}

/* Sidebar */
#sidebar {
    background-color: #16213e;
    border-right: 1px solid #0f3460;
    min-width: 260px;
    max-width: 260px;
}

#sidebar QPushButton {
    background-color: transparent;
    color: #a0a0b8;
    border: none;
    border-radius: 6px;
    padding: 10px 14px;
    text-align: left;
    font-size: __FONT_MENU__px;
    font-weight: 500;
}

#sidebar QPushButton:hover {
    background-color: #1a2744;
    color: #e0e0e0;
}

#sidebar QPushButton:checked {
    background-color: #0f3460;
    color: #e94560;
    font-weight: 600;
}

#sidebar QLabel#sidebarHeader {
    color: #5a5a78;
    font-size: __FONT_BODY__px;
    font-weight: 700;
    text-transform: uppercase;
    padding: 14px 14px 4px 14px;
    letter-spacing: 1px;
}

#sidebar QLabel#sidebarSeparator {
    background-color: #0f3460;
    min-height: 1px;
    max-height: 1px;
    margin: 6px 12px;
}

#contentArea {
    background-color: #1a1a2e;
}

#logPanel {
    background-color: #16213e;
    border-top: 1px solid #0f3460;
}

#logPanel QTextEdit {
    background-color: #0f0f23;
    color: #c0c0d0;
    border: 1px solid #2a2a4a;
    border-radius: 4px;
    font-family: 'Cascadia Code', 'Consolas', monospace;
    font-size: __FONT_CONSOLE__px;
    padding: 4px;
    selection-background-color: #e94560;
}

QPushButton {
    background-color: #0f3460;
    color: #e0e0e0;
    border: none;
    border-radius: 6px;
    padding: 10px 20px;
    font-weight: 500;
    font-size: __FONT_BUTTON__px;
    min-height: 20px;
}

QPushButton:hover { background-color: #1a4a80; }
QPushButton:pressed { background-color: #0a2a4a; }
QPushButton:disabled { background-color: #1a1a2e; color: #4a4a5a; }

/* Start = Beatport-Gruen (#01ff95) mit dunkler Schrift wie bei Beatport;
   Hover/Pressed/Disabled sind Helligkeitsstufen desselben Farbtons (155). */
QPushButton#startBtn { background-color: #01ff95; color: #0e0e10; }
QPushButton#startBtn:hover { background-color: #33ffaa; }
QPushButton#startBtn:pressed { background-color: #00d67d; }
QPushButton#startBtn:disabled { background-color: #165a3e; color: #b6d3c7; }

QPushButton#stopBtn { background-color: #8b2232; color: #ffffff; }
QPushButton#stopBtn:hover { background-color: #a5324a; }
QPushButton#stopBtn:disabled { background-color: #4a1820; color: #d8b8c0; }

QPushButton#dangerBtn { background-color: #8b2232; color: #ffffff; }
QPushButton#dangerBtn:hover { background-color: #a5324a; }
QPushButton#dangerBtn:disabled { background-color: #4a1820; color: #d8b8c0; }

QTableWidget {
    background-color: #0f0f23;
    color: #e0e0e0;
    border: 1px solid #2a2a4a;
    border-radius: 4px;
    gridline-color: #2a2a4a;
    selection-background-color: #0f3460;
    font-size: __FONT_TABLE__px;
}

QTableWidget::item { padding: 4px 8px; }

QHeaderView::section {
    background-color: #16213e;
    color: #a0a0b8;
    border: none;
    border-bottom: 2px solid #0f3460;
    padding: 6px 8px;
    font-weight: 600;
    font-size: __FONT_TABLE__px;
}

QLineEdit, QSpinBox {
    background-color: #0f0f23;
    color: #e0e0e0;
    border: 1px solid #2a2a4a;
    border-radius: 4px;
    padding: 2px 8px;
    font-size: __FONT_INPUT__px;
    min-height: 26px;
    selection-background-color: #e94560;
}

QLineEdit:focus, QSpinBox:focus { border: 1px solid #e94560; }

QComboBox {
    background-color: #0f0f23;
    color: #e0e0e0;
    border: 1px solid #2a2a4a;
    border-radius: 4px;
    padding: 0px 10px;  /* vertikal 0: Padding wuerde das Popup abschneiden */
    min-height: 28px;
    font-size: __FONT_INPUT__px;
}

QComboBox::drop-down { border: none; width: 24px; }

QComboBox QAbstractItemView {
    background-color: #16213e;
    color: #e0e0e0;
    border: 1px solid #0f3460;
    selection-background-color: #0f3460;
}

QProgressBar {
    background-color: #0f0f23;
    border: 1px solid #2a2a4a;
    border-radius: 4px;
    text-align: center;
    color: #e0e0e0;
    font-size: __FONT_STATUS__px;
    font-weight: 600;
    min-height: 22px;
}

QProgressBar::chunk { background-color: #e94560; border-radius: 3px; }

QScrollBar:vertical { background-color: #0f0f23; width: 10px; border: none; }
QScrollBar::handle:vertical { background-color: #2a2a4a; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background-color: #3a3a5a; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background-color: #0f0f23; height: 10px; border: none; }
QScrollBar::handle:horizontal { background-color: #2a2a4a; border-radius: 5px; min-width: 30px; }

QSplitter::handle { background-color: #0f3460; }
QSplitter::handle:vertical { height: 3px; }

QLabel#pageTitle { color: #e0e0e0; font-size: __FONT_TITLE__px; font-weight: 700; padding: 0px; }
QLabel#subtitle { color: #7a7a8a; font-size: __FONT_STATUS__px; }
QLabel#statusLabel { color: #a0a0b8; font-size: __FONT_STATUS__px; }

QCheckBox { color: #e0e0e0; spacing: 6px; font-size: __FONT_INPUT__px; }
QCheckBox::indicator {
    width: __CB_IND__px; height: __CB_IND__px;
    border: 1px solid #2a2a4a; border-radius: 3px;
    background-color: #0f0f23;
}
QCheckBox::indicator:checked { background-color: #e94560; border-color: #e94560; }

QGroupBox {
    border: 1px solid #2a2a4a;
    border-radius: 6px;
    margin-top: __GB_MARGIN__px;
    padding-top: __GB_PADTOP__px;
    font-weight: 600;
    font-size: __FONT_BODY__px;
    color: #a0a0b8;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; }
"""



# ======================================================================
# BEATPORT — Redesign im Look von beatport.com
# Near-Black-Flaechen (#0e0e10 / #141414), Haarlinien #232323, Beatport-
# Gruen #01ff95 als einziger Akzent (Verlauf nach Teal #00e3c2), Ghost-
# Buttons mit gruenem Hover, Start = gefuellte Gruen-Pill mit dunkler Schrift,
# Tabellen als Karten mit Uppercase-Header. Schrift: __FONT_FAMILY__.
# ======================================================================
_THEME_BEATPORT = """
QMainWindow, QWidget {
    background-color: #0e0e10;
    color: #ffffff;
    font-family: __FONT_FAMILY__;
    font-size: __FONT_BODY__px;
}

/* Sidebar */
#sidebar {
    background: __G_SIDEBAR__;
    border-right: 1px solid #232323;
    min-width: 240px;
    max-width: 240px;
}
#sidebar QLabel { background: transparent; }

#sidebar QPushButton {
    background-color: transparent;
    color: #b3b3b3;
    border: none;
    border-radius: 6px;
    padding: 10px 12px;
    text-align: left;
    font-size: __FONT_MENU__px;
    font-weight: 600;
}
#sidebar QPushButton:hover {
    background-color: #1a1a1a;
    color: #ffffff;
}
#sidebar QPushButton:checked {
    background: __G_NAV_ACTIVE__;
    color: #ffffff;
    border-left: 3px solid #01ff95;
    padding-left: 9px;
}

#sidebar QLabel#sidebarHeader {
    color: #6b6b6b;
    font-size: __FONT_STATUS__px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 2px;
    padding: 18px 12px 6px 12px;
}
#sidebar QLabel#sidebarSeparator {
    background-color: #232323;
    min-height: 1px;
    max-height: 1px;
    margin: 10px 12px;
}

/* Content area */
#contentArea { background-color: #0e0e10; }

/* Log-Toolbar kompakter (Ghost-Buttons, kleine Filter) */
#logPanel QPushButton { padding: 4px 10px; font-size: __FONT_STATUS__px; min-height: 0px; }
#logPanel QLineEdit { padding: 3px 8px; min-height: 22px; font-size: __FONT_STATUS__px; }
#logPanel QComboBox { padding: 0px 8px; min-height: 28px; font-size: __FONT_STATUS__px; }

/* Log Panel */
#logPanel {
    background-color: #0e0e10;
    border-top: 1px solid #232323;
}
#logPanel QLabel { background: transparent; }
#logPanel QTextEdit {
    background-color: #0e0e10;
    color: #b3b3b3;
    border: none;
    border-top: 1px solid #1a1a1a;
    border-radius: 0px;
    font-family: __FONT_MONO__;
    font-size: __FONT_CONSOLE__px;
    padding: 6px 12px;
    selection-background-color: #01ff95;
    selection-color: #0e0e10;
}

/* Buttons — Ghost mit Haarlinie, Hover gruen (wie beatport.com "Log In") */
QPushButton {
    background-color: transparent;
    color: #b3b3b3;
    border: 1px solid #2b2b2b;
    border-radius: 6px;
    padding: 8px 14px;
    font-weight: 600;
    font-size: __FONT_BUTTON__px;
    min-height: 20px;
}
QPushButton:hover { color: #ffffff; border-color: #01ff95; }
QPushButton:pressed { background-color: #1a1a1a; }
QPushButton:disabled { color: #4a4a4a; border-color: #232323; }

/* Start / Ausfuehren = Play-Button: Gruen-Verlauf, dunkle Schrift, runde Pill */
QPushButton#startBtn, QPushButton#execBtn {
    background: __G_PRIMARY__;
    color: #0e0e10;
    border: none;
    border-radius: 20px;
    padding: 10px 22px;
    font-weight: 800;
}
QPushButton#startBtn:hover, QPushButton#execBtn:hover {
    background: __G_PRIMARY_HOVER__;
}
QPushButton#startBtn:pressed, QPushButton#execBtn:pressed { background: #00d67d; }
QPushButton#startBtn:disabled, QPushButton#execBtn:disabled { background: #123d2b; color: #5f8f7a; }

/* Stop = runde Ghost-Pill */
QPushButton#stopBtn {
    background-color: transparent;
    color: #b3b3b3;
    border: 1px solid #333333;
    border-radius: 20px;
    padding: 10px 22px;
}
QPushButton#stopBtn:hover { color: #ffffff; border-color: #ffffff; }
QPushButton#stopBtn:disabled { color: #3a3a3a; border-color: #232323; }

/* Danger (Reset Skip-Liste, Aus Skip-Liste entfernen) */
QPushButton#dangerBtn { background-color: transparent; color: #ff5c5c; border: 1px solid #2b2b2b; }
QPushButton#dangerBtn:hover { border-color: #ff5c5c; background-color: rgba(255,92,92,20); }
QPushButton#dangerBtn:disabled { color: #4a3030; border-color: #232323; }

/* Tables = Karten */
QTableWidget {
    background-color: #141414;
    alternate-background-color: #141414;
    color: #ffffff;
    border: 1px solid #232323;
    border-radius: 8px;
    gridline-color: #1f1f1f;
    selection-background-color: #1e2a24;
    selection-color: #ffffff;
    font-size: __FONT_TABLE__px;
}
QTableWidget::item { padding: 8px 12px; }
QTableWidget::item:hover { background-color: #1a1a1a; }
QHeaderView::section {
    background: __G_THEAD__;
    color: #8c8c8c;
    border: none;
    border-bottom: 1px solid rgba(1,255,149,77);
    padding: 9px 12px;
    font-weight: 700;
    font-size: __FONT_TABLE__px;
    text-transform: uppercase;
    letter-spacing: 1px;
}
QTableCornerButton::section { background-color: #141414; border: none; }

/* Inputs (Drag-Select-Hinweis aus dem Original gilt weiter: Hoehe ueber
   min-height, beim :focus nur die Farbe wechseln) */
QLineEdit, QSpinBox {
    background-color: #0e0e10;
    color: #ffffff;
    border: 1px solid #2b2b2b;
    border-radius: 6px;
    padding: 2px 10px;
    font-size: __FONT_INPUT__px;
    min-height: 28px;
    selection-background-color: #01ff95;
    selection-color: #0e0e10;
}
QLineEdit:focus, QSpinBox:focus { border: 1px solid #01ff95; }

/* ComboBox */
QComboBox {
    background-color: #141414;
    color: #ffffff;
    border: 1px solid #2b2b2b;
    border-radius: 6px;
    /* KEIN vertikales Padding: Qt vererbt es an den Popup-Rahmen und schneidet
       die Liste ab (2 Eintraege -> 1,5 sichtbar, Scrollpfeil). Hoehe ueber
       min-height (Review 06.09.2026). */
    padding: 0px 10px;
    min-height: 28px;
    font-size: __FONT_INPUT__px;
    font-weight: 600;
}
QComboBox:hover { border-color: #01ff95; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background-color: #141414;
    color: #ffffff;
    border: 1px solid #2b2b2b;
    selection-background-color: rgba(1,255,149,41);
    selection-color: #ffffff;
    outline: none;
}

/* Progress — flache Player-Leiste mit Gruen-Verlauf */
QProgressBar {
    background-color: #1f1f1f;
    border: 1px solid #2b2b2b;
    border-radius: 4px;
    text-align: center;
    color: #ffffff;
    font-size: __FONT_STATUS__px;
    font-weight: 700;
    min-height: 22px;
}
QProgressBar::chunk {
    background: __G_PROGRESS__;
    border-radius: 3px;
}

/* Scroll bars */
QScrollBar:vertical { background-color: transparent; width: 10px; border: none; }
QScrollBar::handle:vertical { background-color: #333333; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background-color: #4a4a4a; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background-color: transparent; height: 10px; border: none; }
QScrollBar::handle:horizontal { background-color: #333333; border-radius: 5px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }

/* Splitter */
QSplitter::handle { background-color: #232323; }
QSplitter::handle:vertical { height: 2px; }

/* Labels */
QLabel#pageTitle {
    color: #ffffff;
    font-size: __FONT_TITLE__px;
    font-weight: 800;
    letter-spacing: -1px;
    padding: 0px;
    background: transparent;
}
QLabel#subtitle { color: #b3b3b3; font-size: __FONT_STATUS__px; background: transparent; }
QLabel#statusLabel { color: #8c8c8c; font-size: __FONT_STATUS__px; background: transparent; }

/* Checkbox */
QCheckBox { color: #ffffff; spacing: 10px; font-size: __FONT_INPUT__px; background: transparent; }
QCheckBox::indicator {
    width: __CB_IND__px;
    height: __CB_IND__px;
    border: 1px solid #333333;
    border-radius: 4px;
    background-color: #0e0e10;
}
QCheckBox::indicator:hover { border-color: #01ff95; }
QCheckBox::indicator:checked {
    background: __G_CHECK__;
    border-color: #01ff95;
}

/* Group box = Karte (Settings) */
QGroupBox {
    background-color: #141414;
    border: 1px solid #232323;
    border-radius: 8px;
    margin-top: __GB_MARGIN__px;
    padding-top: __GB_PADTOP__px;
    font-weight: 700;
    font-size: __FONT_BODY__px;
    color: #ffffff;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
    background-color: #0e0e10;
    text-transform: uppercase;
    letter-spacing: 2px;
}
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QWidget#pathRow { background: transparent; }
QScrollArea { background: transparent; border: none; }

/* Dialoge (QMessageBox: Export bestaetigen, Beenden; SkipListDialog) */
QMessageBox { background-color: #141414; }
QMessageBox QLabel { background: transparent; color: #ffffff; font-size: __FONT_BODY__px; }
QDialog { background-color: #0e0e10; }
"""

# QSS der Beatport-Bausteine (Topbar, HeroHeader, 4px-Fortschrittsleisten,
# PlayerBar, PlaylistTiles). Die Widgets werden unabhaengig vom Theme gebaut
# (base_page/main_window) — darum haengt build_theme() diesen Block an JEDES
# Template; in clean/classic waren Hero und Player-Leiste sonst unstyled und
# die 4px-Bars fielen auf die generische 22px-QProgressBar-Regel zurueck.
_WIDGETS_QSS = """
/* Topbar (optionale Layout-Variante) */
#topbar {
    background-color: #0e0e10;
    border-bottom: 1px solid #232323;
}
#topbar QLabel { background: transparent; }
#topbar QPushButton {
    background-color: transparent;
    color: #b3b3b3;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    min-height: 58px;   /* 60px Leiste minus 2px Unterstreichung: Tab fuellt die Leiste */
    padding: 0 12px;
    font-size: __FONT_MENU__px;
    font-weight: 600;
}
#topbar QPushButton:hover { color: #ffffff; border-bottom: 2px solid rgba(1,255,149,140); }
#topbar QPushButton:checked { color: #ffffff; border-bottom: 2px solid #01ff95; }
#topbar QLabel#topbarTitle { color: #ffffff; font-size: 18px; font-weight: 800; letter-spacing: -1px; }
#topbar QLabel#topbarVersion { color: #5e5e5e; font-size: 11px; font-weight: 600; }
/* Icon-Buttons rechts (Tracks/Library/Config, Zahnrad) — Ghost-Quadrate statt Tabs */
#topbar QPushButton#topbarTool, #topbar QPushButton#topbarGear {
    border: 1px solid #2b2b2b;
    border-radius: 6px;
    min-height: 0px;
    padding: 0px;
}
#topbar QPushButton#topbarTool:hover, #topbar QPushButton#topbarGear:hover { border: 1px solid #01ff95; color: #ffffff; }
#topbar QPushButton#topbarGear:checked { border: 1px solid #01ff95; background: rgba(1,255,149,25); }
#topbar QComboBox { padding: 0px 8px; min-height: 26px; font-size: __FONT_STATUS__px; }

/* Menue-Knoepfe (QPushButton mit setMenu, z.B. Finder "Listen anzeigen ▾"):
   der Pfeil steht im Knopftext, in Schrift und Farbe des Themes. Qts eigenen
   Menue-Pfeil ausblenden — sonst zeigte der Knopf zwei Pfeile, den zweiten
   grau am rechten Rand (seit dem Knopf 11.10.2026, gemeldet 28.11.2026).
   width 0: auch kein reservierter Platz, der Text bleibt mittig. */
QPushButton::menu-indicator { image: none; width: 0px; }

/* Gesperrte Menue-Eintraege grau (z.B. Auto-Cue "Zurücknehmen ▾": Laeufe
   ohne zuruecknehmbare Tracks). Ohne die Regel malte die globale
   Textfarbe sie genau wie die waehlbaren (Review 29.11.2026). Nur die Farbe
   — waehlbare Eintraege bleiben pixelgleich, die Groesse auch. */
QMenu::item:disabled { color: #6a6a6a; }


/* Hero-Band (Seitenkopf: beatport_widgets.HeroHeader via base_page._make_header) */
#pageHero {
    background: __G_HERO__;
    border: 1px solid #1a1a1a;
    border-radius: 8px;
}
#pageHero QLabel { background: transparent; }
#pageHero QLabel#heroEyebrow {
    color: #01ff95;
    font-size: __FONT_STATUS__px;
    font-weight: 700;
    letter-spacing: 2px;
}
#pageHero QLabel#heroStat {
    color: #ffffff;
    font-size: __FONT_TITLE__px;
    font-weight: 800;
    letter-spacing: -1px;
}
#pageHero QLabel#statusLabel { color: #8c8c8c; }

/* 4px-Fortschrittsleisten (Hero + Player-Leiste) */
QProgressBar#heroProgress, QProgressBar#playerProgress {
    background-color: #2b2b2b;
    border: none;
    border-radius: 2px;
    min-height: 4px;
    max-height: 4px;
}
QProgressBar#heroProgress::chunk, QProgressBar#playerProgress::chunk {
    background: __G_PROGRESS__;
    border-radius: 2px;
}

/* Player-Leiste (beatport_widgets.PlayerBar, unter dem Log) */
#playerBar {
    background-color: #141414;
    border-top: 1px solid #2b2b2b;
}
#playerBar QLabel { background: transparent; }
#playerBar QWidget#playerText { background: transparent; }  /* Text-Container, kein eigener Block */
#playerBar QLabel#playerTitle { color: #ffffff; font-weight: 700; }
#playerBar QLabel#playerSub { color: #8c8c8c; font-size: __FONT_STATUS__px; }
#playerBar QLabel#playerTime { color: #8c8c8c; font-size: __FONT_STATUS__px; font-family: __FONT_MONO__; }
#playerBar QPushButton#playerStop { border: 1px solid #333333; border-radius: 17px; padding: 0px; min-height: 0px; }
#playerBar QPushButton#playerStop:hover { border-color: #ffffff; }
#playerBar QPushButton#playerStop:disabled { border-color: #232323; }

/* Vorhoer-Player (preview_player.PreviewPlayer, ueber der Lauf-Leiste):
   Spotify-Schnitt — Cover + Titel/Artist | Zurueck / Play / Weiter ueber der
   Zeitleiste | Lautstaerke + Ausgabegeraet + Schliessen. Play = runder
   Beatport-Button. */
#previewBar {
    background-color: #101010;
    border-top: 1px solid #2b2b2b;
}
#previewBar QLabel { background: transparent; }
#previewBar QWidget#previewText, #previewBar QWidget#previewCenter,
#previewBar QWidget#previewTimeline { background: transparent; }
#previewBar QLabel#previewTitle { color: #ffffff; font-weight: 700; }
#previewBar QLabel#previewSub { color: #b3b3b3; font-size: __FONT_STATUS__px; }
#previewBar QLabel#previewTime { color: #8c8c8c; font-size: __FONT_STATUS__px; font-family: __FONT_MONO__; }
#previewBar QLabel#previewCover { background-color: #1e1e1e; border-radius: 6px; }
#previewBar QLabel#previewCover[placeholder="false"] { background: transparent; }
/* Play/Zurueck/Weiter/Schliessen zeichnen sich selbst (_RoundIconButton) —
   die globale QPushButton-Regel (padding, min-height) wuerde sie sonst
   verformen; darum hier KEINE Groessen-/Hintergrundregeln fuer sie. */
#previewBar QComboBox#previewDevice {
    background-color: #181818; color: #e6e6e6; border: 1px solid #2b2b2b; border-radius: 6px;
    padding: 2px 8px; min-height: 26px; font-size: __FONT_STATUS__px;
}
#previewBar QComboBox#previewDevice:hover { border-color: #4a4a4a; }
#previewBar QComboBox#previewDevice QAbstractItemView {
    background-color: #141414; color: #ffffff; border: 1px solid #2b2b2b;
    selection-background-color: rgba(1,255,149,41); selection-color: #ffffff; outline: none;
}
#previewBar QSlider#previewSeek::groove:horizontal { height: 4px; background: #2b2b2b; border-radius: 2px; }
#previewBar QSlider#previewSeek::sub-page:horizontal { background: #01ff95; border-radius: 2px; }
#previewBar QSlider#previewSeek::handle:horizontal { width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; background: #ffffff; }
/* Grosse Ansicht (kein Lauf aktiv, der Player nimmt den Platz der Lauf-Leiste
   mit — PreviewPlayer.set_expanded, 20.12.2026): Titel eine Stufe groesser,
   Zeitleiste ueber die ganze Breite etwas kraeftiger. */
#previewBar[expanded="true"] QLabel#previewTitle { font-size: __FONT_MENU__px; }
#previewBar[expanded="true"] QLabel#previewSub { font-size: __FONT_BODY__px; }
#previewBar[expanded="true"] QLabel#previewCover { border-radius: 8px; }
#previewBar[expanded="true"] QSlider#previewSeek::groove:horizontal { height: 6px; border-radius: 3px; }
#previewBar[expanded="true"] QSlider#previewSeek::sub-page:horizontal { border-radius: 3px; }
#previewBar[expanded="true"] QSlider#previewSeek::handle:horizontal { width: 14px; height: 14px; margin: -4px 0; border-radius: 7px; }
/* Lautstaerke (rechts neben dem Lautsprecher-Symbol, 22.11.2026): wie die
   Zeitleiste, nur mit kleinerem Griff. */
#previewBar QSlider#previewVolume::groove:horizontal { height: 4px; background: #2b2b2b; border-radius: 2px; }
#previewBar QSlider#previewVolume::sub-page:horizontal { background: #01ff95; border-radius: 2px; }
#previewBar QSlider#previewVolume::handle:horizontal { width: 10px; height: 10px; margin: -3px 0; border-radius: 5px; background: #ffffff; }

/* Cover-Kacheln (beatport_widgets.PlaylistTiles) */
QListWidget#playlistTiles { background: transparent; border: none; padding: 4px; }
QListWidget#playlistTiles::item { background: transparent; border: none; }

/* Genre-Autocomplete (genre_completer.GenreCompleter): Vorschlagsliste unter
   dem Genre-Editor. Eigenes Top-Level-Popup — erbt keine Tabellen-Regel, sah
   ohne diesen Block aus wie eine System-Liste (blaue Auswahl). */
QListView#genreCompleterPopup {
    background-color: #141414;
    color: #ffffff;
    border: 1px solid #2b2b2b;
    selection-background-color: rgba(1,255,149,41);
    selection-color: #ffffff;
    outline: none;
    font-size: __FONT_TABLE__px;
}
QListView#genreCompleterPopup::item { padding: 4px 10px; }

/* Einstellungs-Suche: Vorschlags-Popup (eigenes Top-Level-Fenster, wie der
   Genre-Completer) und die kurze Hervorhebung der gefundenen Zeile. */
QLineEdit#settingsSearch { padding-left: 10px; }
QListWidget#settingsSearchPopup {
    background-color: #141414;
    color: #ffffff;
    border: 1px solid #2b2b2b;
    selection-background-color: rgba(1,255,149,41);
    selection-color: #ffffff;
    outline: none;
    font-size: __FONT_TABLE__px;
}
QListWidget#settingsSearchPopup::item { padding: 5px 10px; }
QLineEdit[searchHit="true"], QSpinBox[searchHit="true"], QComboBox[searchHit="true"] {
    border: 1px solid #01ff95;
}
QCheckBox[searchHit="true"], QLabel[searchHit="true"] { color: #01ff95; }
QWidget#pathRow[searchHit="true"] { border: 1px solid #01ff95; border-radius: 4px; }

"""

_TEMPLATES = {"beatport": _THEME_BEATPORT, "clean": _THEME_CLEAN, "classic": _THEME_CLASSIC}


def build_theme(fonts: dict | None = None, theme: str | None = None,
                gradients: str | None = None) -> str:
    """Baut das QSS mit den gegebenen Schriftgrößen (fehlende -> Defaults).
    `theme` überschreibt ACTIVE_THEME ("beatport" / "clean" / "classic"). Robust gegen
    kaputte Config-Werte: nicht-int faellt auf den Default."""
    template = _TEMPLATES.get(theme or ACTIVE_THEME, _THEME_BEATPORT) + _WIDGETS_QSS
    # Farbverlaeufe: __G_*__-Platzhalter durch die gewaehlte Stufe ersetzen
    # (nur das Beatport-QSS traegt sie; fuer clean/classic ein No-op).
    template = _apply_gradients(template, gradients)
    merged = dict(FONT_DEFAULTS)
    if fonts:
        merged.update(fonts)
    css = template
    # Schrift-Familien (nur das Beatport-Theme nutzt die Platzhalter; in den
    # aelteren Themes steht Segoe UI weiterhin als Literal).
    css = (css
           .replace("__FONT_FAMILY__", _families_css(FONT_FAMILY, FONT_FALLBACKS, "sans-serif"))
           .replace("__FONT_MONO__", _families_css(MONO_FAMILY, MONO_FALLBACKS, "monospace")))
    px_by_key: dict[str, int] = {}
    for key, default in FONT_DEFAULTS.items():
        try:
            px = int(merged.get(key, default))
        except (TypeError, ValueError):
            px = default
        px_by_key[key] = px
        css = css.replace("__" + key.upper() + "__", str(px))

    # Abgeleitete Größen, die mit der Schrift MITWACHSEN müssen, sonst schneidet
    # größere Schrift Text ab bzw. der GroupBox-Titel überlappt den Rahmen. Die
    # Formeln sind so gewählt, dass sie bei Default (13px) exakt die bisherigen
    # Werte liefern — das Aussehen bei Standardgrößen bleibt unverändert.
    body = px_by_key["font_body"]
    inp = px_by_key["font_input"]
    gb_margin = max(8, round(body * 10 / 13))   # Platz über der GroupBox für den Titel (13->10)
    gb_padtop = gb_margin + 8                    # Inhalt beginnt unter dem Titel  (13->18)
    cb_ind = max(16, round(inp * 16 / 13))       # Checkbox-Kästchen ~ Zeilenhöhe   (13->16)
    css = (css
           .replace("__GB_MARGIN__", str(gb_margin))
           .replace("__GB_PADTOP__", str(gb_padtop))
           .replace("__CB_IND__", str(cb_ind)))
    return css


def themed_stylesheet() -> str:
    """QSS mit den in der Config gesetzten Schriftgroessen + Verlaufsstufe
    (ui_gradients: kräftig / dezent / aus; Fallback: Defaults)."""
    from musicautomate.core.config import Config
    cfg = Config()
    fonts = {k: cfg.get(k, v) for k, v in FONT_DEFAULTS.items()}
    gradients = cfg.get("ui_gradients", ACTIVE_GRADIENTS) or ACTIVE_GRADIENTS
    return build_theme(fonts, gradients=gradients)


# Backwards-kompatibler Default.
DARK_THEME = build_theme()
