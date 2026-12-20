"""
Library-Index - gleicht Spotify-Playlist-Tracks in EINEM Batch-Schritt gegen
die lokale Library ab, BEVOR Zotify laedt oder der Extended Finder sucht.

In der Library ist der Dateiname die Wahrheit ('Artist1, Artist2 - Title
(Extended Mix).ext', siehe GenreDetector._sync_tags_from_filename) — darum wird NUR
ueber Dateinamen gematcht, ohne Tag-Reads: os.walk ist auch auf dem
Netzlaufwerk guenstig, MutagenFile pro Datei teuer.

Match-Regel (bewusst konservativ, ein False-Positive wuerde einen gewollten
Track stillschweigend nie herunterladen):
  * Mix-Bezeichnung muss EXAKT passen (normalisiert; 'Original Mix' und
    'Original' gelten als "kein Mix" — Radio Edit vs. Extended Mix sind
    verschiedene Versionen und NIE Duplikate voneinander).
  * Artists muessen sich gegenseitig belegen und den Score-Schwellwert
    erreichen; der Basis-Titel muss WORTGLEICH sein (_title_words: Akzente,
    Apostrophe, Gross/Klein egal, Wortfolge zaehlt) — ein Fuzzy-Titel liess
    'Title - VIP' oder 'Into The Light' als 'Into The Night' durch (Audit
    30.11.2026), sortierte Woerter 'Day & Night' als 'Night & Day' (Audit
    04.12.2026).
"""

import os
import re
import unicodedata

from collections import Counter
from typing import NamedTuple

from rapidfuzz import fuzz

from musicautomate.core.audio_formats import AUDIO_EXTENSIONS
from musicautomate.core.i18n import t
from musicautomate.shops.utils import (
    artist_names_match, artists_corroborate, normalize_artist_name, split_artist_credit,
    strip_credit,
)
# Dieselbe Credit-Grammatik wie strip_credit (welcher Teil eines Titels ein
# feat-/w/-Credit ist) — nur um die GAESTE darin zu lesen (_credit_free_words).
from musicautomate.shops.utils import _CREDIT_RE, _WITHOUT_RE
# Die Laenderkuerzel des Shop-Kerns: _artist_units haelt ein Kuerzel am
# Namensende als eigenes Token; die Kernregel 'ein Kuerzel gehoert zu dem
# Namen, hinter dem es steht' laeuft hier auf den Namen des Library-Abgleichs
# (_codes_stay_with_library_names).
from musicautomate.shops.utils import (
    _COUNTRY_CODE_TOKENS, _artist_tokens, _codes_stay_in_name_lists, _core_artist_tokens,
    _names_match_codes_not_wandering,
)

# Mix-Suffixe fuers PARSEN der Library (split_mix -> Abgleich). Umbenannt wird
# nach VERSION_TAIL_WORDS (unten) — die Liste hier zu erweitern aenderte den
# Abgleich: 'Title (Extended Dub)' wuerde zur langen Fassung von 'Title - Dub'
# (mix_core), und der Finder wuerfe den Playlist-Track als vorhanden heraus
# (02.12.2026, tests/test_version_tail_brackets.py).
MIX_SUFFIXES = [
    "Mix", "Remix", "Edit", "Rework", "Bootleg", "Flip",
    "Remastered", "Remaster", "Live"
]

# Quelle: core/audio_formats (MP3, FLAC, WAV, AIFF).
SUPPORTED_EXTS = AUDIO_EXTENSIONS

# Zusaetzliche Tail-Woerter NUR fuers Parsen (split_mix): '(Extended)' und
# '(Extended Version)' enden auf kein MIX_SUFFIXES-Wort und blieben sonst im
# Basis-Titel. Bewusst NICHT in MIX_SUFFIXES (siehe dort).
_EXTRA_MIX_TAIL_WORDS = ["Extended", "Version"]

# Woerter, auf die eine Fassungsangabe endet — EINE Liste fuer das Umbenennen
# 'Artist - Titel - X Version' -> 'Artist - Titel (X Version)'
# (bracket_version_tail: Downloader, Genre-Modul) und die Remixer-Spalte der
# Playlist (gui/widgets/playlist_table). Seit 02.12.2026 gilt das generell
# fuer solche Formate. Nur ganze Woerter ('Haircut' ist keine
# Fassung), optional gefolgt von einer Jahreszahl/Nummer ('Remastered 2011').
# Ergaenzt um Schreibweisen ('Acappella', 'A Capella') und um das, was die
# Playlist-Anzeige schon kannte ('Mashup', 'Rerub', 'Re-Edit').
VERSION_TAIL_WORDS = (
    "Mix", "Remix", "Edit", "Version", "Rework", "Bootleg", "Flip", "VIP", "Dub",
    "Live", "Remaster", "Remastered", "Extended", "Instrumental",
    "Acapella", "Acappella", "A Capella", "A Cappella",
    "Refix", "Remake", "Remode", "Cut", "Mashup", "Mash-Up", "Mash Up", "Rerub",
    "Re-Edit", "Reedit",
)
# Regex-Baustein: ein Wort der Liste als ganzes Wort, dahinter optional eine
# Zahl. Laengere Eintraege zuerst ('Remastered' vor 'Remaster').
VERSION_TAIL_PATTERN = (
    r"(?<!\w)(?:"
    + "|".join(re.escape(w) for w in sorted(VERSION_TAIL_WORDS, key=len, reverse=True))
    + r")(?:\s+\d+(?:\.\d+)?)?"
)
_VERSION_TAIL_RE = re.compile(rf"^.*?{VERSION_TAIL_PATTERN}$", re.IGNORECASE)
# Trenner zwischen Artist, Titel und Fassung: ein Bindestrich MIT Leerzeichen
# davor und danach ('Re-Edit', 'Titel-X' trennen nichts).
_DASH_SEPARATOR_RE = re.compile(r"\s+-\s+")
# Eine Klammergruppe am Ende (ohne Klammer darin): '... (Radio Edit)'.
_TRAILING_GROUP_RE = re.compile(r"\s*\(([^()]*)\)$")

# 'Title (Extended Mix)' — letzte Klammergruppe am Ende, wenn sie auf ein
# Mix-Suffix endet. re.IGNORECASE weil Shops/Spotify die Schreibweise mischen.
_MIX_TAIL_RE = re.compile(
    r"^(?:.*\s)?(?:"
    + "|".join(re.escape(s) for s in MIX_SUFFIXES + _EXTRA_MIX_TAIL_WORDS)
    + r")$",
    re.IGNORECASE,
)
# Schlussgruppe in runder ODER eckiger Klammer: Spotify schreibt Fassungen
# auch so ('Face Down (Ass Up) [Restricted & Revoxx Rework]'); vorher blieb
# die eckige Klammer im Basis-Titel, und die Datei '... (Restricted & Revoxx
# Rework)' galt nicht als dieselbe Fassung (Audit 04.12.2026, LI-04).
_PAREN_TAIL_RE = re.compile(r"(?:\(([^()]*)\)|\[([^\[\]]*)\])\s*$")


def is_music_dir_match(match: dict) -> bool:
    """True, wenn der Abgleich-Treffer im Download-Ordner (music_dir) liegt
    statt in der Library. Fehlt 'source' (alte Fakes/Tests) -> Library."""
    return (match or {}).get("source") == LibraryIndex.SOURCE_MUSIC_DIR


def duplicate_badge(match: dict) -> str:
    """Kachel-Badge fuer einen Abgleich-Treffer: 'In Library' bzw.
    'Neue Tracks' (liegt im Neue-Tracks-Ordner, noch nicht exportiert).
    Kurz halten: die Kachel ist 150 px breit, 'Im Download-Ordner' waere
    201 px (Review 01.11.2026)."""
    return t("Neue Tracks") if is_music_dir_match(match) else t("In Library")


def _clean(s: str) -> str:
    """Identisch zur Downloader-Normalisierung: Satzzeichen weg, lowercase."""
    return re.sub(r"\s+", " ", re.sub(r"[,()\[\]&\-]", " ", s or "")).strip().lower()


# Verbinder zwischen Artists. Wort-Verbinder ('ft', 'feat.', 'x', 'vs') nur
# MIT umgebenden Leerzeichen — 'LUM!X' oder 'Softy' sind Namen. 'and'/'with'
# bewusst NICHT: 'Gin and Sonic', 'Florence and the Machine' sind EIN Artist.
# Ein GROSSES ' X ', dem direkt ein anderer Verbinder folgt, gehoert zum NAMEN
# ('Mr. X & Y', 'Lil Nas X feat. B'): als Verbinder gelesen schluckte es das
# Leerzeichen, das der naechste Verbinder braucht — heraus kamen 'Mr.' und
# 'feat. B' als Artists (Review 19.11.2026). Das kleine ' x ' bleibt immer
# Verbinder ('Rampa x &ME'); die Ausnahme gilt darum nur case-sensitiv fuers X.
_ARTIST_SPLIT_RE = re.compile(
    r"\s*[,;&]\s*"
    r"|\s+(?:feat\.?|ft\.?|featuring|vs\.?)\s+"
    r"|\s+(?-i:X)\s+(?!\s*(?:[,;&]|(?:feat\.?|ft\.?|featuring|vs\.?)\s))"
    r"|\s+(?-i:x)\s+",
    re.IGNORECASE,
)


def split_artist_names(artist: str) -> tuple[str, ...]:
    """'A1, A2 & A3 ft A4' -> ('A1', 'A2', 'A3', 'A4'). Muss VOR _clean
    passieren, weil _clean die Separatoren entfernt.

    Dateinamen schreiben Collabs auch als 'S3RL ft Beanie' / 'A x B', Spotify
    liefert Einzel-Artists — ohne diese Trennung blieb das EIN Name und die
    bidirektionale Korroboration scheiterte (Review 21.09.2026)."""
    return tuple(p.strip() for p in _ARTIST_SPLIT_RE.split(artist or "") if p.strip())


_APOSTROPHES_RE = re.compile(r"['’‘`´]")
_WORD_RE = re.compile(r"[^\W_]+")
_TITLE_CONNECTORS = {"ft": "feat", "featuring": "feat"}
# Grenzen der Titelteile fuer die 'and'-Regel (_title_words), im gefalteten
# Titel: jede Klammer, ein Gedankenstrich zwischen Leerzeichen, der Beginn
# eines Gast-Credits ('feat. X', 'w/ X'; 'w/o' ist "without"). Keine Grenze
# sind Zeichen, die ein Dateiname nicht tragen kann (':', '/', '|'): die
# Datei zu 'Love: And Hate' heisst 'Love And Hate'. Das 'w/' des Credits
# steht in der Datei als 'w_' (Export und zotify ersetzen '/' durch '_') und
# ist dort dieselbe Grenze - sonst galt die Datei 'Then And w_ Kirov' fuer
# 'Then w/ Kirov' als vorhanden und fuer 'Then And w/ Kirov' nicht
# (05.12.2026).
_TITLE_SECTION_RE = re.compile(
    r"[()\[\]]|(?<=\s)[-\u2013\u2014](?=\s)"
    r"|(?:^|(?<=\s))(?=(?:featuring|feat|ft)\b\.?\s|w\s*[/_](?!o(?:ut)?\b))")


def _title_words(title: str) -> tuple[str, ...]:
    """Die Woerter aus _title_word_sequence in der Folge des Titels, ohne
    ein 'and' ZWISCHEN zwei Titelwoertern desselben Titelteils (die Form des
    Library-Abgleichs: 'Rock & Roll' == 'Rock Roll'). Titelteile
    (_title_word_sections): der Titel selbst, jede Klammer, was hinter einem
    Gedankenstrich zwischen Leerzeichen steht, ein Gast-Credit. Am Rand
    eines Titelteils verbindet 'and' nichts und bleibt ein Wort, und ein
    Wort mit Ziffer ('2', 'U2', '4ever') verankert keinen Verbinder. Die
    Ankerregel ist die des Shop-Kerns (shops.utils._drop_inner_connectors);
    anders als dort zaehlt hier auch ein alleinstehendes '&' als 'and' (der
    Kern laesst '&' immer weg).

    Am veroeffentlichten Stand fiel 'and' ueberall weg: 'And Then' in der
    Playlist galt mit der Datei 'Then' als vorhanden und fiel ohne Download
    aus der Playlist, ebenso 'Vitamin & 2' mit 'Vitamin 2' und 'Then And
    (feat. Kirov)' mit 'Then (feat. Kirov)'
    (05.12.2026).
    NICHT sortiert: 'Day & Night' in der Library liess den Playlist-Track
    'Night & Day' sonst still als vorhanden aus der Playlist fallen (Audit
    04.12.2026, LI-02)."""
    out: list[str] = []
    for words in _title_word_sections(title):
        anchors = [i for i, w in enumerate(words) if w != "and" and not any(c.isdigit() for c in w)]
        if anchors:
            first, last = anchors[0], anchors[-1]
            out.extend(w for i, w in enumerate(words) if not (w == "and" and first < i < last))
        else:
            out.extend(words)
    return tuple(out)


def _title_word_sequence(title: str) -> tuple[str, ...]:
    """Die WOERTER eines Titels in der Reihenfolge des Titels,
    schreibweisen-neutral: Akzente gefaltet, Apostrophe entfernt ("Don’t" ==
    "Don't" == "Dont"), sonstige Satzzeichen sind Worttrenner. Zwei Titel mit
    gleichem Ergebnis bestehen aus denselben Woertern in derselben Folge.

    Gefaltet wird nur nach LATEINISCHEM Grundzeichen, danach NFC: Dakuten der
    Kana und das Breve im 'й' unterscheiden Woerter ('ハート' Heart != 'バード'
    Bird, 'Мой' != 'Мои') und waeren fuer _WORD_RE sonst Worttrenner
    (Gegenpruefung 01.12.2026). Verbinder sind vereinheitlicht: ein
    alleinstehendes '&' zaehlt als 'and' ('Rock & Roll' == 'Rock and Roll'),
    'ft'/'featuring' zaehlen als 'feat'.

    MIT 'and' — die Identitaet einer Datei (export_history._identity) braucht
    auch die Verbinder: 'Rock Roll' ist nicht 'Rock and Roll'
    (03.12.2026). _title_words laesst fuer den Library-Abgleich ein 'and'
    zwischen zwei Titelwoertern desselben Titelteils weg."""
    return tuple(w for words in _title_word_sections(title) for w in words)


def _title_word_sections(title: str) -> list[tuple[str, ...]]:
    """Die Woerter aus _title_word_sequence, nach Titelteilen gruppiert
    (Grenzen: _TITLE_SECTION_RE). Hintereinander gelesen sind es genau die
    Woerter von _title_word_sequence: eine Grenze liegt nie in einem Wort."""
    out: list[str] = []
    base_latin = False
    for ch in unicodedata.normalize("NFKD", title or "").casefold():
        if unicodedata.combining(ch):
            if base_latin:
                continue
        else:
            base_latin = unicodedata.name(ch, "").startswith("LATIN")
        out.append(ch)
    folded = unicodedata.normalize("NFC", "".join(out))
    folded = re.sub(r"(?<!\S)&(?!\S)", " and ", folded)
    folded = _APOSTROPHES_RE.sub("", folded)
    return [tuple(_TITLE_CONNECTORS.get(w, w) for w in _WORD_RE.findall(part))
            for part in _TITLE_SECTION_RE.split(folded)]


def _artist_key(names: tuple[str, ...]) -> str:
    """Normalisierter Artist-String fuer den Fuzzy-Score — aus den EINZELNAMEN,
    damit Verbinder-Woerter ('feat.') den Score nicht druecken. Normalisiert
    wie der Artist-Vergleich des Shop-Kerns (normalize_artist_name), jeder
    Einzelname zu EINEM Token zusammengezogen ('O.B.I_' -> 'obi', 'sin:port'
    -> 'sinport'): zotify schreibt einen Punkt am Namensende als '_'
    ('O.B.I.' -> 'O.B.I_'), _clean liess beides stehen und der Score fiel auf
    83 — die eigene Datei galt nicht als vorhanden (Audit 04.12.2026, LI-01).
    Zusammengezogen, damit ein Satzzeichen IM Namen ('sin:port' gegen
    'sinport') nicht ueber token_sort die Reihenfolge der Woerter
    verschiebt; die Namen bleiben getrennt ('A1, A2' == 'A2, A1').

    Wird ein Einzelname dabei leer ('!!!', Crosses '†††'), zaehlt
    sein Rohname casefold — wie der Rohname-Fallback in artist_names_match;
    sonst waere der Schluessel '' und _match_one braeche ab (Gegenpruefung
    04.12.2026, LI-01).

    Die zwei Zusaetze, die der Namensvergleich des Shop-Kerns als harmlos
    durchlaesst, bleiben EIGENE Tokens: ein 'The' am Namensanfang und ein
    Laenderkuerzel am Namensende ('The Rocketman' -> 'the rocketman',
    'Exceed (UK)' / 'Rein NL' -> 'exceed uk' / 'rein nl' — das Kuerzel unter
    derselben Bedingung wie im Kern: letztes von mehreren Tokens).
    Zusammengezogen stieg die Aehnlichkeit von 'exceeduk' zu 'exceed' von
    80,0 auf 85,7 und die von 'therocketman' zu 'rocketman' von 81,8 auf
    85,7, beide damit ueber die Schwelle: die Datei eines Namensvetters galt
    als vorhanden, der Playlist-Track fiel ungeladen aus der Playlist. Vor
    LI-01 war das nicht so, gewollt war es nie
    (05.12.2026).

    Jeder Name ist eine Einheit 'Artikel Name Kuerzel'; die Einheiten stehen
    nach dem Namen geordnet ('A1, A2' == 'A2, A1'), und der Schluessel wird
    OHNE Sortieren der Woerter verglichen (fuzz.ratio in _best_entry).
    Sortiert liefen die Zusaetze frei durch den ganzen Credit: 'Exceed (UK) &
    Kai' gegen 'Kai (UK) & Exceed' und 'The Rocketman, Kai' gegen 'Rocketman,
    The Kai' ergaben 100, 'Say It' gegen 'SayIt' dagegen nur 54,5 ('it say')
    statt 90,9 (05.12.2026). Ein
    Zusatz auf nur einer Seite misst sich wie zuvor (eine Einfuegung, gleich
    an welcher Stelle; an einem mehrfach genannten Namen ueber
    _twin_aligned_keys)."""
    return _units_key(_artist_units(names))


def _artist_unit(name: str) -> tuple[str, str, str]:
    """Die Einheit (Name, Artikel, Kuerzel) eines Einzelnamens (siehe
    _artist_key)."""
    words = normalize_artist_name(name).replace(".", " ").split()
    article = words.pop(0) if len(words) > 1 and words[0] == "the" else ""
    code = words.pop() if len(words) > 1 and words[-1] in _COUNTRY_CODE_TOKENS else ""
    squashed = "".join(words)
    if not squashed:
        squashed = "".join((name or "").casefold().split())
    return squashed, article, code


def _artist_units(names: tuple[str, ...]) -> list[tuple[str, str, str]]:
    """Die Einheiten eines Credits, geordnet (siehe _artist_key)."""
    return sorted(_artist_unit(name) for name in names)


def _units_key(units) -> str:
    """Der Schluessel aus Einheiten: je Einheit 'Artikel Name Kuerzel'."""
    return " ".join(part for squashed, article, code in units for part in (article, squashed, code) if part)


def _twin_aligned_keys(pl_names: tuple[str, ...], lib_names: tuple[str, ...]) -> tuple[str, str] | None:
    """Die beiden Schluessel, wenn sich zwei Credits in GENAU EINEM
    einseitigen Zusatz unterscheiden und der an einem mehrfach genannten
    Namen steht ('Kai (UK), Kai (NL)' gegen die Datei 'Kai, Kai (NL)'); sonst
    None. Vorn stehen die Einheiten, die beide Seiten gleich tragen, dahinter
    die eine Einheit mit bzw. ohne den Zusatz: er misst sich als eine
    Einfuegung, wie an einem Namen, der nur einmal dasteht.

    Jede Seite fuer sich geordnet (_artist_units), steht der Zusatz, den nur
    eine Seite traegt, mal vor und mal hinter der gemeinsamen Einheit: 'kai
    nl kai uk' gegen 'kai kai nl' ergibt 69,6, gegen 'Kai (UK), Kai' dagegen
    87,0 (eine Einfuegung). Am veroeffentlichten Stand verglich die Schwelle
    die sortierten Woerter des ganzen Credits, und beide Dateien galten als
    vorhanden (87,0).

    Nur dieser eine Fall. Bei jedem weiteren Unterschied (zwei Zusaetze, ein
    Name mehr, zwei verschiedene Kuerzel) bleibt es beim geordneten
    Schluessel: stuenden sich in einem umgestellten Schluessel zwei Zusaetze
    gegenueber, teilten sie sich Zeichen, und die Aehnlichkeit laege ueber
    der zweier Einfuegungen ('Charlie Sparks, Charlie Sparks (UK), The
    Charlie Sparks (UK)' gegen die Datei 'Charlie Sparks (NL) & Charlie
    Sparks (UK) & Charlie Sparks (UK)': umgestellt 95,0, geordnet 93,1 - bei
    der Schwelle 95 gilt die Datei nicht als vorhanden, wie am
    veroeffentlichten Stand; 05.12.2026)."""
    pl_units, lib_units = Counter(_artist_units(pl_names)), Counter(_artist_units(lib_names))
    shared = pl_units & lib_units
    pl_rest, lib_rest = list((pl_units - shared).elements()), list((lib_units - shared).elements())
    if len(pl_rest) != 1 or len(lib_rest) != 1:
        return None
    (name, pl_article, pl_code), (lib_name, lib_article, lib_code) = pl_rest[0], lib_rest[0]
    if name != lib_name or not any(unit[0] == name for unit in shared):
        return None
    if (pl_article != lib_article) == (pl_code != lib_code) or (pl_code and lib_code and pl_code != lib_code):
        return None
    head = sorted(shared.elements())
    return _units_key(head + pl_rest), _units_key(head + lib_rest)


def _codes_stay_with_library_names(pl_names: tuple[str, ...], lib_names: tuple[str, ...]) -> bool:
    """Ein Laenderkuerzel gehoert zu dem Namen, hinter dem es steht - auf
    den Namen, die der Library-Abgleich selbst gebildet hat
    (split_artist_names; nichts wird wieder zusammengefuegt, der Shop-Kern
    zerlegt einen Credit an mehr Verbinder-Woertern als der Abgleich).

    Zuerst gehoeren die Namen zueinander, die beide Seiten gleich tragen
    (derselbe Name der Einheit, dasselbe Kuerzel oder keines; der Artikel
    zaehlt dabei nicht; _artist_unit). Was uebrig bleibt:
    - gleich viele Namen auf beiden Seiten: traegt irgendein Name des
      Credits ein Kuerzel, gilt die Eins-zu-eins-Zuordnung des Kerns
      (shops.utils._names_match_codes_not_wandering), auch wenn im Rest
      selbst keines mehr steht - 'Kai Et, Kai, Kai, Mio (UK)' ist nicht 'Kai
      Et, Kai Et, Kai, Mio (UK)' (05.12.2026);
      ohne jedes Kuerzel entscheidet die Schwelle wie am veroeffentlichten
      Stand. Traegt ein Paar ein Kuerzel nur auf der Playlist-Seite und ein
      ANDERES Paar dasselbe Kuerzel nur auf der Library-Seite, steht es an
      verschiedenen Namen ('Kai (UK) & Exceed' ist nicht 'Exceed (UK) &
      Kai'); zwei Namensvetter mit verschiedenen Kuerzeln sind verschiedene
      Acts ('Kai, Kai (UK)' ist nicht 'Kai, Kai (DE)').
    - nur auf einer Seite bleiben Namen uebrig (sie traegt alle Namen der
      anderen und weitere): ohne Kuerzel, oder als Wiederholung eines
      gemeinsamen Namens samt Kuerzel (der doppelt genannte Gast: 'Kai Et
      [BE]' gegen 'Kai Et [BE] feat. Kai Et [BE]'), entscheidet die
      Schwelle; ein uebriger Name mit einem Kuerzel, das kein gemeinsamer
      Name traegt, ist ein weiterer Act ('YellowHeads (BE), The Ran-D' ist
      nicht 'YellowHeads (BE), The Ran-D, Ran-D (UK)'; NP4-3).
    - ungleich viele auf beiden Seiten: tragen beide Reste Kuerzel, steht
      keines davon hinter demselben Namen der anderen Seite - ein anderer
      Credit ('Lang (UK), Lu Lang, Mo, Mo' ist nicht 'Lang, Lu Lang (UK),
      Mo'); sonst gilt die Regel des Kerns fuer ungleiche Zahl auf allen
      Namen."""
    lib_rest = list(lib_names)
    lib_keys = [_artist_unit(name)[::2] for name in lib_rest]
    pl_rest, shared = [], set()
    for name in pl_names:
        key = _artist_unit(name)[::2]
        if key in lib_keys:
            at = lib_keys.index(key)
            del lib_keys[at], lib_rest[at]
            shared.add(key)
        else:
            pl_rest.append(name)
    if len(pl_rest) == len(lib_rest):
        if not any(_kernel_codes(tuple(pl_names) + tuple(lib_names))):
            return True
        return _names_match_codes_not_wandering(pl_rest, lib_rest, _kernel_codes(pl_rest), _kernel_codes(lib_rest))
    if not pl_rest or not lib_rest:
        rest_keys = [_artist_unit(name)[::2] for name in pl_rest or lib_rest]
        return all(not code or (name, code) in shared for name, code in rest_keys)
    if any(_artist_unit(name)[2] for name in pl_rest) and any(code for _, code in lib_keys):
        return False
    return _codes_stay_in_name_lists(pl_names, lib_names)


def _kernel_codes(names) -> list[str]:
    """Das Laenderkuerzel je Name, wie der Shop-Kern es liest ('' = keines)."""
    return [_core_artist_tokens(_artist_tokens(name))[1] for name in names]


def _artist_letters(names: tuple[str, ...]) -> tuple[str, ...]:
    """Jeder Einzelname ganz zusammengezogen (samt Artikel und Kuerzel),
    geordnet: sind diese Formen auf beiden Seiten gleich, unterscheiden sich
    die Credits nur in Satzzeichen und Leerzeichen IM Namen ('Say It' /
    'SayIt', 'Kai UK' / 'KaiUK') - das zaehlt bei keiner Schwelle
    (05.12.2026)."""
    letters = []
    for name in names:
        squashed = "".join(normalize_artist_name(name).replace(".", " ").split())
        letters.append(squashed or "".join((name or "").casefold().split()))
    return tuple(sorted(letters))


# Einleitung eines Credits ('(feat. ', '[ft. ', 'w/ ') und schliessende
# Klammer — uebrig bleiben die Gaeste.
_CREDIT_HEAD_RE = re.compile(r"^[\s(\[]*(?:(?:featuring|feat|ft)\b\.?\s+|w\s*/\s*)", re.IGNORECASE)


def _credit_free_words(base: str, names: tuple[str, ...]) -> tuple[str, ...] | None:
    """_title_words des Basis-Titels OHNE Gast-Credit ('GEMINI feat. DOOLIE'
    -> ('gemini',)), wenn JEDER Gast darin unter names steht; sonst None
    (auch ohne Credit). Shops und Dateinamen fuehren den Gast mal im Titel,
    mal nur in der Artist-Liste (Audit 04.12.2026, LI-03).

    Fail-closed: ein Gast, der nicht als Artist dasteht, laesst den Credit
    Titelteil bleiben — so wird 'Title feat. Z' nie zu 'Title'. Weil
    strip_credit einen Credit ohne Klammer bis zum Titelende liest, waere
    'X feat. Y Uptempo' sonst 'X'; der "Gast" 'Y Uptempo' steht aber nicht
    unter den Artists, also bleibt es beim vollen Titel. Bleibt ohne Credit
    kein Wort uebrig ('(feat. B)'), gibt es keine credit-freie Form (None):
    () waere sonst gleich jedem wortlosen Titel ('???') — Gegenpruefung
    04.12.2026, LI-03."""
    text = _WITHOUT_RE.sub("without", base or "")
    credits = [m.group(0) for m in _CREDIT_RE.finditer(text)]
    if not credits:
        return None
    for credit in credits:
        guests = split_artist_credit(_CREDIT_HEAD_RE.sub("", credit).rstrip(")] \t"))
        if not guests or not all(any(artist_names_match(g, n) for n in names) for g in guests):
            return None
    return _title_words(strip_credit(base)) or None


def split_artist_title(stem: str) -> tuple[str, str]:
    """'Artist1, Artist2 - Title (Mix)' -> ('Artist1, Artist2', 'Title (Mix)').

    Gesplittet wird am ERSTEN ' - ' (gleiche Konvention wie
    GenreDetector._sync_tags_from_filename). Ohne ' - ' gibt es keinen Artist-Teil
    -> ('', stem).
    """
    parts = (stem or "").split(" - ", 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "", (stem or "").strip()


def split_mix(title: str) -> tuple[str, str]:
    """Trennt Basis-Titel und Mix-Bezeichnung.

    Versteht BEIDE Schreibweisen:
      * Library/Datei:  'Title (Extended Mix)'  (Klammer am Ende, rund
                        oder eckig: 'Title [Extended Mix]')
      * Spotify-Titel:  'Title - Extended Mix'  (Dash-Suffix)
    Eine Klammer, die NICHT auf ein Mix-Suffix endet ('(feat. X)'), bleibt
    Teil des Basis-Titels. Ohne Mix -> (title, '').
    """
    title = (title or "").strip()

    m = _PAREN_TAIL_RE.search(title)
    group = m and (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    if group and _MIX_TAIL_RE.match(group):
        return title[: m.start()].strip(), group

    parts = title.rsplit(" - ", 1)
    if len(parts) == 2 and _MIX_TAIL_RE.match(parts[1].strip()):
        return parts[0].strip(), parts[1].strip()

    return title, ""


def bracket_version_tail(name: str, *, with_artist: bool = True) -> str:
    """'Artist - Titel - X Version' -> 'Artist - Titel (X Version)'.

    name: Dateiname OHNE Endung (bzw. mit with_artist=False ein Titel-Tag
    ohne Artist: 'Titel - X Version' -> 'Titel (X Version)'). Das LETZTE
    ' - '-Segment kommt in Klammern, wenn es auf ein Wort aus
    VERSION_TAIL_WORDS endet (ganzes Wort, optional mit Jahreszahl/Nummer) —
    wiederholt von hinten, solange es greift:
    'Titel - X Remix - Radio Edit' -> 'Titel (X Remix) (Radio Edit)'.
    Davor muss immer 'Artist - Titel' stehen bleiben: bei nur EINEM ' - ' ist
    der vermeintliche Mix der Songtitel ('Kalibra - Ibiza Summer Mix', Audit
    2026-08-31). Klammern, die schon hinter dem Segment stehen, zaehlen mit,
    wenn sie selbst Fassungen sind — so hinterliess die alte Downloader-Regex
    'Titel - X Remix (Radio Edit)' (-> 'Titel (X Remix) (Radio Edit)'). Eine
    runde Klammer IM Segment laesst es stehen: 'Comeback (Rein (NL) Remix)'
    kann split_mix nicht lesen (verschachtelt), der Library-Abgleich verloere
    die Fassung. Schreibweise bleibt wie sie ist; ohne Treffer kommt name
    unveraendert zurueck. Reine Textfunktion, kein Dateizugriff."""
    head = (name or "").rstrip()
    tails: list[str] = []
    keep = 2 if with_artist else 1        # Trenner, die mindestens da sein muessen
    while True:
        separators = list(_DASH_SEPARATOR_RE.finditer(head))
        if len(separators) < keep:
            break
        last = separators[-1]
        segment = head[last.end():].strip()
        rest = head[:last.start()].rstrip()
        groups: list[str] = []
        while (group := _TRAILING_GROUP_RE.search(segment)) is not None:
            groups.insert(0, group.group(1).strip())
            segment = segment[:group.start()].rstrip()
        if (not rest.strip() or "(" in segment or ")" in segment
                or not all(_VERSION_TAIL_RE.match(part) for part in [segment] + groups)):
            break
        # Fail-closed (Gegenpruefung 03.12.2026): ein Segment, das mit einer
        # Titelnummer beginnt, ist das Album-Schema 'Artist - Album - 03
        # Titel' und keine Fassung ('2011 Remaster' hat vier Ziffern); eines,
        # das mit '-' beginnt, stammt aus einem doppelten Trenner.
        if segment.startswith("-") or re.match(r"\d{1,3}\s", segment):
            break
        tails[:0] = [segment] + groups
        head = rest
    if not tails:
        return name
    return head + "".join(f" ({tail})" for tail in tails)


def normalize_mix(mix: str) -> str:
    """Normalisiert die Mix-Bezeichnung fuer den Exakt-Vergleich.

    'Original Mix'/'Original' == kein Mix (Beatport-Konvention: der Original
    Mix IST der Track). Alles andere bleibt als normalisierter String —
    'Radio Edit' vs. 'Extended Mix' duerfen nie kollidieren.
    """
    cleaned = _clean(mix)
    if cleaned in ("", "original", "original mix"):
        return ""
    return cleaned


# Laengenwoerter fuer den Finder-Modus (accept_longer_version). Bewusst eng:
# als Wort gilt NUR 'extended' als lang. 'Club Mix' ist oft musikalisch eine
# andere Fassung, und 'dj' steckt in Artist-Namen ('DJ Antoine Remix').
_LONG_MIX_WORDS = frozenset({"extended"})
# Ganze Mix-Bezeichnungen, die eine Langfassung des Originals SIND: S3RL & Co.
# verkaufen den DJ-freundlichen Extended Mix als '(DJ Edit)'. Nur als ganze
# Bezeichnung — 'DJ Mix' (gemixte, gekuerzte Fassung) gehoert nicht dazu.
_LONG_MIX_PHRASES = frozenset({"dj edit"})
_SHORT_MIX_WORDS = frozenset({"radio"})
_LENGTH_MIX_WORDS = _LONG_MIX_WORDS | _SHORT_MIX_WORDS | {"original"}
_GENERIC_MIX_WORDS = frozenset({"mix", "version", "edit"})


def mix_core(mix: str) -> tuple[str, str]:
    """Zerlegt eine Mix-Bezeichnung in (Kern, Laengenklasse).

    Der Kern ist die Mix-Bezeichnung OHNE Laengenwort — er sagt, WELCHE
    Fassung es ist ('alok remix', 'vip mix', '' = das Original). Die
    Laengenklasse ('short' | 'standard' | 'long') sagt, wie lang sie ist:

        'Extended Mix'        -> ('',           'long')
        'Alok Extended Remix' -> ('alok remix', 'long')
        'Alok Remix'          -> ('alok remix', 'standard')
        'Radio Edit'          -> ('',           'short')
        'Edit'                -> ('edit',       'standard')
        'DJ Edit'             -> ('',           'long')   (_LONG_MIX_PHRASES)

    Fuellwoerter ('mix', 'version', 'edit') fallen nur weg, wenn daneben ein
    Laengenwort stand — ein nacktes 'Edit' ist eine eigene (gekuerzte) Fassung
    und darf nie mit dem Original zusammenfallen.
    """
    cleaned = _clean(mix)
    if cleaned in _LONG_MIX_PHRASES:
        return "", "long"
    tokens = cleaned.split()
    if _LONG_MIX_WORDS.intersection(tokens):
        length = "long"
    elif _SHORT_MIX_WORDS.intersection(tokens):
        length = "short"
    else:
        length = "standard"
    rest = [tok for tok in tokens if tok not in _LENGTH_MIX_WORDS]
    if len(rest) != len(tokens) and all(tok in _GENERIC_MIX_WORDS for tok in rest):
        rest = []
    return " ".join(rest), length


class _Entry(NamedTuple):
    """Ein indexierter Dateiname. words/free_words einmal beim Scan
    berechnet (_title_words bzw. _credit_free_words des Basis-Titels);
    seq = Scan-Reihenfolge (Library vor Download-Ordner)."""
    artist_key: str
    base_clean: str
    path: str
    names: tuple[str, ...]
    source: str
    words: tuple[str, ...]
    free_words: tuple[str, ...] | None
    seq: int


def _same_title(pl_words, pl_free, lib_words, lib_free) -> bool:
    """Basis-Titel gleich: dieselben Woerter in derselben Folge — oder nur
    EINE Seite traegt einen Gast-Credit, dessen Gaeste unter ihren Artists
    stehen, und ohne ihn sind die Woerter gleich ('GEMINI feat. DOOLIE' ==
    'GEMINI'). Tragen beide Seiten einen Credit, muss er gleich sein: 'Title
    feat. X' ist nicht 'Title feat. Y' (Gegenpruefung 04.12.2026, LI-03)."""
    if pl_words == lib_words:
        return True
    if (pl_free is None) == (lib_free is None):
        return False
    return (pl_free if pl_free is not None else pl_words) == (
        lib_free if lib_free is not None else lib_words)


class LibraryIndex:
    """Dateinamen-Index der Library fuer den zentralen Playlist-Abgleich."""

    # Herkunft eines Index-Eintrags / Treffers (match_tracks()["source"]).
    SOURCE_LIBRARY = "library"
    SOURCE_MUSIC_DIR = "music_dir"

    def __init__(self, library_dir: str | None = None, log=None,
                 music_dir: str | None = None):
        """library_dir=None: Library UND Download-Ordner (music_dir) aus der
        Config. Mit explizitem library_dir wird music_dir nur indexiert, wenn
        es ebenfalls explizit uebergeben wird (Tests, die nur die Library
        meinen, bleiben unveraendert)."""
        if library_dir is None:
            from musicautomate.core.config import Config
            cfg = Config()
            library_dir = cfg["library_dir"]
            if music_dir is None:
                music_dir = cfg.get("music_dir")
        self._library_dir = library_dir
        # Download-Ordner (newTracks): geladene, noch nicht exportierte
        # Tracks zaehlen ebenfalls als "schon da" — sonst fand der Abgleich
        # sie nicht, zotify skippte sie mit FILE ALREADY EXISTS (kein
        # DOWNLOADED -> kein Sofortpfad) und sie blieben bei jedem Lauf in
        # der Playlist haengen (Bug 01.11.2026, 'Aphøtic - Ethereal').
        self._music_dir = music_dir
        self._log = log or (lambda msg: None)
        # Ein _Entry pro Datei, gruppiert nach normalisierter Mix-Bezeichnung
        # und darin nach Titelwoertern (words, dazu free_words ohne Gast-
        # Credit): der Abgleich prueft nur Eintraege mit passenden Woertern
        # statt linear alle der Mix-Gruppe — bei tausenden fremden Extended-Dateien
        # kosteten einige hundert Tracks sonst Sekunden, bei zehntausenden Dateien
        # ueber eine Minute (Audit 04.12.2026, LI-05). Das Ergebnis aendert sich nicht: _best_entry
        # verlangt die Wortgleichheit ohnehin.
        self._by_mix: dict[str, dict[tuple[str, ...], list[_Entry]]] = {}
        # Nur die LANGEN Versionen ('... Extended ...'), gruppiert nach
        # Mix-Kern (mix_core) — Nachschlagetabelle fuer accept_longer_version.
        self._long_by_core: dict[str, dict[tuple[str, ...], list[_Entry]]] = {}
        self._n_files = 0
        self._n_music_files = 0
        self._n_skipped = 0
        # Integritaets-Cache fuer Download-Ordner-Kandidaten (path -> ok).
        self._music_file_ok: dict[str, bool] = {}

    @property
    def size(self) -> int:
        """Alle indexierten Dateien (Library + Download-Ordner)."""
        return self._n_files

    @property
    def music_dir_size(self) -> int:
        """Davon aus dem Download-Ordner."""
        return self._n_music_files

    def scan(self, cancel_check=None) -> int:
        """Walkt die Library (und den Download-Ordner) und indexiert alle
        Audio-Dateinamen.

        Dateien ohne 'Artist - Title'-Schema werden bewusst NICHT indexiert
        (ohne Artist-Anteil waere jeder Match ein Ratespiel) — nur gezaehlt
        und einmal summarisch geloggt. Returns: Anzahl indexierter Dateien.
        """
        self._by_mix = {}
        self._long_by_core = {}
        self._n_files = 0
        self._n_music_files = 0
        self._n_skipped = 0

        if not self._library_dir or not os.path.isdir(self._library_dir):
            self._log(t("Library-Abgleich: Library-Verzeichnis nicht gefunden: {path}").format(
                path=self._library_dir,
            ))
            return 0

        if not self._walk(self._library_dir, self.SOURCE_LIBRARY, cancel_check):
            return self._n_files

        # Download-Ordner nur, wenn er NICHT schon Teil der Library ist
        # (gleicher Ordner oder Unterordner -> waere doppelt indexiert).
        music_dir = self._music_dir
        if music_dir and os.path.isdir(music_dir) and not self._inside_library(music_dir):
            before = self._n_files
            if not self._walk(music_dir, self.SOURCE_MUSIC_DIR, cancel_check):
                return self._n_files
            self._n_music_files = self._n_files - before
            if self._n_music_files:
                self._log(t("Library-Abgleich: zusätzlich {n} Datei(en) im Download-Ordner indexiert.").format(
                    n=self._n_music_files,
                ))

        if self._n_skipped:
            self._log(t("Library-Abgleich: {n} Datei(en) ohne 'Artist - Title'-Schema nicht indexiert.").format(
                n=self._n_skipped,
            ))
        return self._n_files

    def _inside_library(self, path: str) -> bool:
        """True, wenn path == library_dir oder darunter liegt."""
        try:
            lib = os.path.normcase(os.path.realpath(self._library_dir))
            other = os.path.normcase(os.path.realpath(path))
        except OSError:
            return False
        return other == lib or other.startswith(lib.rstrip("\\/") + os.sep)

    def _walk(self, root: str, source: str, cancel_check=None) -> bool:
        """Indexiert alle Audio-Dateien unter root. False bei Abbruch."""
        for dirpath, dirnames, files in os.walk(root):
            if cancel_check and cancel_check():
                return False
            if source == self.SOURCE_MUSIC_DIR:
                # Liegt die Library UNTER dem Download-Ordner, nicht ein
                # zweites Mal walken (Audit 01.11.2026).
                dirnames[:] = [d for d in dirnames
                               if not self._inside_library(os.path.join(dirpath, d))]
            for filename in files:
                if not filename.lower().endswith(SUPPORTED_EXTS):
                    continue
                stem = os.path.splitext(filename)[0]
                artist, title = split_artist_title(stem)
                if not artist or not title:
                    self._n_skipped += 1
                    continue
                base, mix = split_mix(title)
                names = split_artist_names(artist)
                entry = _Entry(
                    _artist_key(names), _clean(base),
                    os.path.join(dirpath, filename),
                    names, source,
                    _title_words(base), _credit_free_words(base, names),
                    self._n_files,
                )
                self._add(self._by_mix.setdefault(normalize_mix(mix), {}), entry)
                core, length = mix_core(mix)
                if length == "long":
                    self._add(self._long_by_core.setdefault(core, {}), entry)
                self._n_files += 1
        return True

    @staticmethod
    def _add(bucket: dict[tuple[str, ...], list[_Entry]], entry: _Entry) -> None:
        """Legt entry unter seinen Titelwoertern ab (und ohne Gast-Credit)."""
        bucket.setdefault(entry.words, []).append(entry)
        if entry.free_words is not None and entry.free_words != entry.words:
            bucket.setdefault(entry.free_words, []).append(entry)

    @staticmethod
    def _candidates(bucket, pl_words, pl_free) -> list[_Entry]:
        """Eintraege der Gruppe, deren Woerter (oder Woerter ohne Gast-Credit)
        zu denen des Playlist-Tracks passen koennen — in Scan-Reihenfolge,
        jeder einmal. Pruefen muss _best_entry."""
        if not bucket:
            return []
        found: dict[int, _Entry] = {}
        for key in {pl_words, pl_free} - {None}:
            for entry in bucket.get(key, ()):
                found[entry.seq] = entry
        return [found[seq] for seq in sorted(found)]

    def match_tracks(self, tracks: list[dict], threshold: int | None = None,
                     progress_cb=None, cancel_check=None,
                     accept_longer_version: bool = False) -> dict[str, dict]:
        """Gleicht alle Playlist-Tracks in einem Batch gegen den Index ab.

        Args:
            tracks: Playlist-Dicts mit id + artist/title (bzw. name).
            threshold: Fuzzy-Schwelle 0-100 fuer den Artist. Der Basis-Titel
                muss unabhaengig davon wortgleich sein. None -> Config-Wert.
            progress_cb: Callable(current, total) — ein Tick pro Track.
            cancel_check: Callable() -> bool. Bei True wird abgebrochen und
                das (unvollstaendige) Zwischenergebnis zurueckgegeben.
            accept_longer_version: NUR fuer den Extended Finder. Zusaetzlich
                zum exakten Mix zaehlt dann auch die LANGE Version DERSELBEN
                Fassung als Treffer ('B' bzw. 'B - Radio Edit' -> 'B (Extended
                Mix)', 'B - X Remix' -> 'B (X Extended Remix)') — der Finder
                sucht genau diese laengere Version; liegt sie schon in der
                Library, gibt es nichts mehr zu finden. Der Downloader laesst
                das AUS: fuer ihn sind Radio Edit und Extended Mix
                verschiedene Dateien.

        Returns:
            {track_id: {"path", "filename", "score", "artist", "title",
                        "longer_version", "source"}} — longer_version=True,
            wenn nicht der exakte Mix, sondern die lange Version gematcht
            hat; source = SOURCE_LIBRARY oder SOURCE_MUSIC_DIR (Datei liegt
            im Download-Ordner, noch nicht exportiert).
        """
        if threshold is None:
            from musicautomate.core.config import Config, DEFAULTS
            threshold = int(Config().get(
                "library_dedup_threshold", DEFAULTS["library_dedup_threshold"],
            ))

        duplicates: dict[str, dict] = {}
        total = len(tracks)
        for idx, track in enumerate(tracks, start=1):
            if cancel_check and cancel_check():
                return duplicates

            track_id = track.get("id")
            artist = track.get("artist") or ""
            title = track.get("title") or track.get("name") or ""
            if track_id and artist and title:
                match = self._match_one(artist, title, threshold, accept_longer_version,
                                        expected_ms=track.get("duration_ms"))
                if match:
                    path, score, longer_version, source = match
                    duplicates[track_id] = {
                        "path": path,
                        "filename": os.path.basename(path),
                        "score": score,
                        "artist": artist,
                        "title": title,
                        "longer_version": longer_version,
                        "source": source,
                    }

            if progress_cb:
                progress_cb(idx, total)

        return duplicates

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _match_one(self, artist: str, title: str, threshold: int,
                   accept_longer_version: bool = False,
                   expected_ms=None) -> tuple[str, float, bool, str] | None:
        """Returns (path, score, longer_version, source) oder None.
        expected_ms: Spotify-Laufzeit des Playlist-Tracks fuer das
        Integritaets-Gate von Download-Ordner-Kandidaten (nur exakter Mix)."""
        base, mix = split_mix(title)
        pl_names = split_artist_names(artist)
        artist_clean = _artist_key(pl_names)
        base_clean = _clean(base)
        if not artist_clean or not base_clean:
            return None
        pl_words = _title_words(base)
        pl_free = _credit_free_words(base, pl_names)

        # Integritaets-Gate fuer Download-Ordner-Kandidaten: beim EXAKTEN Mix
        # mit Spotify-Laufzeit (ein abgeschnittener Download, der sonst sauber
        # dekodiert, zaehlt nicht als vorhanden); beim
        # Langversions-Fallback OHNE Laufzeit (ein Extended Mix ist laenger als
        # der Radio-Edit der Playlist, nicht "beschaedigt").
        def usable_exact(path: str) -> bool:
            return self._music_file_usable(path, expected_ms)

        def usable_long(path: str) -> bool:
            return self._music_file_usable(path, None)

        # Der exakte Mix gewinnt immer — die lange Version ist nur der Fallback.
        best = self._best_entry(
            self._candidates(self._by_mix.get(normalize_mix(mix)), pl_words, pl_free),
            artist_clean, base_clean, pl_names, threshold,
            pl_words, pl_free, usable=usable_exact,
        )
        if best:
            return best[0], best[1], False, best[2]
        if not accept_longer_version:
            return None

        # Finder-Modus: dieselbe Fassung (gleicher Mix-Kern) liegt LANG vor —
        # nur in diese Richtung: eine Library-Datei ohne 'Extended' belegt
        # keine Laenge. Ist der Playlist-Track selbst schon lang, ist es
        # schlicht dieselbe Datei in anderer Schreibweise ('Extended Version'
        # vs. '(Extended Mix)').
        #
        # Der Basis-Titel muss auch hier WORTGLEICH sein (_best_entry), nicht
        # nur fuzzy >= Schwelle: Versions-Zusaetze, die split_mix nicht kennt
        # ('- VIP', '- Sped Up', '(Reprise)', '- Acoustic'), und Nachfolger
        # ('Title 2') bleiben im Basis-Titel haengen und scoren gegen lange
        # Titel locker 93-96. In einer grossen Library haette der Extended Mix
        # so hunderte ANDERE Aufnahmen "erfuellt" und sie still aus der
        # Playlist geworfen (Review 21.09.2026).
        core, _length = mix_core(mix)
        best = self._best_entry(
            self._candidates(self._long_by_core.get(core), pl_words, pl_free),
            artist_clean, base_clean, pl_names, threshold,
            pl_words, pl_free, usable=usable_long,
        )
        if best:
            return best[0], best[1], True, best[2]
        return None

    @staticmethod
    def _ffmpeg_exe():
        """ffmpeg aus der Config fuer den Decode-Check — None, wenn nicht
        konfiguriert/vorhanden (dann nur Frame-/Xing-Check)."""
        try:
            from musicautomate.core.config import Config
            exe = Config().get("ffmpeg_path") or ""
        except Exception:
            return None
        return exe if exe and os.path.isfile(exe) else None

    def _music_file_usable(self, path: str, expected_ms=None) -> bool:
        """Darf eine Datei aus dem Download-Ordner als 'vorhanden' zaehlen?

        Dort koennen Leichen liegen, die der Downloader selbst als beschaedigt
        gemeldet, aber nicht loeschen konnte (gesperrt durch Virenscanner/
        Cloud-Laufwerk; Log: "bitte manuell löschen", Track bleibt in der Playlist).
        Ohne diese Pruefung wuerde der naechste Lauf den Track wegen der
        kaputten Datei aus der Playlist werfen — danach laedt ihn nie wieder
        jemand (Review 01.11.2026). Darum: MP3-Frame-Check (ohne ffmpeg,
        billig, nur fuer die wenigen Kandidaten, die sonst Treffer waeren);
        nicht lesbar == nicht verifizierbar == zaehlt nicht. Library-Dateien
        werden NICHT geprueft (Export hat sie schon verifiziert; tausende Reads
        auf einem Netzlaufwerk waeren teuer)."""
        key = (path, int(expected_ms) if expected_ms else None)
        cached = self._music_file_ok.get(key)
        if cached is not None:
            return cached
        if not path.lower().endswith(".mp3"):
            ok, reason = True, ""
        else:
            try:
                from musicautomate.core.mp3_integrity import check_mp3_integrity
                # Derselbe Check wie Downloader._check_integrity: Frame-Kette,
                # Laufzeit gegen Spotify (expected_ms) und ffmpeg-Decode
                # (Audit 01.11.2026 — vorher nur die Frame-Kette).
                res = check_mp3_integrity(
                    path, expected_ms=key[1], ffmpeg_exe=self._ffmpeg_exe(),
                )
                ok, reason = bool(res.ok), (res.reason or "")
            except Exception as e:  # OSError (gesperrt), aber auch alles andere
                ok, reason = False, str(e)
        if not ok:
            self._log(t("Library-Abgleich: {file} im Download-Ordner ist beschädigt oder nicht lesbar ({reason}) — zählt nicht als vorhanden.").format(
                file=os.path.basename(path), reason=reason or "?",
            ))
        self._music_file_ok[key] = ok
        return ok

    @classmethod
    def _best_entry(cls, entries, artist_clean: str, base_clean: str,
                    pl_names: tuple[str, ...], threshold: int,
                    pl_words: tuple[str, ...], pl_free: tuple[str, ...] | None,
                    usable=None) -> tuple[str, float, str] | None:
        """Returns (path, score, source) oder None.
        Der Basis-Titel muss aus exakt denselben Woertern in derselben Folge
        bestehen (_same_title: _title_words, ein einseitiger Gast-Credit
        darf fehlen) — im exakten Mix-Zweig wie im Langversions-Fallback.
        usable(path) -> bool: Zusatz-Gate NUR fuer Download-Ordner-Eintraege,
        erst NACH dem Score (damit nur echte Kandidaten geprueft werden).
        Bei gleichem Score gewinnt der FRUEHERE Eintrag — die Library wird
        vor dem Download-Ordner gewalkt, ein Library-Treffer hat Vorrang."""
        best: tuple[str, float, str] | None = None
        for entry in entries:
            lib_artist, lib_base, path, lib_names, source = entry[:5]
            # Artist zuerst — billigstes Ausschlusskriterium. BIDIREKTIONALE
            # Korroboration ueber Einzelnamen statt token_set_ratio: das
            # lieferte bei Token-Teilmengen immer 100, wodurch 'MBK' als
            # Duplikat von 'MBK Heem' galt und 'Rebelion' als Duplikat der
            # Collab 'Rebelion, Warface' — der Playlist-Track wurde dann OHNE
            # Download geloescht (Audit 2026-08-30). Reihenfolge-Toleranz
            # ('A1, A2' vs 'A2, A1') bleibt; eine Teilbesetzung ist bewusst
            # KEIN Duplikat mehr (False-Negative = Doppel-Download, False-
            # Positive = stiller Trackverlust — s. Modul-Docstring).
            if not (artists_corroborate(pl_names, lib_names)
                    and artists_corroborate(lib_names, pl_names)):
                continue
            # Ein Laenderkuerzel gehoert zu dem Namen, hinter dem es steht
            # (Kernregel): 'Kai (UK) & Exceed' ist nicht 'Exceed (UK) & Kai'.
            # Je Name fuer sich liess die Bestaetigung das einseitige Kuerzel
            # durch; fuer den ungeteilten Credit ('... and ...') galt die
            # Regel im Namensvergleich schon (05.12.2026).
            # Auf den Namen des Abgleichs, nicht auf einem neu
            # gefuegten String; gleich
            # geschriebene Namen gehoeren zuerst zueinander.
            if not _codes_stay_with_library_names(pl_names, lib_names):
                continue
            # Score auf normalisierten Namen (_artist_key): die Schwelle
            # (library_dedup_threshold) bleibt wirksam, sperrt aber nicht
            # mehr die eigene zotify-Datei 'O.B.I_' aus (LI-01). Ohne
            # Sortieren der Woerter - die Einheiten des Schluessels sind
            # schon geordnet (_artist_key).
            a_score = fuzz.ratio(artist_clean, lib_artist)
            if a_score < threshold:
                # Genau ein einseitiger Zusatz an einem mehrfach
                # genannten Namen: als eine Einfuegung gemessen.
                aligned = _twin_aligned_keys(pl_names, lib_names)
                if aligned is not None:
                    a_score = max(a_score, fuzz.ratio(*aligned))
            if a_score < threshold and _artist_letters(pl_names) == _artist_letters(lib_names):
                a_score = 100.0
            if a_score < threshold:
                continue
            # Wortgleichheit ERSETZT das Fuzzy-Gate fuer den Titel (sie ist
            # strenger, aber akzent-/apostroph-tolerant: 'Déjà Vu' == 'Deja
            # Vu'; Zahlen-Tokens wie '2k26' != '2k20' sind damit ebenfalls
            # abgedeckt). Auch im exakten Mix-Zweig: ein Fuzzy-Titel >= 85
            # wertete 'Title - VIP', '(Intro)', 'Into The Light' gegen 'Into
            # The Night' oder 'Mediation' gegen 'Meditation' als vorhanden —
            # der Track flog ungeladen aus der Playlist (Audit 30.11.2026).
            # Preis: ein Tippfehler-Duplikat ('Adagio For String') wird
            # doppelt geladen — Praezision vor Recall.
            if not _same_title(pl_words, pl_free, entry.words, entry.free_words):
                continue
            t_score = fuzz.token_sort_ratio(base_clean, lib_base)
            score = (a_score + t_score) / 2
            if best is not None and score <= best[1]:
                continue
            if source == cls.SOURCE_MUSIC_DIR and usable is not None and not usable(path):
                continue
            best = (path, score, source)
        return best
