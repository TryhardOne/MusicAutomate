"""
icons.py — schlanke Linien-Icons (Lucide-Stil) für MusicAutomate.

Ersetzt die Emoji-Glyphen in Sidebar / Toolbar / Buttons durch einfarbige,
tintbare SVG-Icons. Keine externen Dateien — die Pfade stehen direkt hier,
gerendert über QtSvg.

Verwendung:

    from musicautomate.gui.icons import get_icon
    btn.setIcon(get_icon("play", "#ffffff", 18))

Farbe = beliebiger Hex; Größe in px. Wird zur Laufzeit eingefärbt, daher
problemlos für aktive (Akzent) vs. inaktive (grau) Zustände nutzbar.
"""

import re

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer


def strip_label(label: str) -> str:
    """Entfernt ein führendes Emoji/Symbol + Leerraum aus einem Button-Text.
    "🏷️  Genre" -> "Genre", "▶  Start" -> "Start". Texte ohne Emoji bleiben gleich."""
    cleaned = re.sub(r"^[^\w(]+\s*", "", label).strip()
    return cleaned or label


# Lucide-Pfaddaten (viewBox 0 0 24 24, stroke-width 2, round caps).
_PATHS: dict[str, str] = {
    # --- Sidebar / Module ---
    "tag": '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r="1.2" fill="currentColor" stroke="none"/>',
    "image": '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
    "volume-2": '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M16 9a5 5 0 0 1 0 6"/><path d="M19.4 5.6a9 9 0 0 1 0 12.8"/>',
    # Vorhoer-Player: Lautstaerke unter 50 % / stumm (preview_player.volume_icon_name)
    "volume-1": '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M16 9a5 5 0 0 1 0 6"/>',
    "volume-x": '<path d="M11 5 6 9H3v6h3l5 4z"/><line x1="22" x2="16" y1="9" y2="15"/><line x1="16" x2="22" y1="9" y2="15"/>',
    "package": '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/><path d="m7.5 4.27 9 5.15"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "eye": '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>',
    # Auto-Cue: die Cue-Marke im Track (Lucide "map-pin")
    "map-pin": '<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
    "settings": '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
    # --- Toolbar ---
    "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    "library": '<path d="m16 6 4 14"/><path d="M12 6v14"/><path d="M8 8v12"/><path d="M4 4v16"/>',
    "settings-2": '<path d="M20 7h-9"/><path d="M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>',
    # --- Buttons / Aktionen ---
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    "play-filled": '<polygon points="6 3 20 12 6 21 6 3" fill="currentColor"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" rx="1" fill="currentColor"/><rect x="14" y="4" width="4" height="16" rx="1" fill="currentColor"/>',
    "skip-back": '<polygon points="19 20 9 12 19 4 19 20" fill="currentColor"/><line x1="5" y1="19" x2="5" y2="5"/>',
    "skip-forward": '<polygon points="5 4 15 12 5 20 5 4" fill="currentColor"/><line x1="19" y1="5" x2="19" y2="19"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "square": '<rect width="16" height="16" x="4" y="4" rx="2"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "refresh-cw": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    "history": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    "list": '<path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M3 6h.01"/><path d="M3 12h.01"/><path d="M3 18h.01"/>',
    "trash-2": '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/>',
    "terminal": '<path d="M12 19h8"/><path d="m4 17 6-6-6-6"/>',
}

_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="{s}" height="{s}" '
    'viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">{p}</svg>'
)

# Cache: (name, color, size) -> QIcon. SVG-Render einmal pro Kombination.
_cache: dict[tuple[str, str, int], QIcon] = {}


def get_icon(name: str, color: str = "#9b9ba3", size: int = 20) -> QIcon:
    """Gibt ein eingefärbtes Linien-Icon als QIcon zurück.

    name  -> Key aus _PATHS (unbekannt -> leeres QIcon)
    color -> Hex-Farbe
    size  -> Kantenlänge in px
    """
    key = (name, color, size)
    if key in _cache:
        return _cache[key]

    inner = _PATHS.get(name)
    if not inner:
        icon = QIcon()
        _cache[key] = icon
        return icon

    svg = _TEMPLATE.format(s=size, p=inner, c=color).replace("currentColor", color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(QSize(size, size))
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    renderer.render(painter)
    painter.end()

    icon = QIcon(pm)
    _cache[key] = icon
    return icon


# Modul-Index (_PAGE_SPECS) -> Icon-Name, für die Sidebar-Navigation.
PAGE_ICONS: dict[int, str] = {
    0: "tag",        # Genre
    1: "image",      # Cover
    2: "package",    # Export to Library
    3: "volume-2",   # MP3Gain
    4: "download",   # Downloader
    5: "search",     # Extended Finder
    6: "eye",        # Artist Watcher
    7: "map-pin",    # Auto-Cue
    8: "settings",   # Settings
}

# Führendes Button-Emoji -> Icon-Name, für _make_button_row in base_page.py.
BTN_GLYPH_ICONS: dict[str, str] = {
    "\u25b6": "play",          # ▶  Start / Ausführen
    "\u23f9": "square",        # ⏹  Stop
    "\u2714": "check",         # ✔  generischer Haken (Exec-Buttons sind immer "play")
    "\U0001f504": "refresh-cw",  # 🔄 Neu laden
    "\U0001f552": "history",     # 🕒 Verlauf (Export-Seite)
}
