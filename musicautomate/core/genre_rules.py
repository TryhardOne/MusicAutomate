"""Regeln, die Genre-Angaben der Quellen (Beatport, Spotify) auf die Genres
der App abbilden. Nur Standardbibliothek: der Klang-Prozess und die reine
Abstimmung (core/genre_vote) nutzen sie ohne Qt und ohne Netz.

Grundlage ist die Regelliste der Messung vom 15.12.2026 (Stichprobe einer
Library, Quellen-Vergleich), ergaenzt um die Muster, die der Detektor schon
kannte (j-core, terrorcore, goa). Die erste passende Regel gewinnt; die
Reihenfolge ist deshalb Teil der Regel: Spezielles vor Allgemeinem.
"""

from __future__ import annotations

import re
from typing import Iterable

_RULE_TABLE: tuple[tuple[str, str], ...] = (
    (r"happy[\s-]?hardcore", "Happy Hardcore"),
    (r"hard[\s-]?core|gabber|gabba|terror|frenchcore|speedcore|uptempo|rave[\s-]?core|j[\s-]?core", "Hardcore"),
    (r"hard[\s-]?techno|schranz|industrial[\s-]?techno", "Hard Techno"),
    # Beide vor 'dance': 'hard dance' fiel sonst unter die allgemeine Regel
    # (19.11.2026). Kommen beide zusammen, bleibt es fuer den Nutzer offen.
    (r"hard[\s-]?style|rawstyle", "Hardstyle"),
    (r"hard[\s-]?tekk?\b|tekk", "Hardtekk"),
    (r"hard[\s-]?dance", "Hard Dance"),
    (r"bass[\s-]?house", "Bass House"),
    (r"tech[\s-]?house", "Tech House"),
    # Beatport 'Melodic House & Techno' ist in der Library Melodic Techno. Nicht
    # 'melodic' allein: 'melodic rap' und 'melodic dubstep' sind etwas anderes.
    (r"melodic[\s-]?house\s*(?:&|and)\s*techno|melodic[\s-]?techno", "Melodic Techno"),
    # Untergenres mit eigenem Namen vor 'house': Beatport und Spotify nennen sie
    # ausdruecklich, 'House' waere fuer einen Deep-House-Track falsch gesetzt.
    (r"melodic[\s-]?house", "Melodic House"),
    (r"deep[\s-]?house", "Deep House"),
    (r"progressive[\s-]?house", "Progressive House"),
    (r"future[\s-]?house", "Future House"),
    (r"electro[\s-]?house", "Electro House"),
    (r"slap[\s-]?house", "Slap House"),
    (r"hard[\s-]?house", "Hard House"),
    (r"jackin[\s-]?house", "Jackin House"),
    (r"funky[\s-]?house", "Funky House"),
    (r"acid[\s-]?house", "Acid House"),
    # 'tipsy' und 'psychedelic rock' sind kein Psy-Trance.
    (r"\bpsy(?:[\s-]?trance|chedelic[\s-]?trance)?\b|\bgoa\b", "Psy-Trance"),
    (r"trance", "Trance"),
    # Beatport 'Techno (Raw / Deep / Hypnotic)'. Wortgrenzen: 'drawn' ist kein Raw.
    (r"\braw\b|hypnotic", "Techno RAW"),
    # Vor 'techno': 'minimal techno' ist kein Techno Peak. 'minimal wave' und
    # 'minimal synth' sind kein Techno.
    (r"minimal[\s-]?techno|minimal\s*/\s*deep|^\s*minimal\s*$", "Minimal Techno"),
    (r"hyper[\s-]?techno", "Hypertechno"),
    (r"peak|\btechno\b", "Techno Peak"),
    (r"main[\s-]?stage", "Mainstage"),
    (r"big[\s-]?room", "Big Room"),
    # 'new orleans bounce' ist Hip-Hop.
    (r"(?<!orleans )bounce", "Bounce"),
    (r"house", "House"),
    # Ganzes Wort: 'dancehall' und 'eurodance' sind kein Dance der Library.
    (r"\bdance\b", "Dance"),
)

RULES: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), name) for pattern, name in _RULE_TABLE
)

# Spezielles Genre verdraengt das allgemeine, wenn beide getroffen sind.
SUBSUMES: dict[str, str] = {
    "Hard Techno": "Techno Peak",
    "Happy Hardcore": "Hardcore",
    "Tech House": "House",
    "Bass House": "House",
    "Melodic House": "House",
    "Deep House": "House",
    "Progressive House": "House",
    "Future House": "House",
    "Electro House": "House",
    "Slap House": "House",
    "Hard House": "House",
    "Jackin House": "House",
    "Funky House": "House",
    "Acid House": "House",
    "Hardstyle": "Dance",
    "Hard Dance": "Dance",
}

_KEY_STRIP_RE = re.compile(r"[\s\-_]+")


def rule_genre(raw: str | None) -> str | None:
    """Genre der App fuer einen Rohwert, None ohne passende Regel."""
    if not raw or not isinstance(raw, str):
        return None
    for pattern, name in RULES:
        if pattern.search(raw):
            return name
    return None


def ordered_genres(raws: Iterable[str]) -> tuple[str, ...]:
    """Genres der App in der Reihenfolge der Rohwerte, ohne Doppelte und ohne
    Oberbegriffe, die ein spezielleres Genre derselben Liste abdeckt."""
    out: list[str] = []
    for raw in raws or ():
        name = rule_genre(raw)
        if name is not None and name not in out:
            out.append(name)
    dominated = {general for special, general in SUBSUMES.items() if special in out}
    return tuple(g for g in out if g not in dominated)


def genre_key(genre: str) -> str:
    """Vergleichsschluessel: 'Techno RAW', 'techno raw' und 'Techno-Raw' sind gleich."""
    return _KEY_STRIP_RE.sub("", (genre or "").casefold())
