"""
SpotifySearch — sucht auf Spotify SELBST nach einer laengeren Version des
exakten Tracks (z.B. Extended Mix statt Radio Edit, oder die Extended-Variante
desselben Remixes). Laeuft als ERSTER Suchschritt im ExtendedFinder, weil
Spotify die praeziseste Quelle fuer "derselbe Mix, nur laenger" ist.

Praezision ist hier oberstes Gebot — lieber kein Treffer als ein falscher.
Ein Kandidat wird NUR akzeptiert, wenn ALLE Achsen exakt passen:
  - Artist-Korroboration: JEDER Quell-Artist (all_artists, nicht nur der
    Primary) muss unter den Kandidaten-Artists wiederzufinden sein. Beim
    Namensvergleich zaehlt ein Token-Subset NICHT als Match (der
    'MBK' ~ 'Mbk Heem'-Bug vom 2026-08-30, token_set_ratio=100 bei
    Teilmengen); erlaubt sind nur harmlose Zusatz-Tokens wie der Artikel
    ('The'). Ein Laenderkuerzel ('HU', '(UK)') zaehlt hier nur, wenn es auf
    BEIDEN Seiten gleich ist: Spotify-Namen gegen Spotify-Namen, 'dBL (UK)'
    ist ein anderes Profil als 'DBL' (Audit 04.12.2026, SP-01)
  - gleicher Basis-Titel (nach clean_base_title dieselben Woerter, die
    Reihenfolge ist egal)
  - gleiche Remix-Identitaet: Remix nur gegen Remix DESSELBEN Remixers;
    Nicht-Remix (Radio/Original) nur gegen Nicht-Remix
  - kompatibler Mix-Typ (Radio/Original -> Extended/Club ok, NIE Downgrade)
  - identische Content-Variante (kein Instrumental/Acapella-Wechsel)
  - identische Version-Flags (kein Nightcore/Sped-Up/Slowed-Wechsel)
  - identische Recording-Variante (kein Live/Acoustic/Remaster-Wechsel)
  - echt laenger (> MIN_EXTRA_SECONDS), aber nicht ueberlang
    (MAX_LEN_FACTOR / MAX_EXTRA_SECONDS)

Bekommt den bereits authentifizierten spotipy-Client vom ExtendedFinder
gereicht (kein zweiter Auth-Flow).
"""

import re

from musicautomate.shops.utils import (
    MIN_EXTRA_SECONDS,
    MAX_LEN_FACTOR, MAX_EXTRA_SECONDS, exceeds_max_len,
    artist_names_match,
    artists_corroborate,
    normalize, clean_base_title,
    search_remix_author, spotify_is_remix,
    extract_version_flags, extract_mix_type, mix_types_compatible,
    content_variant_matches, extract_recording_variants,
    numeric_tokens_match,
    same_version,
    _title_pieces, _drop_inner_connectors,
)
from musicautomate.core.i18n import t

SEARCH_LIMIT = 50  # Spotify-API Maximum pro Search-Call

# Obergrenze fuer einen Kandidaten (Audit 30.11.2026, spotify_search.py:125):
# MAX_LEN_FACTOR / MAX_EXTRA_SECONDS und die Regel exceeds_max_len stehen
# seit dem Audit 04.12.2026 (QU-05) im Kern (shops/utils.py), damit alle
# Shops dieselbe Grenze benutzen. Die Namen bleiben hier importierbar.

# Endwoerter einer Mix-Angabe (wie im Kern fuer Fassungs-Namen).
_MIX_END = frozenset({"edit", "mix", "version"})


class SpotifySearch:
    def __init__(self, sp, log=None):
        """
        Args:
            sp: authentifizierter spotipy.Spotify-Client (vom ExtendedFinder).
            log: Logging-Callback.
        """
        self._sp = sp
        self._log = log or (lambda _: None)
        # Laengster Treffer, der zwar derselbe Mix war, aber NICHT laenger als
        # das Original (Sek.). Vom ExtendedFinder nach find_upgrade ausgelesen,
        # um in der Konsole sichtbar zu machen, dass ein Treffer existierte.
        self.not_longer_len: int | None = None
        # True wenn die Spotify-Suche an einem API-/Netzfehler scheiterte. Der
        # Finder schreibt einen so fehlgeschlagenen Track NICHT in die Skip-Liste.
        self.errored: bool = False
        # Rohes Spotify-Track-Dict des zurueckgegebenen Treffers (name/artists/
        # duration_ms/album.images). Der Finder baut daraus den Eintrag fuer die
        # Playlist-Ansicht, wenn er den Extended in-place in die Playlist tauscht
        # — ohne zweiten API-Call. None ohne Treffer.
        self.best_item: dict | None = None

    def find_upgrade(self, spotify_artist, spotify_title, spotify_len, *,
                     exclude_id=None, all_artists=None):
        """Sucht eine laengere Version desselben Mixes auf Spotify.

        Args:
            all_artists: komplette Artist-Liste des Quell-Tracks (inkl.
                Features). Fehlt sie, wird nur spotify_artist korroboriert.

        Returns: (url, neue_laenge_sek, track_id) oder None. Das rohe
        Track-Dict des Treffers liegt danach in self.best_item.
        """
        self.errored = False
        self.best_item = None
        base_title = clean_base_title(spotify_title)
        if not base_title:
            return None

        src_artists = list(all_artists) if all_artists else [spotify_artist]

        # Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
        remix_author = search_remix_author(spotify_title)
        query = f"{spotify_artist} {base_title}"
        if remix_author:
            query += f" {remix_author}"

        self._log(t("Spotify Suche: {query}").format(query=query))
        items = self._search(query)
        if self.errored:
            # _search hat den Fehler schon geloggt; 'keine Suchergebnisse'
            # waere hier falsch (Audit 30.11.2026, spotify_search.py:96).
            return None
        if not items:
            self._log(t("Spotify: keine Suchergebnisse"))
            return None
        self._log(t("Spotify Treffer: {n}").format(n=len(items)))

        best = None  # (rang, len_sek, url, track_id, title)
        for it in items:
            cand_id = it.get("id")
            if not cand_id or (exclude_id and cand_id == exclude_id):
                continue
            cand_title = it.get("name") or ""
            cand_len = int((it.get("duration_ms") or 0) / 1000)
            cand_artists = [a.get("name", "") for a in (it.get("artists") or [])]

            if not self._artists_ok(src_artists, cand_artists):
                continue
            if not self._title_ok(spotify_title, cand_title):
                continue
            if not self._same_version(spotify_title, cand_title):
                self._log(t("Spotify: Version passt nicht: {title}").format(title=repr(cand_title)))
                continue
            if not (cand_len and cand_len > spotify_len + MIN_EXTRA_SECONDS):
                # Richtiger Track / derselbe Mix, aber nicht laenger -> als
                # Near-Miss merken (laengsten behalten), damit der Finder es
                # in der Konsole sichtbar machen kann.
                if cand_len and (self.not_longer_len is None or cand_len > self.not_longer_len):
                    self.not_longer_len = cand_len
                continue
            if exceeds_max_len(spotify_len, cand_len):
                self._log(t("Spotify: Kandidat zu lang: {title} ({sec}s)").format(
                    title=repr(cand_title), sec=cand_len))
                continue

            # Ein Kandidat mit ausdruecklicher Mix-Bezeichnung geht vor, unter
            # diesen gewinnt der laengste: ein bloss laengerer gleichnamiger
            # Track darf den echten Extended nicht verdraengen (Audit
            # 30.11.2026, spotify_search.py:125), eine kuerzere 'Extended
            # Radio Edit' aber auch nicht den Original/Club Mix.
            rank = (extract_mix_type(cand_title) is not None, cand_len)
            if best is None or rank > best[0]:
                url = (it.get("external_urls") or {}).get("spotify") \
                    or f"https://open.spotify.com/track/{cand_id}"
                best = (rank, cand_len, url, cand_id, cand_title)
                self.best_item = it

        if best is None:
            self._log(t("Spotify: keine laengere Version (gleicher Mix)"))
            return None
        self._log(f"Spotify Upgrade: {best[4]!r} ({best[1]}s)")
        return best[2], best[1], best[3]

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _search(self, query):
        try:
            res = self._sp.search(q=query, type="track", limit=SEARCH_LIMIT)
        except Exception as e:
            self._log(t("Spotify: Such-Exception: {err}").format(err=e))
            self.errored = True
            return []
        # Nur das Feld tracks.items als Liste lesbarer Eintraege ist eine gelesene
        # Suche. Der Spotify-Client gibt None zurueck, wenn eine Antwort mit
        # HTTP 200 kein JSON ist (Portal-, Pruef- oder Fehlerseite), und ein
        # Fehler-Objekt hat kein 'tracks': beides galt als 'keine
        # Suchergebnisse' ohne errored, der Track konnte ueber 'nichts
        # gefunden' auf die Skip-Liste kommen. Ein Eintrag, der kein Objekt
        # ist, liess find_upgrade mit einer Ausnahme abbrechen (der Finder
        # brach den Track ab, die Shops wurden nicht mehr gesucht). Wie bei
        # Beatport ('Antwort ohne lesbare Tracks'): unvollstaendig statt
        # 'nichts gefunden' (Audit 04.12.2026, Nachtrag vom
        # 05.12.2026). Dasselbe gilt fuer ein
        # Objekt, dessen Felder find_upgrade nicht lesen kann
        # (_readable_item).
        tracks = res.get("tracks") if isinstance(res, dict) else None
        items = tracks.get("items") if isinstance(tracks, dict) else None
        if not isinstance(items, list) or not all(self._readable_item(it) for it in items):
            self._log(t("Spotify: Antwort ohne lesbare Trefferliste: {data}").format(data=str(res)[:200]))
            self.errored = True
            return []
        return items

    @staticmethod
    def _readable_item(it) -> bool:
        """Traegt der Eintrag die Felder, die find_upgrade liest, in ihrer
        JSON-Form? id (nicht leerer Text), name (Text), duration_ms (Zahl
        von 0 bis unter 1e15, aus der eine Sekundenzahl wird),
        artists (Liste von Objekten mit name als Text); external_urls darf
        fehlen (der Link folgt dann aus der id), sonst ein Objekt mit
        'spotify' als https-Adresse oder ohne.

        Ein Objekt mit name als Zahl, duration_ms als Text, artists als
        Objekt oder mit None darin oder external_urls als Text liess
        find_upgrade mit einer Ausnahme abbrechen; fehlte id, name,
        duration_ms oder artists, wurde der Eintrag still uebergangen und
        die Suche galt als gelesen ('keine laengere Version').

        Der Bereich der Laenge: der JSON-Parser liefert fuer '1e400'
        unendlich, fuer 'NaN' keine Zahl und laesst eine Ganzzahl mit 400
        Stellen stehen; find_upgrade brach daran mit OverflowError bzw.
        ValueError ab (05.12.2026, NB-C-1). Der Vergleich ist
        fuer NaN falsch und fuer jede Ganzzahl exakt.

        Eine negative Laenge und ein Link, der keine https-Adresse ist,
        schickt Spotify nicht: die Laenge -300000 galt als gelesen und
        wurde im Finder ein Beinahe-Treffer mit -300 s, der Link ' ' oder
        'x' wurde die Adresse des Funds."""
        if not isinstance(it, dict):
            return False
        cand_id, dur, artists, urls = it.get("id"), it.get("duration_ms"), it.get("artists"), it.get("external_urls")
        return (
            isinstance(cand_id, str) and bool(cand_id)
            and isinstance(it.get("name"), str)
            and isinstance(dur, (int, float)) and not isinstance(dur, bool)
            and 0 <= dur < 1e15
            and isinstance(artists, list)
            and all(isinstance(a, dict) and isinstance(a.get("name"), str) for a in artists)
            and (urls is None or (isinstance(urls, dict) and SpotifySearch._readable_link(urls.get("spotify"))))
        )

    @staticmethod
    def _readable_link(link) -> bool:
        """Kein Link (None oder der leere Text; der Link folgt dann aus der
        id) oder eine https-Adresse. Ein anderer leerer Wert (0, False, [],
        {}) ist kein fehlender Link, sondern einer in anderer Form, als
        Spotify ihn schickt: 'not link' las ihn als gelesen
        (05.12.2026)."""
        return link is None or (isinstance(link, str) and (link == "" or link.startswith("https://")))

    @staticmethod
    def _artists_ok(src_artists, cand_artists):
        """Artist-Korroboration — die Subset-sichere Vergleichslogik lebt
        zentral in shops/utils.py (artists_corroborate/artist_names_match),
        damit alle Shops denselben Check nutzen.

        strict_country: Quelle und Kandidat sind hier beide Spotify-Namen;
        ein Laenderkuerzel nur auf einer Seite heisst anderes Artist-Profil.
        'DBL - Faith' (223 s) wurde sonst gegen 'Faith' von 'dBL (UK)'
        (306 s, andere ISRC) in der Playlist getauscht (Audit 04.12.2026,
        SP-01). Bewusst KEIN Artist-ID-Vergleich: 'Lampe'/'Lampé' sind zwei
        Profile desselben Acts, der richtige Fund 'For Tomorrow' ginge
        verloren."""
        return artists_corroborate(src_artists, cand_artists, strict_country=True)

    def _title_ok(self, src_title, cand_title):
        a = clean_base_title(src_title)
        b = clean_base_title(cand_title)
        # Dieselben Woerter (Reihenfolge egal) statt Fuzzy-Schwelle: mit
        # token_sort > 90 ging ab mittlerer Titellaenge jedes Zusatzwort
        # durch ('... Reloaded', '... Redux', '... Again' — Audit 30.11.2026,
        # spotify_search.py:163), wie im Library-Abgleich vom 21.09.2026.
        # Identische Zahlen-Tokens: 'mindcontroller 2k26' vs '2k20' war der
        # falsche Track (Playlist-Swap 11.10.2026). Leere Basistitel nie.
        # Satzzeichen im Wort zaehlen nicht ('Mr. Brightside' = 'Mr Brightside').
        if not numeric_tokens_match(a, b):
            return False
        words_a = self._title_words(a)
        if not words_a:
            # Titel nur aus Satzzeichen ('...'): roh vergleichen, sonst fand
            # er seinen eigenen Extended nie (Audit 30.11.2026).
            return bool(a) and a == b
        if words_a == self._title_words(b):
            return True
        # clean_base_title laesst 'long' in '(Long Version)' stehen, die
        # laengere Fassung desselben Mixes fiel so durch (Audit
        # 30.11.2026): solche Angaben beidseits weglassen. 'Album Version' und
        # Namen ('Bonus Version') bleiben stehen und damit verworfen.
        words_a = self._title_words(clean_base_title(self._without_long_version(src_title)))
        return bool(words_a) and words_a == self._title_words(
            clean_base_title(self._without_long_version(cand_title)))

    @staticmethod
    def _without_long_version(title):
        """Titel ohne Klammern/Segmente wie '(Long Version)'/'- Long Mix':
        enden auf Edit/Mix/Version und tragen sonst nur 'long' und die
        Mix-Woerter, die clean_base_title ohnehin streicht."""
        kept = []
        for kind, part in _title_pieces(title):
            toks = normalize(part).split()
            if (kind != "body" and toks and toks[-1] in _MIX_END
                    and set(clean_base_title(f"({part})").split()) - _MIX_END == {"long"}):
                continue
            kept.append(part if kind == "body" else f"({part})")
        return " ".join(kept)

    @staticmethod
    def _title_words(base_title):
        """Sortierte Woerter eines Basistitels ohne Satzzeichen und ohne
        Verbinder ('and', 'n'; '&' faellt schon in normalize): 'Night & Day'
        = 'Night and Day' = 'Night Day', auf BEIDEN Seiten gleich (Audit
        04.12.2026, KT-05). Ein einseitiges '&' -> 'and' brach 'Night Day';
        ein anderes Wort ('Rock & Roll' / 'Rock') bleibt ein anderer Titel.
        Nur Verbinder ZWISCHEN zwei Woertern fallen weg: 'And Then' ist
        nicht 'Then', 'Vitamin N' nicht 'Vitamin' (KT-05).
        Die Regel fuer 'innen' ist die des Kerns (_drop_inner_connectors):
        eine Zahl ist kein Titelwort, 'Vitamin N 2' ist nicht 'Vitamin 2'
        (Welle 2, K2-offen, 04.12.2026)."""
        words = [w for w in (re.sub(r"[\W_]+", "", tok) for tok in base_title.split()) if w]
        return sorted(_drop_inner_connectors(words))

    def _same_version(self, src_title, cand_title):
        """Der Praezisions-Kern: ist cand derselbe Mix wie src (nur evtl. laenger)?

        Seit dem Audit vom 30.11.2026 die gemeinsame Versionspruefung
        utils.same_version (Content-, Recording-, Versions- und Remix-Achse
        plus Mix-Typ, alle Zusaetze als ganze Woerter und gezaehlt). Die
        eigene Pruefung hier kannte VIP, Dub, Re-Edit, Reprise, Mashup,
        'Mixed', namenlose Remixe und Part 2 nicht: 'Sound of the
        Underground - VIP' ersetzte das Original per Swap
        (spotify_search.py:163).

        strict_country: ein Laenderkuerzel am Remixer bzw. Fassungs-Namen
        zaehlt nur beidseitig gleich, wie beim Artist (_artists_ok). Dieser
        Schritt tauscht selbst in der Playlist; 'dBL (UK) Remix' fuer
        'DBL Remix' schuetzte vorher nur der falsche Basistitel 'faith uk'
        (Audit 04.12.2026, fuenfte Welle, Paket rk)."""
        return same_version(src_title, cand_title, strict_country=True)
