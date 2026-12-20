"""
Einstellungs-Suche — der reine, Qt-freie Kern der Suchleiste im Settings-Modul
(gui/widgets/settings_search.py).

Index: ein SettingsEntry pro Config-Key mit dem sichtbaren Zeilen-Label, dem
Gruppentitel und Zusatzbegriffen (Tooltip, Platzhalter, Suffix, Key-Tokens).
Dazu kommt die "interpretierende" Schicht: Synonyme pro Key und pro Gruppe in
Umgangssprache (DE + EN) — "lauter", "passwort", "schrift", "wo liegt meine
musik" treffen, obwohl kein Label so heisst.

search() bewertet pro Suchwort das beste Vorkommen in den Begriffen eines
Eintrags (Wortanfang > Teilstring > fuzzy) und mittelt ueber alle Suchwoerter;
Fuellwoerter ("wo", "meine", "the") zaehlen nicht. Treffer im Label/Gruppen-
titel wiegen mehr als Treffer in Tooltip-Text. Der Grund des Treffers
(das getroffene Synonym) wandert mit, damit die Vorschlagsliste ihn zeigen
kann, wenn er nicht schon im Label steht.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

# ----------------------------------------------------------------------
# Normalisierung
# ----------------------------------------------------------------------

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
# Nur Buchstaben/Ziffern: "Library-Verzeichnis" -> library, verzeichnis;
# "last.fm" -> last, fm; "Download/Finder" -> download, finder. Sonst traefe
# "library" das Label "Library-Verzeichnis" nur als Praefix und eine
# Eingabe wie "client-id" gar nichts (Review 18.10.2026).
_WORD_RE = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset("""
der die das den dem des ein eine einen einem einer und oder
wo wie was wann warum welche welcher welches ist sind war mein meine meinen
meiner ich du er sie es wir ihr fuer fur von zu zum zur mit bei auf in im am
an aus nach ueber unter vor hier da dort soll sollen kann koennen will moechte
mochte bitte mal doch noch auch schon sehr ganz einfach the a an and or
my your of to for from with at on in is are be it this that where how what why
when which i you we they can could should would want please
""".split())


def normalize(text: str) -> str:
    """lower, Umlaute aufgeloest, Akzente entfernt, nur Wortzeichen."""
    text = (text or "").lower().translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(_WORD_RE.findall(text))


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def query_tokens(query: str) -> list[str]:
    """Suchwoerter ohne Fuellwoerter und Ein-Zeichen-Reste."""
    out = []
    for tok in tokens(query):
        if len(tok) < 2 or tok in STOPWORDS:
            continue
        out.append(tok)
    return out


# ----------------------------------------------------------------------
# Interpretierende Schicht: Synonyme (DE + EN, umgangssprachlich)
# ----------------------------------------------------------------------

# Pro Config-Key. Bewusst grosszuegig — der Nutzer tippt, was er meint, nicht
# wie das Label heisst.
KEY_SYNONYMS: dict[str, str] = {
    # Schrift
    "font_menu": "menü navigation sidebar seitenleiste tabs reiter schrift groesse font size menu nav",
    "font_title": "überschrift titel seitentitel heading header schrift groesse font size title",
    "font_body": "text fliesstext basis standard schrift groesse font size body gruppen",
    "font_input": "eingabefeld eingabe felder textfeld checkbox combobox spinbox schrift groesse font size input",
    "font_button": "knopf knöpfe button buttons schaltfläche schrift groesse font size",
    "font_table": "tabelle tabellen liste zeilen spalten schrift groesse font size table rows",
    "font_console": "konsole log protokoll ausgabe terminal schrift groesse font size console",
    "font_status": "statuszeile status untertitel fortschritt schrift groesse font size",
    # Darstellung
    "ui_gradients": "farbverlauf verlauf verläufe gradient gradients farbe farben design aussehen look theme flach dezent kräftig optik style color colour colors appearance",
    # Pfade
    "music_dir": "musik tracks neue tracks ordner verzeichnis pfad quelle eingang download ziel wo liegt music folder directory path source incoming where",
    "library_dir": "library bibliothek sammlung ordner verzeichnis pfad ziel export library folder directory path serato",
    "dump_dir": "handy smartphone telefon lokal speicher ablage handyablage dump backup kopie ordner verzeichnis pfad phone storage android auto",
    # Hauptschalter des Handy Lokal Speichers (steht unter Pfade ueber dem Ordner)
    "export_copy_to_dump": "handy smartphone telefon lokal speicher nutzen aktivieren deaktivieren ausschalten abschalten ablage handyablage dump backup kopie export kopieren lokale dateien spotify genretitlenameadder phone local storage files enable disable",
    # Spotify API
    "spotify_client_id": "spotify client id app api zugang zugangsdaten developer oauth login anmeldung token key schlüssel account",
    "spotify_client_secret": "spotify client secret geheim api zugang zugangsdaten passwort password credential vault tresor developer oauth token schlüssel",
    "spotify_redirect_uri": "spotify redirect uri url callback oauth localhost port anmeldung login",
    "playlist_url": "playlist url link spotify liste wiedergabeliste quelle downloader finder",
    # Pseudo-Key (kein Config-Wert): der Login-Button in Einstellungen > Spotify API.
    "spotify_login": "spotify login anmelden anmeldung einloggen neu anmelden token berechtigung berechtigungen scope oauth browser sign in authorize re-login konto wechseln falsches konto account switch abmelden logout",
    # Downloader
    "zotify_bulk_wait_time": "pause warten wartezeit sekunden rate limit ratelimit 429 zotify download geschwindigkeit langsam schnell delay sleep bulk wait throttle speed fast slow",
    # Library-Abgleich
    "library_dedup_enabled": "duplikat duplikate doppelt dubletten abgleich library bibliothek vergleich schon vorhanden bereits vorhanden überspringen skip dedup duplicate match",
    "library_dedup_threshold": "schwelle fuzzy score prozent genauigkeit streng toleranz duplikat abgleich match threshold false positive tolerance accuracy strict",
    "library_dedup_remove_from_playlist": "duplikat aus playlist entfernen löschen playlist aufräumen remove duplicate bereits in library",
    # Genre
    "genre_spotify_fallback": "genre erkennung spotify abfragen fallback quelle stimme abstimmung artist genre detection",
    "genre_sound_enabled": "genre klang klangmodell modell vorschlag vorschläge audio sound model ki maest erkennung suggestions",
    # Pseudo-Key (kein Config-Wert): Knopf "Klang-Modell einrichten …" in Einstellungen > Genre-Erkennung.
    "genre_setup": "klang modell klangmodell einrichten assistent training trainieren bauen grafikkarte gpu cuda genre sound model setup",
    # Finder
    "finder_max_workers": "threads parallel gleichzeitig worker geschwindigkeit schnell langsam finder suche cpu speed fast slow",
    "finder_max_browsers": "browser firefox selenium parallel gleichzeitig fenster geckodriver finder instanzen",
    "finder_spotify_active": "spotify suche längere version extended tauschen swap finder quelle",
    "finder_soundcloud_active": "soundcloud suche finder quelle free download",
    "finder_hypeddit_active": "hypeddit gate suche finder quelle free download",
    "finder_beatport_active": "beatport suche finder quelle shop kaufen",
    "beatport_username": "beatport login benutzername username email konto account anmeldung user",
    "beatport_password": "beatport passwort password login konto account credential vault secret",
    "finder_bandcamp_active": "bandcamp shop shops suche finder quelle kaufen",
    "finder_hardtunes_active": "hardtunes shop shops suche finder quelle kaufen hardcore",
    "finder_blackreaper_active": "blackreaper shop shops suche finder quelle kaufen",
    "finder_remove_on_found": "gefunden fund aus playlist entfernen löschen upgrade finder remove found",
    "finder_save_no_match": "skip liste kein ersatz ohne ersatz merken nicht gefunden überspringen skip list no match not found finder",
    # Export
    "export_require_genre": "export kriterium kriterien bedingung genre pflicht voraussetzung prüfung criteria bestätigt marker confirmed",
    "export_require_cover": "export kriterium kriterien bedingung cover pflicht voraussetzung prüfung criteria artwork",
    "export_require_mp3gain": "export kriterium kriterien bedingung mp3gain lautstärke pflicht voraussetzung prüfung criteria",
    # Auto-Cue (autocue setzt Serato-Hot-Cues in exportierte Tracks)
    "autocue_enabled": "auto cue autocue cues hot cue hotcue serato marker vorschlag vorschlagen automatisch setzen aktivieren rechner pc enable",
    "autocue_dir": "autocue ordner verzeichnis pfad tool modell folder directory path",
    "autocue_auto_write": "cues automatisch setzen schreiben serato geschlossen klick knopf automatic write click",
    "autocue_auto_learn": "lernen dazulernen training trainieren modell korrektur korrekturen verschoben learn retrain model",
    "autocue_learn_threshold": "schwelle anzahl beispiele korrekturen lernen ab wie viele threshold examples",
    # Artist Watcher
    "artist_stale_days": "watcher artist stale tage schwelle inaktiv monate wie lange days threshold gnade gnadenfrist grace entfolgen unfollow",
    # Tools
    "ffmpeg_path": "ffmpeg exe tool programm pfad konvertieren wav flac aiff aif mp3 konvertierung converter",
    "mp3gain_path": "mp3gain exe tool programm pfad lautstärke normalisieren gain clipping laut leise pegel db volume loudness normalize normalise loud quiet",
    "geckodriver_path": "geckodriver exe tool programm pfad firefox selenium browser treiber driver",
    "zotify_path": "zotify exe tool programm pfad downloader download",
    "python_path": "python exe tool programm pfad interpreter",
}

# Pro Gruppe (deutscher Quell-Titel der QGroupBox) — gilt fuer alle Keys der Gruppe.
GROUP_SYNONYMS: dict[str, str] = {
    "Schriftgrößen": "schrift schriftgroesse schriftart groesse zoom text groesser kleiner lesbar font size fonts",
    "Darstellung": "darstellung aussehen design optik farbe farben theme look anzeige ui",
    "Pfade": "pfad pfade ordner verzeichnis verzeichnisse speicherort folder directory path paths location",
    "Spotify API": "spotify api zugang zugangsdaten developer oauth login anmeldung credentials",
    "Spotify Downloader": "download downloader zotify herunterladen laden spotify",
    "Library-Abgleich": "library bibliothek abgleich duplikat duplikate doppelt dedup vergleich",
    "Genre-Erkennung": "genre genres erkennung erkennen tag tags detection",
    "Extended Finder": "finder extended suche längere version shop shops upgrade",
    "Export": "export exportieren",
    "Auto-Cue": "auto cue autocue cue cues hot cue hotcue serato marker lernen modell",
    "Artist Watcher": "watcher artist artists gefolgte folgen follow beobachten inaktiv",
    "Externe Tools": "tool tools exe programm programme externe pfad executable",
}


# ----------------------------------------------------------------------
# Index + Suche
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class SettingsEntry:
    key: str
    label: str                       # sichtbares Label (uebersetzt)
    group: str                       # sichtbarer Gruppentitel (uebersetzt)
    group_source: str = ""           # deutscher Quell-Titel (GROUP_SYNONYMS-Key)
    terms: tuple[str, ...] = ()      # Tooltip/Platzhalter/Suffix/Zeilenlabel (uebersetzt)

    def primary_words(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(tokens(self.label) + tokens(self.group)))

    def key_words(self) -> tuple[str, ...]:
        """Tokens des Config-Keys ("artist_watcher_active" -> artist, watcher,
        active) — der kanonische Name, zaehlt knapp mehr als ein Synonym."""
        return tuple(dict.fromkeys(tokens(self.key.replace("_", " "))))

    def secondary_words(self) -> tuple[str, ...]:
        """Key-Synonyme, Tooltip/Platzhalter — spezifisch fuer diese Einstellung."""
        words = tokens(KEY_SYNONYMS.get(self.key, ""))
        for term in self.terms:
            words += tokens(term)
        return tuple(dict.fromkeys(words))

    def group_words(self) -> tuple[str, ...]:
        """Gruppen-Synonyme — gelten fuer alle Keys der Gruppe, zaehlen
        deshalb weniger (sonst stuende die erste Zeile der Gruppe vorn)."""
        return tuple(dict.fromkeys(tokens(GROUP_SYNONYMS.get(self.group_source, ""))))


@dataclass(frozen=True)
class SearchHit:
    entry: SettingsEntry
    score: float
    reason: str = ""                 # getroffenes Synonym, wenn nicht im Label

    @property
    def key(self) -> str:
        return self.entry.key


# Wortanfang > Teilstring > fuzzy. Sekundaere Begriffe (Synonyme/Tooltip)
# zaehlen etwas weniger als Label/Gruppe, damit das wortgleiche Label oben steht.
_SECONDARY_FACTOR = 0.92
_KEY_FACTOR = 0.95
_GROUP_FACTOR = 0.84
# Fuzzy-Treffer (Tippfehler) deutlich unter echten Wort-Treffern halten,
# damit "callback" nicht "fallback" vor den Redirect-URI schiebt.
_FUZZY_FACTOR = 0.8
# Fallback ohne UND-Pflicht ("cover handy"): mindestens so viel Score.
_MIN_PARTIAL_SCORE = 40.0
_FUZZY_MIN = 82
_MIN_TOKEN_SCORE = 55.0
_MIN_HIT_SCORE = 60.0


def _shares_stem(tok: str, w: str) -> bool:
    for cut in (1, 2):
        stem = tok[:-cut]
        if len(stem) >= 4 and w.startswith(stem):
            return True
    return False


def _best_word_score(tok: str, words: tuple[str, ...]) -> tuple[float, str]:
    """Bester Treffer eines Suchworts in einer Wortliste: (Score, Wort)."""
    best, best_word = 0.0, ""
    for w in words:
        if w == tok:
            return 100.0, w
        if w.startswith(tok):
            s = 95.0
        elif tok in w:
            s = 82.0
        elif _shares_stem(tok, w):
            # "lauter" -> "laut"/"lautstaerke", "schriften" -> "schrift":
            # Flexionsendung abgeschnitten, Stamm (>= 4 Zeichen) als Wortanfang.
            s = 78.0
        elif len(tok) >= 4:
            r = fuzz.ratio(tok, w)
            s = r * _FUZZY_FACTOR if r >= _FUZZY_MIN else 0.0
        else:
            s = 0.0
        if s > best:
            best, best_word = s, w
    return best, best_word


def _token_score(tok: str, entry: SettingsEntry, primary, secondary, group) -> tuple[float, str, bool]:
    """Bester Treffer eines Suchworts in Label/Gruppe (voll), Key-Tokens
    (x0.95), Key-Synonymen (x0.92) oder Gruppen-Synonymen (x0.84):
    (Score, Wort, aus_primary)."""
    p_score, p_word = _best_word_score(tok, primary)
    s_score, s_word = _best_word_score(tok, secondary)
    s_score *= _SECONDARY_FACTOR
    k_score, k_word = _best_word_score(tok, entry.key_words())
    k_score *= _KEY_FACTOR
    if k_score > s_score:
        s_score, s_word = k_score, k_word
    g_score, g_word = _best_word_score(tok, group)
    g_score *= _GROUP_FACTOR
    if g_score > s_score:
        s_score, s_word = g_score, g_word
    if p_score >= s_score:
        return p_score, p_word, True
    return s_score, s_word, False


def score_entry(toks: list[str], entry: SettingsEntry, require_all: bool = True) -> tuple[float, str]:
    """(Score 0-100, Grund). require_all: jedes Suchwort muss treffen, sonst
    0. Ohne: nicht treffende Woerter zaehlen 0 (Teiltreffer-Fallback)."""
    primary = entry.primary_words()
    secondary = entry.secondary_words()
    group = entry.group_words()
    total = 0.0
    matched = 0
    reasons: list[str] = []
    for tok in toks:
        score, word, from_primary = _token_score(tok, entry, primary, secondary, group)
        if score < _MIN_TOKEN_SCORE:
            if require_all:
                return 0.0, ""
            continue
        matched += 1
        total += score
        if not from_primary and word:
            reasons.append(word)
    if not matched:
        return 0.0, ""
    score = total / len(toks)
    # Mehrere Suchwoerter, die alle treffen, sind ein staerkeres Signal.
    if matched == len(toks) > 1:
        score = min(100.0, score + 2.0 * (len(toks) - 1))
    return score, " ".join(dict.fromkeys(reasons))


def _matches_anywhere(tok: str, entries: list[SettingsEntry]) -> bool:
    for entry in entries:
        score, _w, _p = _token_score(
            tok, entry, entry.primary_words(), entry.secondary_words(), entry.group_words())
        if score >= _MIN_TOKEN_SCORE:
            return True
    return False


def search(query: str, entries: list[SettingsEntry], limit: int = 8) -> list[SearchHit]:
    toks = query_tokens(query)
    if not toks:
        return []
    # Woerter, die NIRGENDS treffen ("lauter MACHEN", "schrift AENDERN"),
    # sind Rauschen und duerfen die restlichen Treffer nicht ausloeschen —
    # solange mindestens ein Wort irgendwo trifft.
    known = [tok for tok in toks if _matches_anywhere(tok, entries)]
    if known:
        toks = known
    hits: list[SearchHit] = []
    for entry in entries:
        score, reason = score_entry(toks, entry)
        if score >= _MIN_HIT_SCORE:
            hits.append(SearchHit(entry, score, reason))
    if not hits and len(toks) > 1:
        # Jedes Wort trifft irgendwo, aber keines gemeinsam ("cover handy"):
        # Teiltreffer statt leerer Liste — die naechstliegenden Zeilen.
        for entry in entries:
            score, reason = score_entry(toks, entry, require_all=False)
            if score >= _MIN_PARTIAL_SCORE:
                hits.append(SearchHit(entry, score, reason))
    # Score absteigend; bei Gleichstand das kuerzere Label zuerst ("Library-
    # Verzeichnis" vor "Playlist ... mit Library abgleichen ..."), danach
    # Eingabe-Reihenfolge (stabil) = Reihenfolge der Seite.
    hits.sort(key=lambda h: (-h.score, len(h.entry.primary_words())))
    return hits[:limit]
