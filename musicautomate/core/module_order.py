"""Reihenfolge der Module in der Navigation (Tabs oben bzw. Seitenleiste).

Der Qt-freie Kern: stabile Modul-Keys, Normalisierung einer gespeicherten
Reihenfolge und der Config-Zugriff (Key ``module_order``). Das Hauptfenster
baut seine Navigation daraus (gui/main_window.py), umsortiert wird direkt
dort per Ziehen (gui/widgets/nav_drag.py, seit 30.11.2026; vorher eine Liste
in den Einstellungen), und der Start richtet sich danach: das ERSTE Modul
der Reihenfolge ist die Startseite.

Standard seit 12.11.2026 ist der Arbeitsablauf von links nach rechts:
Extended Finder, Downloader, Artist Watcher, Genre, Cover, MP3Gain, Export
(davor: Genre, Cover, MP3Gain, Export, Downloader, Finder, Watcher). Seit
29.11.2026 folgt Auto-Cue direkt auf Export.

Neue Module in einer gespeicherten Reihenfolge: ein Modul mit Anker
(NEW_MODULE_ANCHORS) erscheint direkt hinter seinem Anker — Auto-Cue also
auch in jeder vorhandenen Config (der des Nutzers eingeschlossen) gleich
hinter Export statt ganz am Ende. Steht das Modul schon in der Liste, gilt
die gespeicherte Stelle.

Die Einstellungen selbst (Zahnrad rechts) sind kein umsortierbares Modul.
"""

from __future__ import annotations

from musicautomate.core.config import DEFAULTS, Config

CONFIG_KEY = "module_order"

# Stabile Keys der umsortierbaren Module. Die Position hier ist der Index der
# Seite in gui.main_window._PAGE_SPECS (dort folgt als letzter Eintrag die
# Einstellungsseite) — NICHT die Anzeige-Reihenfolge. Die Keys stehen in der
# config.json; nie umbenennen, neue Module nur hinten anfuegen.
MODULE_KEYS: tuple[str, ...] = (
    "genre", "cover", "export", "mp3gain", "download", "finder", "watcher", "autocue",
)

# Neues Modul -> Modul, hinter dem es erscheint, wenn es in einer
# gespeicherten Reihenfolge noch fehlt (normalize_module_order). Ohne Anker
# (oder fehlt der Anker selbst in der Liste) haengt es hinten an.
NEW_MODULE_ANCHORS: dict[str, str] = {
    "autocue": "export",
}

# Quelle der Wahrheit fuer den Standard ist config.DEFAULTS (wie bei allen
# Einstellungen) — hier nur als unveraenderliches Tupel gespiegelt.
DEFAULT_MODULE_ORDER: tuple[str, ...] = tuple(DEFAULTS[CONFIG_KEY])


def normalize_module_order(value) -> list[str]:
    """Bereinigt eine (gespeicherte) Reihenfolge zu einer vollstaendigen Liste.

    Unbekannte Keys und Dubletten fallen weg; Module, die in der Liste fehlen,
    kommen in Standard-Reihenfolge dazu (eine Config aus einer aelteren
    Version verliert ein neues Modul also nie): eines mit Anker
    (NEW_MODULE_ANCHORS), dessen Anker in der gespeicherten Liste steht,
    direkt hinter den Anker, alle anderen hinten an. Alles, was keine Liste
    ist (kaputte/handeditierte Config), ergibt den Standard. Liefert immer
    eine neue Liste.
    """
    order: list[str] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, str):
                continue
            key = item.strip().lower()
            if key in MODULE_KEYS and key not in order:
                order.append(key)
    stored = set(order)
    placed_after: dict[str, int] = {}   # Anker -> schon dahinter eingefuegte Module
    for key in DEFAULT_MODULE_ORDER:
        if key in order:
            continue
        anchor = NEW_MODULE_ANCHORS.get(key)
        if anchor in stored:
            offset = placed_after.get(anchor, 0)
            order.insert(order.index(anchor) + 1 + offset, key)
            placed_after[anchor] = offset + 1
        else:
            order.append(key)
    return order


def configured_module_order() -> list[str]:
    """Die in der Config gespeicherte Reihenfolge, bereinigt."""
    return normalize_module_order(Config().get(CONFIG_KEY))


def save_module_order(order) -> list[str]:
    """Speichert die Reihenfolge (bereinigt) und liefert, was gespeichert wurde."""
    normalized = normalize_module_order(order)
    cfg = Config()
    cfg[CONFIG_KEY] = list(normalized)
    cfg.save()
    return normalized


def start_module_key() -> str:
    """Key der Startseite: das erste Modul der konfigurierten Reihenfolge."""
    return configured_module_order()[0]
