"""
Beatport Search - Sucht laengere Versionen eines Spotify-Tracks auf Beatport.

Usage:
    from musicautomate.shops.beatport import BeatportSearch

    bp = BeatportSearch(log=print)
    result = bp.find_upgrade(artist, title, spotify_len_seconds)
    # -> (url, neue_laenge_sek) oder None

Architektur:
    Frueher: HTML-Scrape von www.beatport.com/de/search ueber Next.js
    build-ID. Seit 2026-05 hinter Cloudflare Bot Management — tot.
    Jetzt: offizielle api.beatport.com/v4/catalog/search mit OAuth2
    Password Grant (siehe beatport_auth.py).
"""

import re
import requests
from musicautomate.shops.utils import (
	MIN_EXTRA_SECONDS, exceeds_max_len,
	artist_names_match, artists_corroborate, split_artist_credit,
	normalize, normalize_artist_name, mmss_to_sec,
	clean_base_title, extract_remix_author, spotify_is_remix, strip_credit, search_remix_author,
	remix_status_matches, same_version,
	extract_mix_type, mix_types_compatible,
	content_variant_matches, extract_content_variants,
	numeric_tokens_match, mix_name_is_remix, compilation_markers, base_title_ratio,
	_NAMELESS_SPEC_WORDS, _version_markers, title_pieces, _VERSION_MARKER_RES,
	_remix_qualifiers, _UNKNOWN_REMIX, _remixer_country_codes, _REMASTERED_RE,
)
from musicautomate.shops.beatport_auth import BeatportAuth
from musicautomate.core.genre_rules import rule_genre
from musicautomate.core.genre_vote import is_bucket
from musicautomate.core.i18n import t


API_SEARCH_URL = "https://api.beatport.com/v4/catalog/search"
API_RELEASE_TRACKS_URL_TPL = "https://api.beatport.com/v4/catalog/releases/{release_id}/tracks/"
DEFAULT_PER_PAGE = 25
# Nur Trefferseite 1, bewusst (Entscheidung 04.12.2026, Audit):
# Im Lauf gegen den Shop (Pruefliste, 04.12.2026) lieferten 291 von 292
# Suchen eine volle Seite; 109 der 110 Funde standen in ihrer Antwort auf
# Rang 1 (81x), 2 (15x), 3 (8x), je 1x auf 4, 6, 7, 9, 10, keiner auf 11 bis
# 25; der 110. ('Hustle') kam aus der Trackliste des Release-Rueckfalls.
# Fuer die drei nachgeprueften Anfragen ohne Fund (Radical Redemption) meldete
# Beatport count 10000 ("1/400") und ein 'next'; ihre zweite Seite brachte
# je 25 neue Eintraege, keinen mit Titel und Artist des Ziels. (Eine Suche
# ohne jeden Treffer meldet count 0, '1/1', kein 'next'; count und next der
# uebrigen Suchen des Laufs sind nicht aufgezeichnet.)
# "Mehr gemeldet als geliefert" ist also kein Zeichen einer unvollstaendigen
# Suche (errored wuerde jeden Track ohne Fund von der Skip-Liste fernhalten),
# und eine Folgeseite kostete je Track ohne Fund einen Abruf ohne Gewinn.
# Release-Fallback: manche Tracks sind nur als Teil eines Releases im
# Beatport-Katalog indiziert und tauchen in type=tracks nicht auf. Wir
# klappern dann max. N artist-matchende Releases nach ihrer Trackliste ab.
RELEASE_FALLBACK_MAX = 3
# Trackliste eines Releases: Beatport liefert sie seitenweise (echte Antwort
# 04.12.2026: per_page 10, Feld 'next'). Wir bitten um 100 je Seite und holen
# hoechstens so viele Seiten, dass ein Release mit 100 Tracks auch bei 10 je
# Seite vollstaendig ist; mit RELEASE_FALLBACK_MAX Releases sind das hoechstens
# 30 Abrufe je Track. Endet die Liste danach nicht, ist sie unvollstaendig
# (Audit 04.12.2026, BP-E3).
RELEASE_TRACKS_PER_PAGE = 100
RELEASE_TRACK_PAGES_MAX = 10
# Datumsfelder, an denen ein Release-Objekt zu erkennen ist. Echte Releases
# tragen new_release_date/publish_date (release_date nur in alten Attrappen).
_RELEASE_DATE_KEYS = ("release_date", "new_release_date", "publish_date")

# Namenloses VIP am Titelende: "Song (VIP)", "Song - VIP", "Song [VIP]".
_SP_NAMELESS_VIP_RE = re.compile(r"\s*(?:[-–—]\s*|[(\[]\s*)vip\s*[)\]]?\s*$", re.IGNORECASE)

# Jahreszahl am Ende eines nackten Spotify-Titels ('Love Story 2026'), die
# Beatport als Mix-Namen fuehrt ('Love Story [2026 Mix]', BP-E8).
_SP_TRAILING_YEAR_RE = re.compile(r"^(.*\S)\s+((?:19|20)\d\d)$")
# Letztes Wort eines nackten Spotify-Titels mit Ziffer ('Kick Back 2k24',
# 'Kick Back V2'), das Beatport als ganzen Mix-Namen fuehrt ('[2K24]', '[V2]').
_SP_TRAILING_NUMBER_WORD_RE = re.compile(r"^(.*\S)\s+(\S*\d\S*)$")
# Plattengroesse im Mix-Namen ('12" Mix', '7" Edit', '12 Inch Version',
# '12-Inch Mix'): 7, 10 oder 12 mit Zoll-Zeichen (", zwei Apostrophe, U+201D,
# U+2033) oder dem Wort 'Inch'. Sie nennt den Tontraeger, keine Jahres- oder
# Versions-Fassung; ohne Zoll-Zeichen bleibt die Zahl eine Zahl ('12 Mix').
_RECORD_SIZE_RE = re.compile(
	r"(?<![\w.,])(?:7|10|12)(?:\s*(?:\"|''|\u201d|\u2033)|[\s-]*inch(?:es)?\b)",
	re.IGNORECASE)
# find_genre: Standard-Fassung am Titelende ('(Extended Mix)', '[Radio Edit]',
# ' - Original Mix'). Fuer das Genre sind sie gleichwertig.
_STANDARD_MIX_RE = re.compile(
	r"\s*(?:[(\[]\s*(?:extended|original|radio)(?:\s+(?:mix|edit|version))?\s*[)\]]"
	r"|\s[-\u2013\u2014]\s*(?:extended|original|radio)\s+(?:mix|edit|version)\s*$)",
	re.IGNORECASE)
_STANDARD_MIX_ONLY_RE = re.compile(r"(?:extended|original|radio)(?:\s+(?:mix|edit|version))?", re.IGNORECASE)
# Dasselbe innerhalb eines Remix-Namens: '(A Extended Remix)' = '(A Remix)'.
_STANDARD_IN_MIX_RE = re.compile(
	r"\b(?:extended|original|radio)\s+(?=(?:remix|rmx|mix|edit|rework|bootleg|vip)\b)"
	r"|\s*[-\u2013\u2014]\s*(?:extended|original|radio)(?:\s+(?:mix|edit|version))?\s*(?=[)\]]|$)",
	re.IGNORECASE)
# Titel-Tor (_filter_by_title): utils.base_title_ratio muss darueber liegen.
_TITLE_GATE_MIN = 90
# Trenner innerhalb eines Mix-Namens: 'Re-Rub' = 'Re Rub' (BP-E7).
_MIX_WORD_SEP_RE = re.compile(r"[\s\-\u2010\u2011\u2013\u2014]+")
# Zusammen- und getrennt geschriebenes Re Rub ('ReRub' = 'Re Rub' = 'Re-Rub'),
# wie der Kern es in same_version liest (utils: r"re\s?rub"); fuer den
# Zusatz-Abgleich im Titel-Tor.
_RE_RUB_RE = re.compile(r"(?<![a-z0-9])re\s?rub(?![a-z0-9])")

# Feature-Credit im Spotify-Titel: "(feat. Kai)", "- ft. Kai", "(with Kai)".
_SP_FEAT_RE = re.compile(
	r"(?:\b(?:featuring|feat|ft)\b\.?|[(\[]\s*with\b)\s+([^()\[\]]+)", re.IGNORECASE)

# --- Mix-Varianten-Treue -----------------------------------------------------
# Angehaengter Spotify-Mix-Descriptor am Titelende: "... - Festival Mix",
# "... (Festival Mix)", "... [Extended Mix]". Nur Descriptoren mit einem echten
# Struktur-Wort (mix/edit/version/dub als GANZES Wort) zaehlen — "Remix" (kein
# \bmix\b) faellt bewusst NICHT darunter, damit die separate Remix-Erkennung
# und der Remix-Strip unangetastet bleiben.
_SP_MIX_DESCRIPTOR_RE = re.compile(
	r"\s*[-–—(\[]\s*([^()\[\]]*\b(?:mix|edit|version|dub)\b[^()\[\]]*?)\s*[)\]]?\s*$",
	re.IGNORECASE,
)

# Struktur-/Laengen-Woerter im Mix-Namen, die KEINE eigene Variante bezeichnen.
# Was uebrig bleibt (z.B. "festival", "techno", "hardstyle") ist die Variante,
# die bei strikter Treue exakt zwischen Spotify und Beatport passen muss.
# Die namenlosen Fassungs-Woerter (Album/Video/Official/Stereo/Main) kommen
# aus der Kernliste: vorher wurde "Video Edit" hier zur Variante {"video"}
# und der Extended Mix fiel weg, "Official Version" allein im Release galt
# als fremde Variante und wurde je nach Release verschieden gewertet
# (02.12.2026). Die Fassung selbst prueft same_version.
_MIX_GENERIC_TOKENS = frozenset({
	"mix", "edit", "version", "dub", "cut",
	"extended", "original", "radio", "club", "dj", "friendly",
	"short", "single", "full",
	"instrumental", "acapella", "acappella",
}) | _NAMELESS_SPEC_WORDS

# Mitwirkende im Mix-Namen: '(with X)' / '[with X]'. Ein Credit nur, wenn X ein
# Artist des Tracks ist (Spotify oder Beatport); sonst bleibt es ein Zusatz
# ('(with Strings)', fail-closed; 02.12.2026). Ebenso ohne
# Klammer am Ende des Mix-Namens bzw. vor der schliessenden Klammer
# ('Extended Mix with X', 02.12.2026).
_WITH_CREDIT_RE = re.compile(
	r"\s*[(\[]\s*with\s+([^()\[\]]+?)\s*[)\]]|\s+with\s+([^()\[\]]+?)(?=\s*[)\]]|\s*$)", re.IGNORECASE)
# Reiner Varianten-Name, wie Beatport ihn schreibt ('Festival Extended Mix'):
# keine Klammer und kein Trenner im Mix-Namen, am Ende ein Mix-Wort.
_VARIANT_NAME_RE = re.compile(r"[^()\[\]{}|/:\u00ab\u00bb\u2013\u2014]+")


class BeatportSearch:
	"""
	Sucht auf Beatport nach einer laengeren Version eines Spotify-Tracks.

	Args:
		log: Logging-Callback (z.B. print). Wenn None, kein Output.
		auth: Optional vorhandene BeatportAuth-Instanz (fuer Tests oder
			geteilten Token-Cache zwischen mehreren Searches). Default:
			neue Instanz, die Tokens aus dem File-Cache laedt.
	"""

	def __init__(self, log=None, auth: BeatportAuth | None = None):
		self._log = log or (lambda _: None)
		self._auth = auth or BeatportAuth(log=self._log)
		# Laengster Treffer, der zwar der richtige Track war, aber NICHT laenger
		# als das Original (Sek.). Vom ExtendedFinder nach find_upgrade ausgelesen,
		# um in der Konsole sichtbar zu machen, dass ein Treffer existierte.
		self.not_longer_len: int | None = None
		# True wenn die Suche an einem Auth-/Netzfehler scheiterte (_search lieferte
		# None). Der Finder schreibt einen so fehlgeschlagenen Track NICHT in die
		# Skip-Liste, sondern versucht ihn beim naechsten Lauf erneut.
		self.errored: bool = False

	# ==============================
	# PUBLIC
	# ==============================

	def find_upgrade(self, spotify_artist: str, spotify_title: str, spotify_len: int, *, all_artists: list[str] | None = None) -> tuple[str, int] | None:
		"""
		Sucht auf Beatport nach einer laengeren Version.

		Returns:
			(url, neue_laenge_sek) wenn eine laengere Version gefunden wurde, sonst None.
		"""
		self.errored = False
		# Nur Text zaehlt als Artist: ein Nicht-Text in der Liste (None, Zahl,
		# Liste) brach die Suche mit AttributeError ab (a.strip() in
		# _spotify_act, _hidden_remix_ok); der Ausgangsstand lief durch
		# (Audit 04.12.2026, sechste Welle, Paket bt, C).
		if all_artists:
			all_artists = [a for a in all_artists if isinstance(a, str)]
		base_title = clean_base_title(spotify_title)
		if not base_title:
			# Titel besteht nur aus Mix-Woertern ("Extended Mix") — leerer
			# Basistitel wuerde in _filter_by_title gegen andere leere Basen
			# mit token_sort_ratio 100 matchen (Audit 2026-08-31). Analog
			# zu SpotifySearch: gar nicht erst suchen.
			return None
		# Suchanfrage mit dem Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
		remix_author = search_remix_author(spotify_title)

		if remix_author:
			query = f"{spotify_artist} {base_title} {remix_author}"
		else:
			query = f"{spotify_artist} {base_title}"

		self._log(t("Beatport Suche: {query}").format(query=query))

		results = self._search(query)
		if results is None:
			# Auth fehlt oder Endpoint nicht erreichbar — schon geloggt.
			self.errored = True
			return None
		self._log(f"Beatport JSON Tracks: {len(results)}")

		artist_matches = self._filter_by_artist(results, spotify_artist, all_artists)
		exact_title = self._filter_by_title(artist_matches, spotify_title)

		# Fallback: Wenn kein Titel-Match, nochmal mit Titel zuerst + Nachname suchen
		if not exact_title:
			# Leerer/Whitespace-Artist (Local-File / kaputtes Playlist-Item) -> []
			# statt IndexError aus split()[-1]; fallback_query faellt dann auf den
			# Titel allein zurueck.
			# Ein Wort aus einem Zeichen ('Loic D', 't e s t p r e s s') ist
			# kein Suchwort: dann das letzte laengere Wort des Artists, sonst
			# gar keines (Audit 04.12.2026, BP-E4: 'gemini s',
			# 'combination D').
			parts = [p for p in spotify_artist.split() if len(re.sub(r"\W", "", p)) > 1]
			artist_last = parts[-1] if parts else ""
			fallback_query = " ".join(x for x in (base_title, artist_last, remix_author) if x)
			self._log(t("Beatport Fallback-Suche: {query}").format(query=fallback_query))
			fallback_results = self._search(fallback_query)
			if fallback_results is None:
				self.errored = True
				return None
			self._log(f"Beatport Fallback JSON Tracks: {len(fallback_results)}")
			fallback_matches = self._filter_by_artist(fallback_results, spotify_artist, all_artists)
			exact_title = self._filter_by_title(fallback_matches, spotify_title)

		# Release-Fallback: Tracks die nur Teil eines Releases (Album/EP/
		# Compilation) sind, tauchen in type=tracks oft nicht auf — auf
		# der Beatport-Webseite erscheinen sie dann nur unter "Alben".
		# Wir suchen daher nach Releases mit passendem Artist und holen
		# die Tracklisten der ersten paar Treffer.
		if not exact_title:
			self._log(t("Beatport Release-Fallback-Suche: {query}").format(query=query))
			releases = self._search_releases(query)
			if releases is None:
				self.errored = True
				return None
			self._log(f"Beatport JSON Releases: {len(releases)}")
			release_matches = self._filter_releases_by_artist(releases, spotify_artist, all_artists)
			release_matches = release_matches[:RELEASE_FALLBACK_MAX]
			self._log(t("Beatport Releases nach Artist-Filter (cap {cap}): {n}").format(
				cap=RELEASE_FALLBACK_MAX, n=len(release_matches)))
			release_tracks = []
			for rel in release_matches:
				rid = rel.get("release_id") or rel.get("id")
				if not rid:
					continue
				rel_name = rel.get("name") or rel.get("title") or "?"
				self._log(f"BP Release-Tracks fetch: {rel_name} ({rid})")
				tracks = self._fetch_release_tracks(rid)
				if tracks is None:
					# Netz-/Auth-Fehler (laut Docstring) — NICHT wie ein
					# leeres Release behandeln, sonst gilt die Suche als
					# vollstaendig und der Track landet in der Skip-Liste.
					self.errored = True
					continue
				if tracks:
					release_tracks.extend(tracks)
			if release_tracks:
				rel_artist_matches = self._filter_by_artist(release_tracks, spotify_artist, all_artists)
				exact_title = self._filter_by_title(rel_artist_matches, spotify_title)

		if not exact_title:
			self._log(t("Beatport: kein exakter Titel"))
			return None

		# Andere Zusammenarbeit / Namensvetter mit Laenderkuerzel (BP-E1/BP-E2):
		# nur mit einem Anker in derselben Antwort, sonst wie bisher.
		exact_title = self._drop_other_acts(exact_title, spotify_title, spotify_artist, all_artists)
		if not exact_title:
			self._log(t("Beatport: kein Upgrade"))
			return None

		# Hidden-Remix-Erkennung: Spotify zeigt manchmal einen Remixer als
		# "extra Artist" ohne "Remix" im Titel. Wir bevorzugen dann einen
		# BP-Remix-Kandidaten, dessen Mix-Name einen der non-primary Artists
		# enthaelt. Reicht das nicht aus, faellt es auf die normale mix_ok-
		# Pruefung zurueck (frueher: hartes Reject bei "extra Artists auf
		# Spotify, BP nicht-Remix" — das hat fast jede normale Collab killed,
		# weil Beatports Artist-Listen oft kuerzer sind als Spotifys).
		non_primary = all_artists[1:] if all_artists and len(all_artists) > 1 else []
		# Ein Co-Artist, den der Titel als Feature-Gast nennt ('feat. Kai'), ist
		# kein stiller Remixer (Audit 30.11.2026).
		non_primary = self._drop_featured(spotify_title, non_primary)
		sp_descriptor = self._spotify_mix_descriptor(spotify_title)
		# Ein ausdruecklicher Mix-Descriptor (Extended/Original/Radio Edit)
		# widerlegt den Verdacht: Spotify zeigt dann die Fassung selbst an,
		# der Co-Artist ist kein stiller Remixer (Audit 30.11.2026, Nachtrag 1).
		# Ein namenloses VIP ('Song (VIP)') ist ebenso die Fassung selbst
		# (Audit 30.11.2026).
		hidden_remix = (bool(non_primary) and not spotify_is_remix(spotify_title)
						and not sp_descriptor and extract_mix_type(spotify_title) is None
						and not self._is_nameless_vip(self._drop_own_vip_author(spotify_title, spotify_artist)))

		# Bei hidden_remix-Verdacht: Kandidaten umsortieren, sodass BP-Remixe
		# mit passendem Mix-Author zuerst kommen. So fischen wir den echten
		# Hidden-Remix raus, bevor wir auf den BP-Original-Mix fallen.
		ordered_candidates = self._order_candidates(
			exact_title, spotify_title, non_primary, hidden_remix, spotify_artist)

		# Strikte Mix-Varianten-Treue: Spotify und Beatport muessen dieselbe
		# Variante tragen ("Festival Mix" -> NUR "Festival Extended Mix"), auch
		# die leere: Was clean_base_title von den Zusaetzen uebrig laesst, ist
		# die Variante (_variant_words). Vorher galt die Sperre nur bei einer
		# Spotify-Variante; seit 'Video Edit' keine mehr hat, ging 'Extended Mix -
		# Uptempo' durch (02.12.2026).
		# Der eigene VIP-Autor ('Artist X VIP Mix') ist keine Variante.
		sp_names = [spotify_artist] + list(all_artists or [])
		sp_variant = self._variant_words(spotify_title, spotify_artist, sp_names)
		# Eine fremde Variante (Festival/Techno ... Extended Mix) nur dann als
		# Ersatz zulassen, wenn der Spotify-Titel nackt ist UND Beatport keine
		# Standard-Version fuehrt (Audit 30.11.2026). Gibt es
		# die Standard-Version oder traegt Spotify Extended/Original/Radio Edit
		# ausdruecklich, meint der Spotify-Track die Standard-Version.
		# Den Descriptor ohne Credit lesen: 'Kick Back - Video Edit (feat. X)'
		# galt sonst als nackter Titel und nahm jede fremde Variante. Und nur
		# ohne eigene Spotify-Variante: sonst strich _mix_ok die Variante, die
		# beide Seiten teilen ('(Uptempo)' -> 'Uptempo';
		# 02.12.2026).
		variant_free = (not sp_variant and not self._spotify_mix_descriptor(strip_credit(spotify_title))
						and extract_mix_type(spotify_title) is None
						and not any(self._is_standard_mix(it.get("mix_name") or "") for it in exact_title))

		for it in ordered_candidates:
			bp_title = it.get("track_name") or it.get("name") or ""
			bp_mix = it.get("mix_name") or ""
			bp_len = self._extract_length_seconds(it)
			self._log(f"BP Candidate: {bp_title} - {bp_mix} - {bp_len}s")
			# 'Love Story 2026' gegen 'Love Story [2026 Mix]': die Jahreszahl
			# ist dort die Mix-Angabe (BP-E8); sonst bleibt der Titel.
			sp_title = self._year_as_mix(spotify_title, bp_mix, bp_title)
			sp_variant_c = sp_variant if sp_title == spotify_title else self._variant_words(
				sp_title, spotify_artist, sp_names)

			# Instrumental/Acapella sind eigenstaendige Versionen — nie als
			# Ersatz fuer einen Vocal-Track akzeptieren (und umgekehrt). Beide
			# BP-Felder pruefen, da der Marker mal im Track-, mal im Mix-Namen
			# steht (hier: Slug "bring-it-back" + mix_name "Instrumental").
			bp_variant_text = f"{bp_title} {bp_mix}"
			if not content_variant_matches(sp_title, bp_variant_text):
				self._log(
					t("BP: Instrumental/Acapella passt nicht (sp={sp} bp={bp})").format(
						sp=extract_content_variants(sp_title) or '-',
						bp=extract_content_variants(bp_variant_text) or '-')
				)
				continue

			# Strikte Varianten-Treue (s.o.): eine fremde Variante (plain Extended,
			# Techno, ...) ist KEIN gueltiger Ersatz fuer eine spezielle Spotify-
			# Variante — nur exakt dieselbe (Festival Mix -> Festival Extended Mix).
			bp_name = self._bp_name_without_mix(bp_title, bp_mix)
			bp_names = sp_names + [a.get("artist_name") or a.get("name") or "" for a in (it.get("artists") or [])]
			bp_full = f"{bp_name} ({bp_mix})" if bp_mix else bp_name
			bp_variant = self._variant_words(bp_full, spotify_artist, bp_names)
			# Dieselben Woerter, nur anders verteilt ('Kick Back (Uptempo)' gegen
			# 'Kick Back Uptempo' + 'Extended Mix'), sind dieselbe Variante
			# (02.12.2026). Einzige Ausnahme sonst:
			# variant_free (siehe oben), nur fuer einen reinen Varianten-Namen; was
			# _mix_ok dort zulaesst, entscheidet es.
			if (bp_variant != sp_variant_c
					and self._variant_words(bp_full, spotify_artist, bp_names, whole=True)
					!= self._variant_words(sp_title, spotify_artist, sp_names, whole=True)
					and not (variant_free and self._is_variant_name(bp_mix))):
				self._log(
					t("BP: Variante passt nicht (sp={sp} bp={bp}) -> kein Ersatz").format(
						sp=set(sp_variant_c) or '-', bp=set(bp_variant) or '-')
				)
				continue

			# Remix im Tracknamen ('Face Down (Ass Up) [Restricted & Revoxx
			# Rework]' + 'Extended Mix') ist ebenso ein Remix (BP-E6).
			bp_is_remix = mix_name_is_remix(bp_mix) or bool(self._remix_in_name(bp_name))

			if hidden_remix and bp_is_remix:
				# BP ist Remix — nur akzeptieren wenn der Remix-Author einem
				# Spotify-non-primary entspricht (sonst ist es ein FREMDER
				# Remix, nicht der "stille" auf Spotify).
				if not self._hidden_remix_ok(spotify_title, bp_name, bp_mix, non_primary, spotify_artist):
					self._log(t("BP: Remix-Author '{mix}' passt nicht zu Spotify Artists").format(mix=bp_mix))
					continue
			else:
				# Standardpfad (kein hidden_remix ODER BP ist nicht-Remix).
				# Wichtig: Beatport listet bei Collabs oft weniger Artists
				# als Spotify — daraus laesst sich NICHT zuverlaessig auf
				# einen Hidden Remix schliessen. Wir vertrauen Title + Primary
				# Artist + Mix-Type-Check und ueberlassen die Auswahl zwischen
				# Remix und Non-Remix dem ordered_candidates-Vorrang oben.
				# Mit Jahreszahl als Mix traegt Spotify selbst eine Fassung: keine
				# fremde Variante zulassen (die Jahreszahl ist die Fassung).
				if not self._mix_ok(sp_title, self._drop_with_credit(bp_mix, bp_names).strip(),
									bp_name, spotify_artist, variant_free and sp_title == spotify_title):
					self._log(t("BP: Mix passt nicht zu Spotify"))
					continue

			if not bp_len:
				# Richtiger Track, aber keine lesbare Laenge (Feld fehlt/null):
				# unvollstaendig wie bei Hardtunes und Bandcamp, nicht "nicht
				# laenger" -> sonst Skip-Liste (Audit 04.12.2026, QU-06).
				self._log(t("BP: Länge nicht lesbar, Suche unvollständig"))
				self.errored = True
				continue

			if not (bp_len and bp_len > spotify_len + MIN_EXTRA_SECONDS):
				self._log(t("BP: Richtiger Track aber nicht länger -> kein Ersatz"))
				if bp_len and (self.not_longer_len is None or bp_len > self.not_longer_len):
					self.not_longer_len = bp_len
				continue

			# Obergrenze wie im Spotify-Schritt (utils.exceeds_max_len): ein
			# gleichnamiger 45-Minuten-Eintrag ist keine Fassung (QU-05).
			if exceeds_max_len(spotify_len, bp_len):
				self._log(t("BP: Kandidat zu lang ({sec}s) -> kein Ersatz").format(sec=bp_len))
				continue

			tid = it.get("track_id") or it.get("id")
			if not tid:
				continue

			slug = normalize(bp_title).replace(" ", "-")
			url = f"https://www.beatport.com/track/{slug}/{tid}"
			self._log(f"Beatport Upgrade: {url}")
			# Vorbestellung (API-Feld pre_order): bleibt ein Fund, aber das Log
			# sagt es (04.12.2026: einzelne Funde erschienen erst
			# eine Woche spaeter).
			if it.get("pre_order") is True:
				# new_release_date hat Vorrang; ist es kein Text, nennt publish_date
				# das Datum (04.12.2026).
				day = next((d.strip() for d in (it.get("new_release_date"), it.get("publish_date"))
							if isinstance(d, str) and d.strip()), None)
				if day:
					self._log(t("BP: Vorbestellung – erscheint am {day}").format(day=day))
				else:
					self._log(t("BP: Vorbestellung – noch nicht erschienen"))
			return url, bp_len

		self._log(t("Beatport: kein Upgrade"))
		return None

	def find_genre(self, artist: str, title: str) -> str | None:
		"""Beatport-Genre eines Tracks (Rohwert): das Sub-Genre, wenn eine
		Genre-Regel es kennt und das Genre nicht der Sammelwert ist, sonst das
		Genre. None ohne passenden Eintrag;
		self.errored bei Auth- oder Netzfehler (dann gilt die Quelle fuer
		diesen Track als nicht beantwortet).

		Dieselbe Suche und dieselben Pruefungen wie find_upgrade (Artist, Titel,
		Remixer, Variante), aber ohne Laengenbedingung und ohne Release-
		Rueckfall: hoechstens zwei Suchanfragen. Extended, Original und Radio
		Edit desselben Tracks sind gleichwertig; ein Remix hat sein eigenes
		Genre und zaehlt nur mit demselben Remixer."""
		self.errored = False
		artist = artist if isinstance(artist, str) else ""
		title = title if isinstance(title, str) else ""
		base_title = clean_base_title(title)
		if not base_title or not artist.strip():
			return None
		# Fassungs-Angabe weg: fuer das Genre ist jede Standard-Fassung recht,
		# find_upgrade liesse nur die laengere zu.
		sp_title = _STANDARD_MIX_RE.sub("", title).strip() or title
		# Der Artist-Tag nennt alle Artists ('A, B & C'); gesucht wird wie im
		# Finder mit dem ersten, verglichen gegen alle.
		credits = split_artist_credit(artist) or [artist.strip()]
		primary = credits[0]
		all_artists = credits if len(credits) > 1 else None
		remix_author = search_remix_author(title)
		query = " ".join(x for x in (primary, base_title, remix_author) if x)
		self._log(t("Beatport Genre-Suche: {query}").format(query=query))
		results = self._search(query)
		if results is None:
			self.errored = True
			return None
		matches = self._genre_matches(results, sp_title, primary, all_artists)
		if not matches:
			parts = [p for p in primary.split() if len(re.sub(r"\W", "", p)) > 1]
			fallback_query = " ".join(x for x in (base_title, parts[-1] if parts else "", remix_author) if x)
			results = self._search(fallback_query)
			if results is None:
				self.errored = True
				return None
			matches = self._genre_matches(results, sp_title, primary, all_artists)
		if not matches:
			self._log(t("Beatport Genre: kein passender Track"))
			return None

		sp_names = [primary] + list(all_artists or [])
		sp_variant = self._variant_words(sp_title, primary, sp_names)
		variant_free = (not sp_variant and not self._spotify_mix_descriptor(strip_credit(sp_title))
						and extract_mix_type(sp_title) is None
						and not any(self._is_standard_mix(it.get("mix_name") or "") for it in matches))
		for it in matches:
			bp_title = it.get("track_name") or it.get("name") or ""
			bp_mix = it.get("mix_name") or ""
			if not content_variant_matches(sp_title, f"{bp_title} {bp_mix}"):
				continue
			bp_name = self._bp_name_without_mix(bp_title, bp_mix)
			bp_names = sp_names + [a.get("artist_name") or a.get("name") or "" for a in (it.get("artists") or [])]
			bp_full = f"{bp_name} ({bp_mix})" if bp_mix else bp_name
			if (self._variant_words(bp_full, primary, bp_names) != sp_variant
					and self._variant_words(bp_full, primary, bp_names, whole=True)
					!= self._variant_words(sp_title, primary, sp_names, whole=True)
					and not (variant_free and self._is_variant_name(bp_mix))):
				continue
			# Die kuerzere Fassung nennt dasselbe Genre: die Mix-Art des
			# Beatport-Eintrags zaehlt nur, wenn sie keine Standard-Fassung ist.
			bp_mix_cmp = self._drop_with_credit(bp_mix, bp_names).strip()
			if _STANDARD_MIX_ONLY_RE.fullmatch(bp_mix_cmp):
				bp_mix_cmp = ""
			if not self._mix_ok(_STANDARD_IN_MIX_RE.sub("", sp_title), _STANDARD_IN_MIX_RE.sub("", bp_mix_cmp).strip(),
								bp_name, primary, variant_free):
				continue
			genre = self._genre_name(it.get("genre"))
			sub = self._genre_name(it.get("sub_genre"))
			# Der Sammelwert 'Hard Dance / Hardcore / Neo Rave' bleibt stehen, auch
			# mit Sub-Genre: die Abstimmung behandelt ihn eigens (Messung
			# 15.12.2026: so 50 Antworten / 45 richtig, Sub-Genre zuerst 50 / 44).
			if sub and rule_genre(sub) and not is_bucket(genre):
				raw = sub
			else:
				raw = genre or sub
			if not raw:
				self._log(t("Beatport Genre: Track ohne Genre-Angabe"))
				return None
			self._log(t("Beatport Genre: {genre}").format(genre=raw))
			return raw
		self._log(t("Beatport Genre: kein passender Track"))
		return None

	def _genre_matches(self, results, sp_title, primary, all_artists) -> list:
		"""Artist- und Titelfilter des Finders, aber ohne Logzeile je verworfenem
		Treffer: ein Genre-Lauf fragt fuer viele Tracks, 16 Tracks ergaben sonst
		425 Zeilen (15.12.2026), und 'kein Ersatz' passt hier nicht."""
		log, self._log = self._log, lambda _msg: None
		try:
			found = self._filter_by_title(self._filter_by_artist(results, primary, all_artists), sp_title)
			return self._drop_other_acts(found, sp_title, primary, all_artists)
		finally:
			self._log = log

	@staticmethod
	def _genre_name(value) -> str | None:
		if isinstance(value, dict):
			value = value.get("name")
		return value.strip() if isinstance(value, str) and value.strip() else None

	# ==============================
	# PRIVATE
	# ==============================

	def _hidden_remix_ok(self, spotify_title: str, bp_name: str, bp_mix: str,
						 artists: list[str], primary_artist: str = "") -> bool:
		"""Ist der Beatport-Remix der "stille" Remix eines Spotify-Co-Artists?

		Frueher Teilstring-Suche des Artists im Mix-Namen: 'Kai' passte zu
		'Kaiser Remix', 'Ian' zu 'Brian Remix' (Audit 30.11.2026),
		und 'Kai VIP' ging ohne Mix-Pruefung durch (Nachtrag 2). Jetzt wird der
		Spotify-Titel so geprueft, als truege er '(<Co-Artist> Remix)': ganzer
		Remixer-Name, gleiche Remix-Art und gleiche Fassung (_mix_ok). Mehrere
		Remixer ('A & B Remix') laufen ueber alle Co-Artists zusammen."""
		credits = [a for a in artists if a and a.strip()]
		if len(credits) > 1:
			credits.append(" & ".join(credits))
		return any(
			self._mix_ok(f"{spotify_title} ({credit} Remix)", bp_mix, bp_name, primary_artist)
			for credit in credits
		)

	@staticmethod
	def _drop_featured(spotify_title: str, artists: list) -> list:
		"""Streicht die Artists, die der Spotify-Titel als Feature-Gast nennt."""
		featured = [
			name
			for part in _SP_FEAT_RE.findall(spotify_title or "")
			for seg in re.split(r"\s+[-–—]\s+", part)
			for name in split_artist_credit(seg.strip())
		]
		if not featured:
			return artists
		return [a for a in artists if not any(artist_names_match(a, f) for f in featured)]

	@staticmethod
	def _bp_name_without_mix(bp_title: str, bp_mix: str) -> str:
		"""Alter Scrape-Pfad lieferte "Track (Mix Name)" als einzelnen Titel;
		falls noch so vorhanden, das Suffix entfernen."""
		if not bp_mix:
			return bp_title
		return re.sub(r"\s*\(" + re.escape(bp_mix) + r"\)\s*$", "", bp_title, flags=re.IGNORECASE)

	@staticmethod
	def _name_ends_with_mix_number(bp_name: str, bp_mix: str) -> bool:
		"""Traegt der Mix-Name genau EIN Wort mit Ziffer, das Beatport auch
		als letztes Wort des Namens fuehrt ('Kick Back 2024' [2024], 'CHAMP
		2K26' [2K26], 'Kick Back 2024' [2024 Extended Mix]), und sonst nur
		allgemeine Mix-Woerter? Dann gehoert die Zahl zum Titel selbst: der
		Spotify-Titel mit derselben Zahl am Ende bleibt, wie er ist
		(_year_as_mix), und die Zahl sperrt den Mix nicht (_mix_ok). Ohne das
		fand Spotify 'Kick Back 2024' diesen Eintrag nach der neunten Welle
		nicht mehr; mit weiteren Mix-Woertern
		('[2024 Mix]', '[Extended Mix 2024]') schon seit der sechsten Welle
		nicht (Nachtrag, 05.12.2026). Die Klammerform
		('CHAMP (2K26)' [2K26]) streicht vorher _bp_name_without_mix.

		Neben Mix-Woertern muss die Zahl vorn stehen oder eine Jahreszahl
		sein: hinter einem Mix-Wort zaehlt eine andere Zahl die Fassung
		('Kick Back Pt. 2' [Version 2 Mix], 'Kick Back 2' [Mix 2]) und
		wiederholt nicht den Titel."""
		toks = normalize(bp_mix or "").split()
		numbers = [w for w in toks if any(c.isdigit() for c in w)]
		if len(numbers) != 1 or any(w not in _MIX_GENERIC_TOKENS for w in toks if w != numbers[0]):
			return False
		if toks[0] != numbers[0] and not re.fullmatch(r"(?:19|20)\d\d", numbers[0]):
			return False
		words = normalize(bp_name or "").split()
		return bool(words) and words[-1] == numbers[0]

	@staticmethod
	def _plural_variant(a: str, b: str) -> bool:
		"""Weichen zwei Basistitel nur in einem Wort ab, das auf der einen Seite
		ein angehaengtes 's'/'r' traegt ('warrior'/'warriors', 'believe'/
		'believer')? Das sind verschiedene Lieder, keine Schreibvarianten
		(Audit 30.11.2026)."""
		# Abgetrenntes Possessiv-'s' wieder anhaengen: "Let's Go" ergibt 'let s go',
		# 'Lets Go' 'lets go'; das ist dieselbe Schreibung (Audit
		# 30.11.2026).
		a, b = (re.sub(r"(\w) s\b", r"\1s", x) for x in (a, b))
		wa, wb = set(a.split()), set(b.split())
		only_a, only_b = wa - wb, wb - wa
		return any(
			x + c == y or y + c == x
			for x in only_a for y in only_b for c in ("s", "r")
		)

	def _filter_by_title(self, candidates: list, spotify_title: str) -> list:
		matches = []
		for it in candidates:
			bp_title = it.get("track_name") or it.get("name") or ""
			bp_mix = it.get("mix_name") or ""

			# Spotify-Seite: bp_mix wird vom Titel abgeschnitten falls er als
			# Suffix vorkommt ("Void Pressure - Destroy Mode Mix" -> "Void Pressure",
			# wenn bp_mix = "Destroy Mode Mix"). Ohne diesen Strip schlaegt der
			# Fuzz-Vergleich gegen das nackte API-track_name fehl, weil die
			# offizielle API mix_name als separates Feld liefert.
			# Erst den Mix-Descriptor generisch abschneiden (Festival/Techno/... ->
			# reiner Song), dann als Fallback den bp-mix-spezifischen Strip (fuer
			# Remix-Suffixe, die der generische Strip bewusst nicht anfasst). So
			# bestehen same-song-Kandidaten JEDER Variante den Fuzz-Vergleich; die
			# Varianten-Treue wird separat in der Kandidatenschleife geprueft.
			sp_for_compare = self._strip_bp_mix_from_spotify(
				self._strip_spotify_mix_suffix(self._year_as_mix(spotify_title, bp_mix, bp_title)), bp_mix
			)
			# Ein namenloses '(VIP)' / '- VIP' am Ende laesst clean_base_title
			# stehen ('song vip'); gegen einen Beatport-VIP ist es nur die
			# Fassung, die _mix_ok prueft (Audit 30.11.2026).
			if re.search(r"\bvip\b", bp_mix, re.IGNORECASE):
				sp_for_compare = _SP_NAMELESS_VIP_RE.sub("", sp_for_compare).strip() or sp_for_compare
			sp_for_compare, sp_dropped = self._strip_additions_in_mix(sp_for_compare, bp_mix)
			sp_base = clean_base_title(sp_for_compare)
			# Derselbe Zusatz faellt auch im Beatport-Namen weg ("Lookin' Good
			# (Re Rub)" [Re Rub Extended Mix]), aber nur der, den Spotify selbst
			# traegt: sonst scheiterte der Kandidat am Titel statt an der Fassung.
			bp_name = self._bp_name_without_mix(bp_title, bp_mix)
			if sp_dropped:
				bp_name = self._strip_additions_in_mix(bp_name, bp_mix, only=sp_dropped)[0]
			bp_base = clean_base_title(bp_name)

			self._log(f"spotify base: {sp_base} beatport base: {bp_base}")
			# Leer-Guard: zwei leere Basen scoren token_sort_ratio 100.
			if not sp_base or not bp_base:
				continue
			# Zahlen-Tokens muessen identisch sein ('2k26' != '2k20',
			# s. utils.numeric_tokens_match) — Fuzzy allein laesst das durch.
			# Wort fuer Wort wie die anderen Shops (utils.base_title_ratio):
			# das rohe token_sort_ratio liess ein anderes Wort durch ('Into The
			# Night' / 'Into The Light' 92,9) und verwarf dieselben Woerter in
			# anderer Schreibung ('Raise & Revolt' / 'Raise And Revolt',
			# 'Hard Style Nation' / 'Hardstyle Nation'; Audit 04.12.2026,
			# sechste Welle, Paket bt).
			# _plural_variant ist daneben nicht tot: der Kern setzt ein
			# abgetrenntes 'r' mit dem Wort davor zusammen und behaelt die rohe
			# Zahl ("Still Alive'r" / 'Still Aliver' 96,0 > 90); nur
			# _plural_variant ('alive' + 'r' = 'aliver') haelt das Paar auf
			# (siebte Welle, Paket w7kz: in der Beatport-Aufzeichnung
			# kein solches Paar; jede echte Mehrzahl lehnt schon der Kern ab).
			if (base_title_ratio(sp_base, bp_base) > _TITLE_GATE_MIN
					and numeric_tokens_match(sp_base, bp_base)
					and not self._plural_variant(sp_base, bp_base)):
				matches.append(it)
		return matches

	@staticmethod
	def _strip_bp_mix_from_spotify(spotify_title: str, bp_mix: str) -> str:
		"""Entfernt das Beatport-Mix-Name-Suffix aus dem Spotify-Titel falls vorhanden.

		Spotify haengt die Mix-Variante mit verschiedenen Trennern an:
		  "Void Pressure - Destroy Mode Mix"
		  "Void Pressure (Destroy Mode Mix)"
		  "Void Pressure [Destroy Mode Mix]"
		"""
		if not bp_mix or not spotify_title:
			return spotify_title
		# Bindestrich und Leerzeichen zwischen den Mix-Woertern gleich: Beatport
		# 'Re-Rub' gegen Spotify '(Re Rub)' (Audit 04.12.2026, BP-E7 = QU-07).
		words = [w for w in _MIX_WORD_SEP_RE.split(bp_mix.strip()) if w]
		if not words:
			return spotify_title
		mix_re = _MIX_WORD_SEP_RE.pattern.join(re.escape(w) for w in words)
		for pattern in (
			rf"\s*[-–—]\s*{mix_re}\s*$",
			rf"\s*\({mix_re}\)\s*$",
			rf"\s*\[{mix_re}\]\s*$",
		):
			stripped = re.sub(pattern, "", spotify_title, flags=re.IGNORECASE)
			if stripped != spotify_title:
				return stripped
		return spotify_title

	@staticmethod
	def _strip_additions_in_mix(spotify_title: str, bp_mix: str,
								only: set | None = None) -> tuple[str, set]:
		"""Streicht fuer den Titelvergleich jeden Zusatz des Spotify-Titels
		(Klammer oder Stueck hinter ' - ', nie den Haupttitel), dessen Woerter
		ohne die allgemeinen Mix-Woerter alle im Beatport-Mix-Namen stehen:
		'Paranoia - Remaster' gegen [Remastered Extended Mix], "Lookin' Good
		(Re Rub)" gegen [Extended Re Rub] / [Re Rub (Extended)]. Vorher fiel nur
		ein Zusatz weg, der GENAU dem ganzen Mix-Namen entsprach
		(_strip_bp_mix_from_spotify; Audit 04.12.2026, QU-07, Rest). Ob es
		dieselbe und eine laengere Fassung ist, entscheiden danach _mix_ok /
		same_version und die Laenge. 'Remastered' = 'Remaster' und 'ReRub' =
		're rub' wie im Kern.

		only: nur Zusaetze mit genau einer dieser Wortmengen fallen weg (fuer
		den Beatport-Namen: nur, was Spotify selbst als Zusatz traegt).
		Rueckgabe: (Titel, Wortmengen der gestrichenen Zusaetze)."""
		if not spotify_title or not bp_mix:
			return spotify_title, set()

		def _words(text):
			return _RE_RUB_RE.sub("rerub", _REMASTERED_RE.sub("remaster", normalize(text))).split()

		mix_words = set(_words(bp_mix))
		pieces = title_pieces(spotify_title)
		if len(pieces) < 2 or pieces[0][0] != "body":
			return spotify_title, set()
		kept, dropped = [pieces[0][1]], set()
		for kind, part in pieces[1:]:
			words = frozenset(w for w in _words(part) if w not in _MIX_GENERIC_TOKENS)
			if words and words <= mix_words and (only is None or words in only):
				dropped.add(words)
				continue
			kept.append(f"({part})" if kind == "bracket" else f"- {part}")
		return (" ".join(kept) if dropped else spotify_title), dropped

	@staticmethod
	def _strip_spotify_mix_suffix(spotify_title: str) -> str:
		"""Schneidet einen angehaengten Mix-Descriptor generisch vom Spotify-Titel
		ab ("Take Me to the Rave - Festival Mix" -> "Take Me to the Rave"), damit
		der reine Song-Titel fuer den Fuzz-Vergleich uebrig bleibt und same-song-
		Kandidaten JEDER Variante durchkommen. Remix-Suffixe fasst der Regex
		bewusst nicht an (die bleiben der Remix-Logik ueberlassen)."""
		if not spotify_title:
			return spotify_title
		stripped = _SP_MIX_DESCRIPTOR_RE.sub("", spotify_title).strip()
		return stripped or spotify_title

	@staticmethod
	def _spotify_mix_descriptor(spotify_title: str) -> str:
		"""Extrahiert den angehaengten Mix-Descriptor ("Festival Mix"). Leer, wenn
		keiner erkennbar ist (nackter Titel / reiner Remix)."""
		if not spotify_title:
			return ""
		m = _SP_MIX_DESCRIPTOR_RE.search(spotify_title)
		return m.group(1).strip() if m else ""

	@staticmethod
	def _mix_variant_tokens(descriptor: str) -> frozenset:
		"""Varianten-Tokens eines Mix-Namens = normalisierte Woerter ohne die
		generischen Struktur-/Laengen-Begriffe. 'Festival Mix' -> {'festival'},
		'Festival Extended Mix' -> {'festival'}, 'Extended Mix' -> leere Menge."""
		return frozenset(
			w for w in normalize(descriptor or "").split()
			if w not in _MIX_GENERIC_TOKENS
		)

	@staticmethod
	def _drop_with_credit(title: str, names) -> str:
		"""'with X' (in eigener Klammer oder am Ende des Mix-Namens) weg, wenn
		jeder Name in X ein Artist des Tracks ist; sonst bleibt es stehen."""
		def _credit(m):
			guests = split_artist_credit(m.group(1) or m.group(2))
			known = guests and all(any(n and artist_names_match(g, n) for n in names) for g in guests)
			return "" if known else m.group(0)
		return _WITH_CREDIT_RE.sub(_credit, title or "")

	@classmethod
	def _variant_words(cls, title: str, primary_artist: str, names, whole: bool = False) -> frozenset:
		"""Variante eines Titels ('Kick Back - Extended Mix - Uptempo' ->
		{'uptempo'}): die Woerter, die clean_base_title von den Zusaetzen (nicht
		dem Haupttitel) stehen laesst — ohne allgemeine Mix-Woerter
		(_MIX_GENERIC_TOKENS, auch die namenlosen der Kernliste), ohne Credit
		('feat. X', '(with X)' eines Beteiligten), ohne Remixer und ohne
		Fassungs-Zusaetze, die same_version selbst vergleicht (VIP, Live ...).
		Klammer, Trenner oder kein Trenner ist egal (02.12.2026).
		whole=True: der Haupttitel zaehlt mit (fuer den Vergleich 'dieselben
		Woerter, nur anders verteilt')."""
		title = cls._drop_with_credit(cls._drop_own_vip_author(title or "", primary_artist), names)
		body = "" if whole else next((part for kind, part in title_pieces(title) if kind == "body"), "")
		# 'Re Rub' / 'Re-Rub' als ein Wort wie 'ReRub': dann ist es der
		# Fassungs-Zusatz, den same_version vergleicht, auf beiden Seiten gleich
		# (vorher 're' + 'rub' gegen keinen Zusatz).
		words = (set(_RE_RUB_RE.sub("rerub", clean_base_title(title)).split())
				 - set(_RE_RUB_RE.sub("rerub", clean_base_title(body)).split()))
		return frozenset(
			w for w in words
			if w not in _MIX_GENERIC_TOKENS and not any(rx.fullmatch(w) for _, rx in _VERSION_MARKER_RES)
		)

	@staticmethod
	def _is_variant_name(mix_name: str) -> bool:
		"""Reiner Varianten-Name ('Festival Extended Mix', 'Hardstyle Mix',
		'Hardstyle'): keine Klammer, kein Trenner, am Ende ein Mix-Wort oder gar
		keines. 'Extended Mix - Uptempo', 'Extended Mix (Uptempo)' oder
		'Extended Mix Uptempo' tragen einen Zusatz hinter dem Mix."""
		mix = (mix_name or "").strip()
		toks = normalize(mix).split()
		if not toks or not _VARIANT_NAME_RE.fullmatch(mix) or re.search(r"\s-\s", mix):
			return False
		return toks[-1] in _MIX_GENERIC_TOKENS or not any(w in _MIX_GENERIC_TOKENS for w in toks)

	@classmethod
	def _is_standard_mix(cls, mix_name: str) -> bool:
		"""Standard-Version: kein Remix und keine eigene Variante
		('Original Mix', 'Extended Mix', 'Radio Edit')."""
		return not mix_name_is_remix(mix_name) and not cls._mix_variant_tokens(mix_name)

	def _order_candidates(self, candidates: list, spotify_title: str, non_primary: list,
						  hidden_remix: bool, primary_artist: str = "") -> list:
		"""Sortiert die BP-Kandidaten so, dass bei hidden_remix-Verdacht
		ein BP-Remix mit passendem Mix-Author zuerst gepruet wird. Sonst
		Original-Reihenfolge."""
		if not hidden_remix or not non_primary:
			return candidates
		preferred, rest = [], []
		for it in candidates:
			bp_mix = it.get("mix_name") or ""
			bp_name = self._bp_name_without_mix(it.get("track_name") or it.get("name") or "", bp_mix)
			bp_is_remix = mix_name_is_remix(bp_mix) or bool(self._remix_in_name(bp_name))
			if bp_is_remix and self._hidden_remix_ok(spotify_title, bp_name, bp_mix, non_primary, primary_artist):
				preferred.append(it)
			else:
				rest.append(it)
		return preferred + rest

	@staticmethod
	def _bp_artists_match(bp_names: list, spotify_artist: str, all_artists: list | None) -> str | None:
		"""Passt einer der Beatport-Artists zu IRGENDEINEM Spotify-Artist?
		Liefert den passenden Beatport-Namen oder None.

		Frueher nur gegen den Erst-Artist: ein Release, das Beatport nur unter
		dem Co-Artist fuehrt, galt als fremd (Audit 30.11.2026). Ein
		Spotify-Duo ('Dimitri Vegas & Like Mike'), das Beatport einzeln listet,
		passt nur, wenn ALLE Teile dort stehen."""
		sp_names = [spotify_artist] + [a for a in (all_artists or []) if a and a != spotify_artist]
		for name in bp_names:
			bp_norm = normalize_artist_name(name)
			for sp in sp_names:
				# Subset-sicher (utils.artist_names_match) statt token_set_ratio:
				# 'MBK' darf 'Mbk Heem' nicht matchen (Vorfall 2026-08-30).
				if bp_norm == normalize_artist_name(sp) or artist_names_match(name, sp):
					return name
		parts = split_artist_credit(spotify_artist)
		if len(parts) > 1 and artists_corroborate(parts, bp_names):
			return " & ".join(bp_names)
		return None

	@classmethod
	def _year_as_mix(cls, spotify_title: str, bp_mix: str, bp_title: str = "") -> str:
		"""'Love Story 2026' + Beatport-Mix '2026 Mix' -> 'Love Story (2026 Mix)'.

		Beatport fuehrt die Jahresfassung als Mix-Namen, Spotify im Titel
		(BP-E8). Nur ein nackter Spotify-Titel mit
		Jahreszahl am Ende, nur wenn der Beatport-Mix GENAU diese Jahreszahl
		traegt und sonst nur allgemeine Mix-Woerter ('2026 Mix', '2026 Extended
		Mix'); sonst bleibt der Titel ('[2019 Mix]', '[Original Mix]',
		'[2026 Remix]'). Ob die Fassung passt, entscheiden danach _mix_ok und
		same_version wie bei jedem Kandidaten.

		Ebenso ein Mix-Name, der NUR die Zahl ist ('Kick Back 2024' + '[2024]'
		-> 'Kick Back (2024)', auch '2k24', 'V2'): nur wenn das letzte Wort des
		Spotify-Titels genau dieses Wort ist (Gross-/Kleinschreibung egal; keine
		Jahres-Arithmetik, '2024' ist nicht '2k24'). Ohne die Zahl im Titel ist
		so ein Mix eine Jahres-/Versions-Fassung und kein Ersatz (_mix_ok;
		Audit 04.12.2026). Traegt der Beatport-Name
		(bp_title) die Zahl selbst als letztes Wort ('Kick Back 2024' [2024],
		'Kick Back 2024' [2024 Extended Mix]), bleibt der Spotify-Titel
		(_name_ends_with_mix_number)."""
		if not spotify_title or not bp_mix:
			return spotify_title
		pieces = title_pieces(spotify_title)
		if len(pieces) != 1 or pieces[0][0] != "body":
			return spotify_title
		if cls._name_ends_with_mix_number(cls._bp_name_without_mix(bp_title, bp_mix), bp_mix):
			return spotify_title
		toks = normalize(bp_mix).split()
		if len(toks) == 1 and any(c.isdigit() for c in toks[0]):
			m = _SP_TRAILING_NUMBER_WORD_RE.match(pieces[0][1])
			if m and normalize(m.group(1)) and normalize(m.group(2)) == toks[0]:
				return f"{m.group(1)} ({bp_mix.strip()})"
			return spotify_title
		m = _SP_TRAILING_YEAR_RE.match(pieces[0][1])
		if not m or not normalize(m.group(1)):
			return spotify_title
		year = m.group(2)
		rest = [w for w in toks if w != year]
		if (toks.count(year) != 1 or not rest
				or any(w not in _MIX_GENERIC_TOKENS for w in rest)
				or not any(w in ("mix", "edit", "version") for w in rest)):
			return spotify_title
		return f"{m.group(1)} ({year} Mix)"

	@staticmethod
	def _remix_in_name(bp_name: str) -> str:
		"""Remix-Angaben im Beatport-Tracknamen (Klammer oder Segment, nicht der
		Haupttitel): 'Face Down (Ass Up) [Restricted & Revoxx Rework]' ->
		'Restricted & Revoxx Rework'. Leer, wenn keine (BP-E6)."""
		return " - ".join(part for kind, part in title_pieces(bp_name or "")
						  if kind != "body" and mix_name_is_remix(part))

	@staticmethod
	def _bp_act(it: dict) -> list:
		"""Artist-Menge eines Beatport-Eintrags samt Remixern (ohne Dubletten)."""
		names, seen = [], set()
		for a in list(it.get("artists") or []) + list(it.get("remixers") or []):
			name = (a.get("artist_name") or a.get("name") or "").strip() if isinstance(a, dict) else ""
			key = normalize_artist_name(name)
			if name and key not in seen:
				seen.add(key)
				names.append(name)
		return names

	@staticmethod
	def _spotify_act(spotify_title: str, spotify_artist: str, all_artists: list | None) -> list:
		"""Artist-Menge der Spotify-Seite: alle Artists, dazu die Remixer aus
		dem Titel ('Phatt Bass - Luca Agnelli Remix')."""
		names = [a for a in (all_artists or []) if a and a.strip()]
		if spotify_artist and spotify_artist.strip() and not any(
				normalize_artist_name(a) == normalize_artist_name(spotify_artist) for a in names):
			names.insert(0, spotify_artist)
		for remixer in _remix_qualifiers(spotify_title or ""):
			if remixer and not remixer.startswith(_UNKNOWN_REMIX):
				names.extend(split_artist_credit(remixer) or [remixer])
		return names

	@staticmethod
	def _own_credits(it: dict) -> list:
		"""Gaeste, die ein Beatport-Eintrag in Name oder Mix-Namen selbst nennt
		('(with X)', 'feat. X')."""
		text = f"{it.get('track_name') or it.get('name') or ''} ({it.get('mix_name') or ''})"
		out = []
		for m in _WITH_CREDIT_RE.finditer(text):
			out.extend(split_artist_credit(m.group(1) or m.group(2)))
		for part in _SP_FEAT_RE.findall(text):
			out.extend(split_artist_credit(part.strip()))
		return out

	@staticmethod
	def _name_known(name: str, known: list) -> bool:
		"""Kennt die Spotify-Seite diesen Beatport-Artist (ganzer Name, auch
		als Teil einer Credit-Zeile 'A & B')?"""
		def _one(n):
			key = normalize_artist_name(n)
			return any(key == normalize_artist_name(k) or artist_names_match(n, k) for k in known)
		parts = split_artist_credit(name) or [name]
		return _one(name) or all(_one(p) for p in parts)

	def _drop_other_acts(self, candidates: list, spotify_title: str, spotify_artist: str,
						 all_artists: list | None) -> list:
		"""Streicht Eintraege eines ANDEREN Acts, aber nur mit Anker in derselben
		Antwort (Audit 04.12.2026):

		BP-E1: Steht ein Eintrag mit genau der Spotify-Artist-Menge da
		(Anker; die Liste ist schon nach Artist und Basistitel gefiltert), ist
		ein Eintrag mit einem Artist, den die Spotify-Seite nicht kennt, eine
		andere Zusammenarbeit ('Warp Brothers, DRAKK' statt 'Warp Brothers,
		Flymeon'). Weniger Artists als Spotify bleiben erlaubt (Beatport laesst
		Gaeste weg).

		BP-E2: Steht ein Eintrag von einem Artist, der dem Spotify-Namen
		ohne jede Lockerung entspricht ('DBL'), ist ein Namensvetter, der nur
		ueber ein Laenderkuerzel passt ('dBL (UK)'), ein anderer Artist. Ohne
		diesen Anker bleibt die Lockerung: Beatport haengt das Kuerzel oft an
		den RICHTIGEN Artist ('Exceed (UK)')."""
		sp_act = self._spotify_act(spotify_title, spotify_artist, all_artists)
		if not sp_act:
			return candidates
		known = list(sp_act)
		for name in sp_act:
			known.extend(p for p in split_artist_credit(name) if p not in known)
		# Feature-Gaeste aus dem Titel ('feat. Kai') sind ebenfalls bekannt.
		feat = [n for part in _SP_FEAT_RE.findall(spotify_title or "")
				for seg in re.split(r"\s+[-–—]\s+", part) for n in split_artist_credit(seg.strip())]
		known.extend(feat)

		def _same_act(bp_names):
			return (all(self._name_known(b, sp_act) for b in bp_names)
					and all(any(normalize_artist_name(s) == normalize_artist_name(b) or artist_names_match(b, s)
								for b in bp_names) for s in sp_act))

		acts = [self._bp_act(it) for it in candidates]
		anchored = any(names and _same_act(names) for names in acts)
		exact = {normalize_artist_name(s) for s in known
				 if any(normalize_artist_name(b) == normalize_artist_name(s) for names in acts for b in names)}

		def _country_twin(b):
			key = normalize_artist_name(b)
			return any(normalize_artist_name(s) in exact and key != normalize_artist_name(s)
					   and artist_names_match(b, s) and not artist_names_match(b, s, strict_country=True)
					   for s in known)

		kept = []
		for it, names in zip(candidates, acts):
			label = ", ".join(names) or "?"
			# Ein Gast, den der Eintrag selbst als Credit nennt ('Extended Mix
			# (with Gast)', 'feat. Gast'), ist keine andere Zusammenarbeit
			# ('(with X)' eines Beteiligten bleibt ein Fund).
			known_c = known + self._own_credits(it)
			if anchored and any(not self._name_known(b, known_c) for b in names):
				self._log(t("BP: andere Zusammenarbeit [{artists}] -> kein Ersatz").format(artists=label))
				continue
			if any(_country_twin(b) for b in names):
				self._log(t("BP: anderer Artist (Namensvetter) [{artists}] -> kein Ersatz").format(artists=label))
				continue
			kept.append(it)
		return kept

	def _filter_by_artist(self, results: list, spotify_artist: str, all_artists: list | None = None) -> list:
		matches = []
		for it in results:
			bp_names = [a.get("artist_name") or a.get("name") or "" for a in (it.get("artists") or [])]
			name = self._bp_artists_match(bp_names, spotify_artist, all_artists)
			if name is not None:
				if normalize_artist_name(name) != normalize_artist_name(spotify_artist):
					# Verglichen wird gegen ALLE Spotify-Artists (_bp_artists_match).
					# Die Zeile nennt sie; mit dem Erst-Artist allein las sich
					# "'Amon' ~ 'Kamäleon'" wie ein falscher Treffer
					# (04.12.2026: verglichen gegen den Co-Artist AMØN).
					# str(): eine Logzeile darf die Suche nie abbrechen, auch nicht
					# bei einem Nicht-String in der Liste (04.12.2026).
					others = [str(a) for a in (all_artists or []) if a and a != spotify_artist]
					against = (f"'{spotify_artist}'" if not others
							   else "[" + ", ".join([str(spotify_artist)] + others) + "]")
					self._log(f"BP Artist fuzzy match: '{name}' ~ {against}")
				matches.append(it)
			else:
				artists_str = ", ".join(
					a.get("artist_name") or a.get("name") or "?"
					for a in (it.get("artists") or [])
				)
				self._log(f"BP Artist mismatch: [{artists_str}] != '{spotify_artist}'")
		return matches

	def _search(self, query: str) -> list | None:
		"""
		Sucht Tracks ueber die offizielle Beatport-API.
		Liest bewusst nur Trefferseite 1, auch wenn die Antwort mehr meldet
		(count, next); Belege siehe DEFAULT_PER_PAGE.

		Returns:
			Liste von Track-Dicts; leere Liste = keine Treffer; None = Auth-
			oder Netzwerkfehler (Aufrufer soll abbrechen statt fallback'n).
		"""
		token = self._auth.get_access_token()
		if not token:
			return None

		try:
			r = requests.get(
				API_SEARCH_URL,
				params={"q": query, "type": "tracks", "per_page": DEFAULT_PER_PAGE},
				headers={"Authorization": f"Bearer {token}"},
				timeout=20,
			)
			# Token koennte revoked sein, obwohl unser Cache ihn als gueltig
			# fuehrt. Einmal invalidieren + refreshen + retry, dann aufgeben.
			if r.status_code == 401:
				self._log(t("Beatport: Token vom Server abgelehnt — versuche Refresh"))
				self._auth.invalidate()
				token = self._auth.get_access_token()
				if not token:
					return None
				r = requests.get(
					API_SEARCH_URL,
					params={"q": query, "type": "tracks", "per_page": DEFAULT_PER_PAGE},
					headers={"Authorization": f"Bearer {token}"},
					timeout=20,
				)
			if r.status_code != 200:
				self._log(f"Beatport: Search HTTP {r.status_code}: {r.text[:200]}")
				self._rest_if_throttled(r.status_code)
				return None
			data = r.json()
		except (requests.RequestException, ValueError) as e:
			self._log(f"Beatport: Search-Exception: {e}")
			return None

		# API liefert je nach 'type' Parameter unterschiedliche Wrapper.
		# Bei type=tracks ist es i.d.R. {"tracks": {"data": [...]}} oder
		# {"results": [...]} oder {"data": [...]}. _collect_tracks ist rekursiv
		# und findet die Tracks unabhaengig vom genauen Wrapper, solange ein
		# Track-Dict 'mix_name' + 'artists' (und 'track_name' oder 'name') hat.
		results: list = []
		self._collect_tracks(data, results)
		if not results:
			# Leer heisst nur dann "keine Treffer", wenn die Antwort Listen traegt
			# und keine davon Eintraege hat (echte leere Huelle 04.12.2026:
			# {"tracks": [], "order": [], "count": 0, ...}). Gar keine Liste
			# ({}, {"detail": ...}) oder Eintraege ohne lesbaren Track (Feld
			# umbenannt) = Antwort unlesbar, sonst Skip-Liste (Audit 04.12.2026,
			# BP-03). Bewusst kein fester Schluessel: die Huelle kann wechseln.
			has_list, has_entries = self._list_shape(data)
			if not has_list or has_entries:
				self._log(t("Beatport: Antwort ohne lesbare Tracks: {data}").format(data=str(data)[:200]))
				return None
		return results

	@staticmethod
	def _list_shape(obj) -> tuple[bool, bool]:
		"""(traegt die Antwort irgendwo eine Liste, enthaelt eine davon ein Objekt)."""
		if isinstance(obj, list):
			has_entries = any(isinstance(e, dict) for e in obj)
			for e in obj:
				if has_entries:
					break
				has_entries = BeatportSearch._list_shape(e)[1]
			return True, has_entries
		if isinstance(obj, dict):
			has_list = has_entries = False
			for v in obj.values():
				sub_list, sub_entries = BeatportSearch._list_shape(v)
				has_list, has_entries = has_list or sub_list, has_entries or sub_entries
			return has_list, has_entries
		return False, False

	def _rest_if_throttled(self, status: int) -> None:
		"""429/5xx der Katalog-API: Beatport ruht (geteilte Pause der
		BeatportAuth), statt dass jeder folgende Track sofort neu sucht
		(Audit 04.12.2026, BP-04). Eine Auth-Attrappe ohne pause() bleibt
		beim alten Verhalten."""
		if status == 429 or status >= 500:
			pause = getattr(self._auth, "pause", None)
			if pause is not None:
				pause(status)

	@staticmethod
	def _extract_length_seconds(track: dict) -> int:
		"""
		Beatport-API kann Laenge als mmss-String ('5:30') oder als length_ms /
		length / duration in Millisekunden / Sekunden liefern. Robust handhaben.
		"""
		# 1. mmss-String (alter Scrape-Pfad + manche API-Antworten)
		val = track.get("length")
		if isinstance(val, str) and ":" in val:
			return mmss_to_sec(val) or 0
		# 2. length_ms — Standard in DRF-Responses
		ms = track.get("length_ms")
		if isinstance(ms, (int, float)) and ms > 0:
			return int(ms // 1000)
		# 3. duration (verschiedene Sub-Endpoints)
		dur = track.get("duration")
		if isinstance(dur, (int, float)) and dur > 0:
			# heuristisch: > 1000 = Millisekunden, sonst Sekunden
			return int(dur // 1000) if dur > 1000 else int(dur)
		# 4. length als nackter Integer
		if isinstance(val, (int, float)) and val > 0:
			return int(val // 1000) if val > 1000 else int(val)
		return 0

	@staticmethod
	def _collect_tracks(obj, out):
		if isinstance(obj, dict):
			if ("track_name" in obj or "name" in obj) and "mix_name" in obj and "artists" in obj:
				out.append(obj)
			for v in obj.values():
				BeatportSearch._collect_tracks(v, out)
		elif isinstance(obj, list):
			for e in obj:
				BeatportSearch._collect_tracks(e, out)

	def _search_releases(self, query: str) -> list | None:
		"""
		Sucht Releases (Alben/EPs/Compilations) ueber die Beatport-API.

		Returns:
			Liste von Release-Dicts; leere Liste = keine Treffer; None = Auth-
			oder Netzwerkfehler (Aufrufer soll abbrechen statt fallback'n).
		"""
		token = self._auth.get_access_token()
		if not token:
			return None

		try:
			r = requests.get(
				API_SEARCH_URL,
				params={"q": query, "type": "releases", "per_page": DEFAULT_PER_PAGE},
				headers={"Authorization": f"Bearer {token}"},
				timeout=20,
			)
			if r.status_code == 401:
				self._log(t("Beatport (Releases): Token vom Server abgelehnt — versuche Refresh"))
				self._auth.invalidate()
				token = self._auth.get_access_token()
				if not token:
					return None
				r = requests.get(
					API_SEARCH_URL,
					params={"q": query, "type": "releases", "per_page": DEFAULT_PER_PAGE},
					headers={"Authorization": f"Bearer {token}"},
					timeout=20,
				)
			if r.status_code != 200:
				self._log(f"Beatport (Releases): Search HTTP {r.status_code}: {r.text[:200]}")
				self._rest_if_throttled(r.status_code)
				return None
			data = r.json()
		except (requests.RequestException, ValueError) as e:
			self._log(f"Beatport (Releases): Search-Exception: {e}")
			return None

		results: list = []
		self._collect_releases(data, results)
		# Wie bei der Track-Suche (BP-03): ohne jede Liste ({}, {"detail": ...})
		# oder mit Eintraegen, aus denen kein Release lesbar ist, ist die
		# Antwort unlesbar. Seit _collect_releases die echten Releases erkennt
		# (BP-E3), heisst das nicht mehr "jeder Release-Fallback".
		if not results:
			has_list, has_entries = self._list_shape(data)
			if not has_list or has_entries:
				self._log(t("Beatport (Releases): Antwort ohne lesbare Releases: {data}").format(data=str(data)[:200]))
				return None
		return results

	def _fetch_release_tracks(self, release_id) -> list | None:
		"""
		Holt die Trackliste eines Releases via /v4/catalog/releases/{id}/tracks/,
		Seite fuer Seite ('next'), hoechstens RELEASE_TRACK_PAGES_MAX Seiten.

		Returns:
			Liste von Track-Dicts (gleiches Schema wie _search); leere Liste
			= Release ohne Tracks bzw. nicht (mehr) vorhanden (HTTP 404/410);
			None = Auth-, Rate-Limit-, Server- oder Netzwerkfehler, auch auf
			einer Folgeseite, oder eine Liste, die nach der Obergrenze nicht
			endet (sonst fehlten die hinteren Tracks still, BP-E3).
		"""
		url = API_RELEASE_TRACKS_URL_TPL.format(release_id=release_id)
		tracks: list = []
		for page in range(1, RELEASE_TRACK_PAGES_MAX + 1):
			params = {"page": page, "per_page": RELEASE_TRACKS_PER_PAGE}
			token = self._auth.get_access_token()
			if not token:
				return None
			try:
				r = requests.get(
					url,
					params=params,
					headers={"Authorization": f"Bearer {token}"},
					timeout=20,
				)
				if r.status_code == 401:
					self._auth.invalidate()
					token = self._auth.get_access_token()
					if not token:
						return None
					r = requests.get(
						url,
						params=params,
						headers={"Authorization": f"Bearer {token}"},
						timeout=20,
					)
				if r.status_code in (404, 410) and page == 1:
					# Release geloescht/zurueckgezogen, die Suche listet es noch:
					# endgueltig "keine Tracks", KEIN transienter Fehler — None
					# setzte in find_upgrade errored und der Track lief jeden Lauf
					# erneut als "Unvollstaendig" durch alle Shops (13.10.2026).
					self._log(t("Beatport (Release {release} Tracks): existiert nicht mehr (HTTP {status})").format(
						release=release_id, status=r.status_code))
					return []
				if r.status_code != 200:
					self._log(f"Beatport (Release {release_id} Tracks): HTTP {r.status_code}: {r.text[:200]}")
					self._rest_if_throttled(r.status_code)
					return None
				data = r.json()
			except (requests.RequestException, ValueError) as e:
				self._log(f"Beatport (Release {release_id} Tracks): Exception: {e}")
				return None

			self._collect_tracks(data, tracks)
			if not (isinstance(data, dict) and data.get("next")):
				return tracks
		self._log(t("Beatport (Release {release} Tracks): mehr als {pages} Seiten, Trackliste unvollständig").format(
			release=release_id, pages=RELEASE_TRACK_PAGES_MAX))
		return None

	def _filter_releases_by_artist(self, releases: list, spotify_artist: str,
								   all_artists: list | None = None) -> list:
		"""Wie _filter_by_artist, aber fuer Release-Objekte. Loggt
		Mismatches nicht (Release-Suche liefert oft viele Treffer mit
		anderen Artists, der Lognoise ist es nicht wert)."""
		matches = []
		for rel in releases:
			bp_names = [a.get("artist_name") or a.get("name") or "" for a in (rel.get("artists") or [])]
			if self._bp_artists_match(bp_names, spotify_artist, all_artists) is not None:
				matches.append(rel)
		return matches

	@staticmethod
	def _collect_releases(obj, out):
		"""Rekursiv Release-Objekte aus der API-Response einsammeln.
		Diskriminator: ein Datumsfeld (_RELEASE_DATE_KEYS) plus Artists und
		Name, aber KEIN mix_name — Tracks tragen dieselben Datumsfelder und
		einen mix_name, Artist- und Label-Objekte kein Datum. Frueher nur
		'release_date', das echte Releases nicht haben: der Release-Rueckfall
		erkannte im echten Betrieb nie ein Release (Audit 04.12.2026, BP-E3)."""
		if isinstance(obj, dict):
			if (any(k in obj for k in _RELEASE_DATE_KEYS) and "artists" in obj
					and ("name" in obj or "title" in obj) and "mix_name" not in obj):
				out.append(obj)
			for v in obj.values():
				BeatportSearch._collect_releases(v, out)
		elif isinstance(obj, list):
			for e in obj:
				BeatportSearch._collect_releases(e, out)

	@staticmethod
	def _drop_own_vip_author(text: str, primary_artist: str) -> str:
		"""'Song (Artist X VIP)' -> 'Song (VIP)', wenn Artist X der Spotify-
		Erst-Artist ist: die VIP des Artists selbst, kein fremder Remix.
		Beatport schreibt sie meist namenlos ('VIP Mix', Audit
		30.11.2026)."""
		if not text or not primary_artist or not primary_artist.strip():
			return text
		return re.sub(
			r"(?<![\w])" + re.escape(primary_artist.strip()) + r"\s+(?=(?:extended\s+)?vip\b)",
			"", text, flags=re.IGNORECASE,
		)

	@staticmethod
	def _is_nameless_vip(text: str, bare: bool = False) -> bool:
		"""VIP ohne Autor: eigene Fassungs-Achse, kein fremder Remix."""
		if not re.search(r"\bvip\b", text or "", re.IGNORECASE):
			return False
		return extract_remix_author(f"x ({text})" if bare else text) is None

	def _mix_ok(self, spotify_title: str, bp_mix_name: str, bp_name: str | None = None,
				primary_artist: str = "", variant_free: bool = False) -> bool:
		"""Meint der Beatport-Mix dieselbe Fassung wie der Spotify-Titel?

		Die Fassungs-Pruefung laeuft ueber utils.same_version mit dem ganzen
		Beatport-Titel 'Name (Mix)'. Frueher eigene Wortlisten ueber den GANZEN
		Spotify-Titel: Dub/Live/Acoustic/Remaster/Mashup/Reprise gingen als
		Upgrade durch, 'Pitch Black' oder 'Nightcore' fanden nie
		einen Extended Mix (Audit 30.11.2026).

		bp_name: Beatport-Trackname ohne Mix; fehlt er, steht der Spotify-
		Haupttitel dafuer (same_version prueft den Basistitel nicht).
		variant_free: eine fremde Variante (Festival/Techno ...) im Mix-Namen
		zaehlt nicht als andere Fassung (s. find_upgrade, variant_free)."""
		if bp_name is None:
			bp_name = re.split(r"\s+[-–—]\s+|\s*[(\[]", spotify_title or "", maxsplit=1)[0].strip()
		bp_mix_name = bp_mix_name or ""
		sp_cmp = self._drop_own_vip_author(spotify_title, primary_artist)
		bp_mix_cmp = self._drop_own_vip_author(bp_mix_name, primary_artist)

		sp_is_remix = spotify_is_remix(sp_cmp)
		# Dieselbe Remix-Erkennung wie auf der Spotify-Seite: der Teilstring aus
		# REMIX_KEYS kannte 'Rmx' nicht (Audit 30.11.2026).
		bp_is_remix = mix_name_is_remix(bp_mix_cmp)
		# VIP ohne fremden Autor auf beiden Seiten: eigene Fassungs-Achse, die
		# same_version unten vergleicht.
		if (not sp_is_remix and bp_is_remix and self._is_nameless_vip(sp_cmp)
				and self._is_nameless_vip(bp_mix_cmp, bare=True)):
			bp_is_remix = False
		# Remix im Tracknamen statt im Mix-Namen ('Face Down (Ass Up) [Restricted
		# & Revoxx Rework]' + 'Extended Mix'): der Remix wird mit dem Mix-Namen
		# zusammen geprueft ('Restricted & Revoxx Rework - Extended Mix'). Vorher
		# galt der Eintrag als Original und verfehlte den Spotify-Rework
		# (Audit 04.12.2026, BP-E6).
		bp_remix_text = bp_mix_cmp
		name_remix = "" if bp_is_remix else self._remix_in_name(bp_name)
		if name_remix:
			bp_is_remix = True
			bp_remix_text = f"{name_remix} - {bp_mix_cmp}" if bp_mix_cmp else name_remix

		if sp_is_remix and not bp_is_remix:
			return False
		if not sp_is_remix and bp_is_remix:
			return False

		# Kuerzel in Klammern am Remixer/Edit-Namen bei Beatport ('dBL (UK)
		# Remix'): Richtungsregel wie in den Shops, Kuerzel nur bei Beatport =
		# anderer Remixer. Vor der fuenften Welle verwarf das Beatport als
		# fremdes Variantenwort 'uk'; seit das Kuerzel zum Namen gehoert, war es
		# ungerichtet ein Fund (Spotify 'Faith - DBL Remix', zwei Acts; Audit
		# 04.12.2026). Ohne Klammer bleibt es
		# ungerichtet wie bisher.
		bp_cc = self._country_code_bracket(bp_name, bp_mix_name)
		if sp_is_remix and bp_is_remix:
			if not remix_status_matches(sp_cmp, bp_remix_text, "beatport", spotify_first=bp_cc):
				return False

		# 'DJ Mix'/'Mixed' ist die gemixte Compilation-Fassung, kein Upgrade
		# (Audit 30.11.2026).
		if compilation_markers(sp_cmp) != compilation_markers(bp_mix_cmp, bare=True):
			return False

		# Mix-Typ-Kompatibilitaet (extended/original/radio etc.)
		sp_mix = extract_mix_type(sp_cmp)
		bp_mix = extract_mix_type(bp_mix_cmp)
		if not mix_types_compatible(sp_mix, bp_mix):
			self._log(t("BP: Mix-Typ inkompatibel: sp={sp} bp={bp}").format(sp=sp_mix, bp=bp_mix))
			return False

		# Ein Zusatz IM Mix-Namen ('Extended Mix (Uptempo)', 'Extended Mix -
		# Uptempo') ist eine Variante: das prueft find_upgrade ueber
		# _variant_words, bevor _mix_ok laeuft (02.12.2026; vorher
		# eine eigene Klammer-Probe hier, die Trenner nicht kannte).

		# Plattengroesse ('12" Mix', '7" Edit', '12 Inch Version'): sie nennt
		# den Tontraeger, keine Fassung. Fuer den nackten Titel ohne
		# Standard-Version zaehlt sie nicht als Zahl und nicht als Variante; was
		# uebrig bleibt, wird geprueft wie ohne sie. Am Ausgangsstand fiel sie
		# als Varianten-Name weg; die Ziffer-Sperre unten (sechste und neunte
		# Welle) traf sie mit. Ebenso die Zahl, die Beatport schon als letztes
		# Wort des Namens fuehrt ('Kick Back 2024' [2024 Extended Mix]): sie
		# gehoert zum Titel, den das Titel-Tor auf beiden Seiten verlangt hat,
		# und sagt im Mix-Namen nichts Neues (Nachtrag,
		# 05.12.2026; eine andere Zahl oder Schreibung bleibt gesperrt).
		if variant_free and not bp_is_remix:
			bp_mix_cmp = " ".join(_RECORD_SIZE_RE.sub(" ", bp_mix_cmp).split())
			if self._name_ends_with_mix_number(bp_name, bp_mix_cmp):
				bp_mix_cmp = " ".join(w for w in normalize(bp_mix_cmp).split() if w in _MIX_GENERIC_TOKENS)
		variant = [w for w in normalize(bp_mix_cmp).split() if w not in _MIX_GENERIC_TOKENS]
		# Nur ein reiner Varianten-Name faellt weg, kein Fassungs-Zusatz wie
		# 'Live', 'Acoustic' oder 'VIP' (die prueft same_version unten). Erste
		# Probe ueber die Fassungs-Zusaetze selbst: same_version wertet einen
		# Stil-Namen allein ('(Hardstyle)') seit 02.12.2026 als eigene Fassung.
		# Zweite Probe: bekommt Spotify denselben Namen, muss der ganze Mix
		# dieselbe Fassung sein; sonst steckt ein Zusatz in den Mix-Woertern
		# ('Re-Edit' -> Variante 're' + 'edit', Audit 30.11.2026).
		# Vorab: ein Wort mit Ziffer ('2024', '2k24', 'V2') ist eine
		# Jahres-/Versions-Fassung (README: 'a year version ... never replaces
		# the original'), kein Varianten-Name, und fuer einen nackten Titel nie
		# ein Ersatz; vorher ersetzte '[2024 Extended Mix]' einen nackten Titel
		# (Audit 04.12.2026, sechste Welle, Paket bt). Ein Mix-Name NUR aus der
		# Zahl ('[2k24]', '[V2]', '[2]') blieb bis zur neunten Welle ein Fund:
		# die Probe verhinderte nur sein Wegfallen, und same_version nimmt eine
		# nackte Zahlklammer nicht als Fassung. Traegt Spotify die
		# Zahl am Titelende, hat _year_as_mix sie zum Mix gemacht (variant_free
		# ist dann False). Fuehrt Beatport die Zahl auch als letztes Wort des
		# Namens ('Kick Back 2024' [2024]), gehoert sie zum Titel und sperrt
		# nicht; das Titel-Tor hat sie dann schon
		# auf beiden Seiten verlangt - sie ist oben schon aus dem Mix-Namen
		# gestrichen, ebenso die Plattengroesse.
		if (variant_free and variant and not bp_is_remix
				and any(c.isdigit() for w in variant for c in w)):
			return False
		if (variant_free and variant and not bp_is_remix
				and not any(c.isdigit() for w in variant for c in w)
				and _version_markers(bp_name) == _version_markers(f"{bp_name} ({' '.join(variant)})")
				and same_version(f"{bp_name} ({' '.join(variant)} Mix)",
								 self._bp_full_title(bp_name, bp_mix_cmp))):
			bp_mix_cmp = " ".join(w for w in normalize(bp_mix_cmp).split() if w in _MIX_GENERIC_TOKENS)
		return same_version(sp_cmp, self._bp_full_title(bp_name, bp_mix_cmp), spotify_first=bp_cc)

	@staticmethod
	def _country_code_bracket(bp_name: str, bp_mix_name: str) -> bool:
		"""Traegt der Beatport-Eintrag ein Laenderkuerzel in Klammern am
		Remixer bzw. Edit-Namen ('dBL (UK) Remix' im Mix-Namen oder 'Faith
		(dBL (UK) Remix)' im Tracknamen)? Dieselbe Erkennung wie die
		Zerlegung (utils._remixer_country_codes)."""
		bp_mix_name = bp_mix_name or ""
		bp_name = bp_name or ""
		return (_remixer_country_codes(bp_mix_name, bare=True) != bp_mix_name
				or _remixer_country_codes(bp_name) != bp_name)

	@staticmethod
	def _bp_full_title(bp_name: str, bp_mix: str) -> str:
		"""Beatport-Titel fuer same_version: 'Name (Mix)'. Traegt der Mix selbst
		Klammern ('Ran-D Remix (Extended)'), als Segment 'Name - Mix', weil
		same_version verschachtelte Klammern nicht liest."""
		if not bp_mix:
			return bp_name
		if re.search(r"[()\[\]]", bp_mix):
			return f"{bp_name} - {bp_mix}"
		return f"{bp_name} ({bp_mix})"
