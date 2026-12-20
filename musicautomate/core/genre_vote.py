"""Abstimmung der Genre-Quellen: wann die App ein Genre selbst setzt und in
welcher Reihenfolge sie sonst Vorschlaege zeigt. Rein, ohne Netz und Qt.

Messung 15./16.12.2026 (an einer Stichprobe einer Library, gegen die dort gesetzten Genres):
Beatport allein 83 % Antworten / 70 % richtig, Spotify 56 % / 46 %, eigene
Library 48 % / 63 %. 'Beatport einig mit Spotify oder Library, Library
widerspricht nicht' antwortet seltener (30 %), ist aber zu 90 % richtig —
nur das setzt die App selbst.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping

from musicautomate.core.genre_rules import genre_key, rule_genre

# Beatports Sammelwert 'Hard Dance / Hardcore / Neo Rave' ist kein Genre
# (die Tracks der Messung mit diesem Wert: meist Hardcore oder Hard Dance,
# einige Hard Techno, vereinzelt Happy Hardcore und Hardstyle). In der Abstimmung zaehlt er nur als
# Hardcore, in der Rangfolge mit kleinem Gewicht fuer jedes dieser Genres.
BEATPORT_BUCKET_GENRES = ("Hardcore", "Hard Dance", "Happy Hardcore", "Hard Techno")
_BUCKET_RE = re.compile(r"hard\s*dance\s*/\s*hardcore", re.IGNORECASE)

# Library-Mehrheit: 2 von 3 Stimmen reichen bewusst nicht (wie gemessen).
LIBRARY_MIN_SHARE = 0.67

# Gewichte der Rangfolge, gemessen am 16.12.2026 an den Tracks der Stichprobe, bei
# denen die Quellen sich NICHT einig sind (nur dort wird die Liste gebraucht):
# kreuzvalidiert steht das richtige Genre zu rund 60 % auf Platz 1 und zu 92 % unter
# den ersten drei, ohne Klang zu rund 82 % unter den ersten drei. Die Werte sind
# gerundet; kleine Aenderungen machen im Rahmen der Stichprobe keinen Unterschied.
W_SOUND = 1.0           # x Wahrscheinlichkeit
W_BEATPORT = 1.0
W_BEATPORT_BUCKET = 0.45  # je Genre des Sammelwerts
W_LIBRARY = 0.7         # x Anteil
W_SPOTIFY_FIRST = 0.2
W_SPOTIFY_MORE = 0.15


@dataclass(frozen=True)
class Evidence:
    beatport: str | None = None                                # Rohwert: Sub-Genre, sonst Genre
    spotify: tuple[str, ...] = ()                              # genre_rules.ordered_genres(...)
    library: Mapping[str, float] = field(default_factory=dict)  # Genre -> Anteil, leer = keine Stimmen
    sound: Mapping[str, float] = field(default_factory=dict)    # Genre -> Wahrscheinlichkeit


def is_bucket(raw: str | None) -> bool:
    return bool(raw) and isinstance(raw, str) and bool(_BUCKET_RE.search(raw))


def beatport_genre(raw: str | None) -> str | None:
    """Genre der App fuer einen Beatport-Rohwert; der Sammelwert zaehlt als Hardcore."""
    if is_bucket(raw):
        return "Hardcore"
    return rule_genre(raw)


def library_choice(shares: Mapping[str, float]) -> str | None:
    """Das Genre der Library-Mehrheit, wenn es mindestens LIBRARY_MIN_SHARE hat."""
    if not shares:
        return None
    genre, share = max(shares.items(), key=lambda kv: (kv[1], genre_key(kv[0])))
    return genre if share >= LIBRARY_MIN_SHARE else None


def agreed(e: Evidence) -> tuple[str, str] | None:
    """(Genre, Quelle) nur bei Einigkeit: Beatport plus Library oder erstes
    Spotify-Genre, und die Library nennt kein anderes Genre. Der Klang stimmt
    nie mit (gemessen zu unsicher fuer ein Setzen ohne Rueckfrage)."""
    b = beatport_genre(e.beatport)
    if not b:
        return None
    key = genre_key(b)
    lib = library_choice(e.library)
    if lib is not None and genre_key(lib) != key:
        return None
    sources = ["beatport"]
    if lib is not None:
        sources.append("library")
    if e.spotify and genre_key(e.spotify[0]) == key:
        sources.append("spotify")
    if len(sources) < 2:
        return None
    return b, "+".join(sources)


def rank(e: Evidence, limit: int = 3) -> tuple[str, ...]:
    """Bis zu limit Vorschlaege, der beste zuerst. Gleiche Punkte ordnet der
    Name, damit dieselben Angaben immer dieselbe Liste ergeben."""
    scores: dict[str, float] = {}
    spelling: dict[str, str] = {}

    def add(genre: str, weight: float) -> None:
        if not genre or weight <= 0:
            return
        key = genre_key(genre)
        if not key:
            return
        # Klang und Library tragen die Schreibweise der Library: sie zuerst.
        spelling.setdefault(key, genre)
        scores[key] = scores.get(key, 0.0) + weight

    for genre, p in (e.sound or {}).items():
        add(genre, W_SOUND * float(p or 0.0))
    for genre, share in (e.library or {}).items():
        add(genre, W_LIBRARY * float(share or 0.0))
    if is_bucket(e.beatport):
        for genre in BEATPORT_BUCKET_GENRES:
            add(genre, W_BEATPORT_BUCKET)
    else:
        b = beatport_genre(e.beatport)
        if b:
            add(b, W_BEATPORT)
    for i, genre in enumerate(e.spotify or ()):
        add(genre, W_SPOTIFY_FIRST if i == 0 else W_SPOTIFY_MORE)

    order = sorted(scores, key=lambda k: (-round(scores[k], 9), k))
    return tuple(spelling[k] for k in order[:max(0, limit)])
