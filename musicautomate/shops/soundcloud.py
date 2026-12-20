"""
SoundCloud Search - Sucht Tracks mit Free Download auf SoundCloud.

Usage:
    from musicautomate.shops.soundcloud import SoundCloudSearch

    sc = SoundCloudSearch(log=print)
    url = sc.find_download(artist, title)
    # -> SoundCloud-URL wenn Free Download vorhanden, sonst None
"""

import re
import json
import math
import time
from urllib.parse import urlparse, quote
from selenium.webdriver.common.by import By
from rapidfuzz import fuzz
from musicautomate.shops.utils import (
	artist_names_match, artist_credit_variants,
	normalize, normalize_artist_name, clean_base_title,
	remix_status_matches, make_firefox_driver, search_remix_author,
	safe_quit_driver, numeric_tokens_match, base_title_ratio,
	same_version, extract_mix_type, _STOP_WAITING, _CREDIT_COUNTRY_CODES, strip_credit,
	exceeds_max_len, search_base_title,
)
from musicautomate.core.i18n import t


def _is_collab_credit(credit: str, all_artists) -> bool:
	"""Ist `credit` ein echter Collab-Credit ("Benefice & Enfor") des Quell-Tracks?

	Nur Mehrteiler (split_artist_credit_for >= 2 — ein Quell-Artist mit
	eigenem Verbinder wie "Gizmo & Mac" zaehlt als EIN Teil, 30.11.2026);
	Erst-Artist in einem Teil und JEDER Teil ein Quell-Artist, Teil fuer Teil
	per artist_names_match.
	BEWUSST ohne den ungeteilten Fuzzy-Shortcut von utils.artist_credit_matches
	(Review 2026-11): der strich sonst einen nur aehnlichen fremden Einzelnamen
	('Dimitri V' fuer 'Dimitri K', 'Rebellion' fuer 'Rebelion') bzw. eine
	fremde Collab mit Kurznamen ('Benefice & KS') aus dem Titel — Score 100,
	falscher Track als "Upgrade". Einzelnamen bleiben beim exakten Praefix-Strip.
	Jeder Vergleich Spotify-Name zuerst (spotify_first, Laenderkuerzel nur am
	Upload = anderer Act; Audit 04.12.2026, vierte Welle, Paket lk)."""
	srcs = [a for a in (all_artists or []) if a and str(a).strip()]
	if not srcs:
		return False
	# Gegen beide Zerlegungen (utils.artist_credit_variants): das Duo als EIN
	# Teil — und die schlichte, wie vor dem 30.11.2026.
	for parts in artist_credit_variants(credit, srcs):
		if len(parts) < 2:
			continue
		if not any(artist_names_match(srcs[0], p, spotify_first=True) for p in parts):
			continue
		if all(any(artist_names_match(s, p, spotify_first=True) for s in srcs) for p in parts):
			return True
	return False


def _is_exact_collab_credit(credit: str, all_artists) -> bool:
	"""Ist das Artist-Feld der Seite ("sin:port, Gizmo & Mac") der Credit des
	Quell-Tracks? Mehrteiler, Erst-Artist dabei, und JEDER Teil ist EXAKT
	(normalize_artist_name) ein Quell-Artist.

	Strenger als _is_collab_credit — KEIN Fuzzy je Teil: das Artist-Feld
	belegt den Artist allein (ohne Titel-Segment daneben), und ueber die
	Schwelle von artist_names_match ginge 'Dimitri V & Enfor' als Credit von
	['Dimitri K', 'Enfor'] durch (fremder Act, siehe
	tests/test_soundcloud_collab.py). Anlass: Lauf-Log 30.11.2026 — Upload
	"Recalibrate (Original Mix)", Artist-Feld "sin:port, Gizmo & Mac",
	Titel-Score 100, "Artist passt nicht"."""
	names = [a for a in (all_artists or []) if a and str(a).strip()]
	if not names:
		return False
	# Den Erst-Artist VOR dem Aussortieren leerer Namen festhalten: ein Name in
	# nicht-lateinischer Schrift oder nur aus Sonderzeichen wird zu "" — fiele
	# er still weg, gaelte der zweite Artist als Erst-Artist (Review 30.11.2026).
	primary = normalize_artist_name(names[0])
	if not primary:
		return False
	srcs = {s for s in (normalize_artist_name(a) for a in names) if s}
	for parts in artist_credit_variants(credit, names):
		norm = [normalize_artist_name(p) for p in parts]
		if len(norm) >= 2 and primary in norm and all(p in srcs for p in norm):
			return True
	return False

GATE_DOMAINS = [
	"hypeddit.com", "toneden.io", "linktr.ee",
	"linkfire.com", "fanlink.to", "smarturl.it",
]

BAD_SC_WORDS = [
	"premiere", "radio", "show", "podcast", "episode",
	"set", "live", "guest", "session",
	"speed up", "sped up", "slowed", "slowed down",
	"reverb", "ultraslowed", "ultra slowed",
	# Vorschau-Schnipsel sind kein Download des Tracks (Lauf-Log 30.11.2026:
	# "... Recalibrate (Original Mix) PREVIEW"). Bisher hielt sie nur der
	# Titel-Score fern — bei langen Titeln reichte er trotz des Zusatzworts.
	"preview", "snippet",
	# Anspiel-Schnipsel und Zusammenschnitte (Audit 30.11.2026:
	# 'Never Let Me Go Tonight (Teaser)' bzw. '(Medley)' galten als Fund).
	"teaser", "medley",
]

# Wortgrenzen-Match statt Substring: sonst trifft "set" in "Sunset", "live" in
# "Alive", "radio" in "Radioactive", "show" in "Shower" — legitime Tracks wuerden
# faelschlich verworfen. normalize() behaelt Leerzeichen, daher greift \b auch
# fuer Mehrwort-Eintraege ("speed up", "ultra slowed").
_BAD_SC_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in BAD_SC_WORDS) + r")\b")

def _bad_word(title_norm: str, spotify_norm: str) -> str | None:
	"""Erstes Ausschluss-Wort, das im (normalisierten, artist-bereinigten)
	Upload-Titel OEFTER steht als im normalisierten Spotify-Titel, sonst None.

	Gezaehlt fuer ALLE Woerter (Audit 30.11.2026):
	'Set Me Free', 'Live It Up' oder der eigene Radio Edit tragen
	das Wort selbst und sind kein Ausschluss; 'Live Forever (Live)' traegt es
	einmal mehr und bleibt einer. Frueher galt die Ausnahme nur fuer
	'preview'/'snippet' — die richtigen Uploads kamen ohne Fehler dauerhaft in
	die Skip-Liste."""
	for m in _BAD_SC_RE.finditer(title_norm):
		word = m.group(1)
		rx = r"\b" + re.escape(word) + r"\b"
		if len(re.findall(rx, title_norm)) > len(re.findall(rx, spotify_norm)):
			return word
	return None


# Nachgestellte Upload-Tags ohne Aussage ueber die Fassung: '[FREE DL]',
# '*FREE DOWNLOAD*', '| OUT NOW', '[HN042]', '[200 BPM]', 'FREE DL'. Sie
# stoerten Remix- und Titelpruefung: '... - Enfor Remix *FREE DOWNLOAD*' galt
# als Original, 'Halloween (Enfor Remix) [OUT NOW]' fiel durch den
# Titel-Score (Audit 30.11.2026). Katalognummer nur mit mind. drei
# Ziffern und ohne Leerzeichen ('HN042', nicht 'Part 2' oder 'VIP2') und nie
# ein Fassungswort mit Zahl: 'VIP2024', 'Remix2024', 'Dub001' sind andere
# Fassungen, kein Tag (Gegenpruefung 01.12.2026).
_TAG_TEXT_RE = re.compile(
	r"^(?:free\s?(?:dl|download)(?:\s\d{4})?|free|download|out\s?now"
	r"|\d{2,3}\s?bpm"
	r"|(?!(?:vip|remix|rmx|rework|flip|edit|mashup|live|dub|part|pt|mix|cut|intro|outro|reprise)\d)"
	r"[a-z]{1,6}\d{3,5})$"
)
_TAG_BLOCK_RE = re.compile(r"\s*(?:\(([^()\[\]]*)\)|\[([^()\[\]]*)\]|\*+([^*]+)\*+)")
_SEGMENT_SPLIT_RE = re.compile(r"(\s+[-–—]\s+|\s*\|\s*)")
# Klammer in einem Titel-Segment ('Benefice (Extended Mix)').
_SEGMENT_BRACKET_RE = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
# Freistehende Werbung am Titelende ('FREE DL', 'BUY = FREE DOWNLOAD EXTENDED',
# Audit 04.12.2026, SC-04; 'extended' nur hinter free dl/download).
_TRAILING_TAG_RE = re.compile(
	r"\s+(?:(?:buy\s*=?\s*)?free\s*(?:dl|download)(?:\s+extended)?|out\s*now)\s*$", re.IGNORECASE)
# Werbeklammer bzw. Endsegment nur aus Werbewoertern ('[BUY = FREE DOWNLOAD
# EXTENDED]', 'FREE DL EXTENDED'; '=' faellt in normalize weg) ist ein Tag wie
# '[FREE DOWNLOAD]' (Audit 04.12.2026, SC-04, so gewollt): der
# Stream ist die kurze Fassung, die Werbung nennt den Download. 'extended' nur
# zusammen mit free/download/dl - '[Extended]' allein und '(Extended Mix)'
# bleiben Fassungsangaben.
_PROMO_WORDS = frozenset({"buy", "free", "download", "dl", "extended"})
_PROMO_FREE_WORDS = frozenset({"free", "download", "dl"})
# Mix-Arten einer kuerzeren Fassung (utils: 'short' = Short Edit/Mix, Cut,
# Single Version; 'radio' = Radio Edit).
_SHORT_MIX_TYPES = ("short", "radio")


# Genre-Anhang hinter einem Schraegstrich am Titelende ('Sweat [FREE DOWNLOAD]
# / Hard Techno Industrial'): wie '[FREE DOWNLOAD]' ein Upload-Tag ohne
# Aussage ueber die Fassung. Echtlauf-Vergleich 01.12.2026: drei von fuenf
# echten Free Downloads (Benefice 'Halloween', 'Sweat', 'Let's play') fielen
# mit Titel-Score 0.0 durch. Feste Liste statt 'alles hinter dem Strich', weil
# 'A / B' auch ein zweiter Titel sein kann: Genres der harten Tanzmusik, die
# die App vor allem sucht (Belege: 'Hard Techno', 'Industrial'; dazu die
# gaengigen Nachbarn von Techno ueber Hardstyle bis Speedcore und Drum and
# Bass). Bewusst KEIN Fassungswort (remix, edit, vip, mix, live, bootleg ...)
# und kein 'hard' allein: ein solcher Anhang bleibt Teil des Titels und laeuft
# durch die Fassungspruefung (fail-closed). Mehrwortgenres stehen hier
# normalisiert ('drum & bass' -> 'drum bass', 'hard-techno' -> 'hard techno').
_GENRE_SUFFIX_WORDS = (
	"hard techno", "hardtechno", "industrial", "techno", "schranz", "hardgroove", "hard groove",
	"acid", "rave", "hard rave", "hardcore", "hardstyle", "rawstyle", "raw", "uptempo",
	"frenchcore", "gabber", "gabba", "terror", "terrorcore", "speedcore", "hard dance",
	"hard trance", "trance", "hard house", "drum and bass", "drum n bass", "drum bass", "dnb",
)
_GENRE_SUFFIX_TEXT_RE = re.compile(
	r"^(?:" + "|".join(re.escape(w) for w in sorted(_GENRE_SUFFIX_WORDS, key=len, reverse=True)) + r")"
	r"(?:\s(?:" + "|".join(re.escape(w) for w in sorted(_GENRE_SUFFIX_WORDS, key=len, reverse=True)) + r"))*$"
)
# Nur ein freistehender Strich mit Leerraum davor UND dahinter ('Love/Hate',
# 'AC/DC' sind Titel); der Anhang selbst enthaelt keinen Strich und keine
# Klammer, und der Teil davor hat keine offene Klammer: '(Festival Mix / Hard
# Techno)' ist ein Mixname, kein Anhang (01.12.2026). Dasselbe gilt
# fuer Sternchen-Bloecke ('*Festival Mix / Hard Techno*', die _TAG_BLOCK_RE
# selbst als Klammer kennt) und geschweifte Klammern (01.12.2026).
_GENRE_SUFFIX_RE = re.compile(r"^(.*\S)\s+/{1,2}\s+([^/()\[\]{}*]+)$")


# Klammer in einem Artist-Segment ohne Aussage ueber Titel oder Fassung
# (02.12.2026; in seekfix1 fiel jede Klammer):
# Upload-Hinweis, Mitwirkender des Tracks ('(with X)', '(prod. X)') und ein
# Genre-Tag aus _GENRE_SUFFIX_WORDS. 'raw'/'acid' allein nicht: '(Raw)' kann
# eine eigene Fassung sein (fail-closed). Stil-Namen wie '(Hardstyle)' prueft
# danach same_version.
_SEGMENT_UPLOAD_HINTS = frozenset({
	"official audio", "official video", "official music video", "music video", "official visualizer",
	"visualizer", "visualiser", "lyric video", "lyrics video", "official lyric video", "lyrics",
})
_SEGMENT_CREDIT_RE = re.compile(r"^(?:with|prod\.?(?:\s+by)?|produced\s+by)\s+(.+)$", re.IGNORECASE)
_SEGMENT_AMBIGUOUS_GENRES = frozenset({"raw", "acid"})


def _brackets_closed(text: str) -> bool:
	return (text.count("(") == text.count(")") and text.count("[") == text.count("]")
			and text.count("{") == text.count("}") and text.count("*") % 2 == 0)


def _strip_genre_suffix(title: str) -> str:
	"""Titel ohne reine Genre-Anhaenge ' / Hard Techno' am Ende (auch mehrere)."""
	while True:
		m = _GENRE_SUFFIX_RE.match(title)
		if (not m or not _brackets_closed(m.group(1))
				or not _GENRE_SUFFIX_TEXT_RE.match(normalize(m.group(2)))):
			return title
		title = m.group(1)


def _has_genre_suffix(title: str) -> bool:
	return bool(title) and _strip_genre_suffix(title.strip()) != title.strip()


class _HydrationUnreadable(ValueError):
	"""window.__sc_hydration steht im Quelltext, ist aber nicht lesbar."""


def _is_promo(norm: str) -> bool:
	"""Nur Werbewoerter (SC-04); 'extended' nur mit free/download/dl."""
	words = norm.split()
	return bool(words) and all(w in _PROMO_WORDS for w in words) and (
		"extended" not in words or any(w in _PROMO_FREE_WORDS for w in words))


def _is_tag(text: str) -> bool:
	norm = normalize(text)
	return bool(_TAG_TEXT_RE.match(norm)) or _is_promo(norm)


# Fuehrender Tag-Block vor dem Artist ('FREE DOWNLOAD: Artist - Titel',
# '[FREE DL] Artist - Titel', '*FREE DOWNLOAD* ...', 'FREE DL | ...',
# '[HN042] ...'), Audit 04.12.2026, SC-02: der Artist-Strip kennt nur ein
# Praefix am Titelanfang, der Tag davor kostete den Titel (Score 0.0).
_LEADING_BLOCK_RE = re.compile(
	r"^\s*(?:\(([^()\[\]]*)\)|\[([^()\[\]]*)\]|\*+([^*]+)\*+)\s*(?:[:|]\s*|[-–—]\s+)?")
# Unverklammert nur mit Trenner (':', '|', ' - ') ...
_LEADING_TEXT_RE = re.compile(r"^\s*([^:|()\[\]*]+?)(?:\s*[:|]\s*|\s+[-–—]\s+)")
# ... oder 'FREE DOWNLOAD'/'FREE DL' ohne Trenner (wie utils._LEADING_FREE_RE).
_LEADING_FREE_TEXT_RE = re.compile(r"^\s*(free\s?(?:download|dl))\s+(?=\S)", re.IGNORECASE)
# Ein einzelnes Wort ohne Klammer kann der Titel sein ('Free - Benefice').
_LEADING_BARE_TITLE_WORDS = frozenset({"free", "download", "dl", "buy"})
# Ohne Klammer nur Download-Werbung, keine Katalognummer: 'XYZ123 - Titel'
# kann ein Artist mit Ziffern sein (fail-closed).
_LEADING_TEXT_TAG_RE = re.compile(r"^(?:free\s?(?:dl|download)(?:\s\d{4})?|out\s?now)$")


def _strip_leading_tags(title: str, spotify_title: str = "") -> str:
	"""Upload-Titel ohne fuehrende, VOLLSTAENDIG als Tag erkannte Bloecke samt
	Trenner. Unverklammert nie ein einzelnes Wort ('Free', 'Download') und
	nie ein Block, mit dem der Spotify-Titel selbst beginnt: der Titel darf
	sein Titelwort nicht verlieren (SC-02)."""
	if not title:
		return title
	sp = normalize(spotify_title or "")
	out = title
	while True:
		m = _LEADING_BLOCK_RE.match(out)
		if m and _is_tag(next(g for g in m.groups() if g is not None)):
			rest = out[m.end():]
		else:
			m = next((m for m in (rx.match(out) for rx in (_LEADING_TEXT_RE, _LEADING_FREE_TEXT_RE))
					  if m and (_LEADING_TEXT_TAG_RE.match(normalize(m.group(1)))
								or _is_promo(normalize(m.group(1))))), None)
			if not m:
				break
			tag = normalize(m.group(1))
			if tag in _LEADING_BARE_TITLE_WORDS or sp == tag or sp.startswith(tag + " "):
				break
			rest = out[m.end():]
		if not rest.strip():
			break
		out = rest.lstrip()
	return out


def _strip_tags(title: str, genre_suffix: bool = True) -> str:
	"""Upload-Titel ohne reine Tag-Klammern und ohne nachgestellte
	Tag-Segmente bzw. ein freistehendes 'FREE DL' am Ende — und (genre_suffix)
	ohne reinen Genre-Anhang ' / Hard Techno' am Ende. genre_suffix=False, wenn
	der Spotify-Titel selbst einen solchen Anhang traegt: dann bleibt der
	Vergleich wie bisher."""
	if not title:
		return title
	out = _TAG_BLOCK_RE.sub(
		lambda m: "" if _is_tag(next(g for g in m.groups() if g is not None)) else m.group(0),
		title,
	).strip()
	if genre_suffix:
		out = _strip_genre_suffix(out)
	parts = _SEGMENT_SPLIT_RE.split(out)
	while len(parts) >= 3 and (not parts[-1].strip() or _is_tag(parts[-1])):
		del parts[-2:]
	out = _TRAILING_TAG_RE.sub("", "".join(parts)).strip()
	if genre_suffix:
		out = _strip_genre_suffix(out)
	return out or title.strip()


class SoundCloudSearch:
	"""
	Sucht auf SoundCloud nach einem Track und prüft ob ein Free Download verfügbar ist.

	Args:
		log: Logging-Callback. Wenn None, kein Output.
		spotify_len: Laenge des Spotify-Tracks in Sekunden. Ein Upload, der
			nachweislich kuerzer ist, gilt nicht als Download (Teaser, Short
			Edit, Go+-Vorschau). None = Laenge unbekannt, wie bisher.
	"""

	# Kuerzer als die Spotify-Laenge um mehr als diese Sekunden = andere
	# (kuerzere) Fassung. Gleich lang bleibt ein Fund (Free Download statt
	# laenger, siehe extended_finder._save_result).
	_LEN_TOLERANCE = 5
	# Warten auf das per JS gerenderte Markup: erst 3 s wie bisher, dann bis
	# zu so viele weitere Abfragen im Sekundentakt.
	_RENDER_POLLS = 7

	def __init__(self, log=None, spotify_len=None):
		self._log = log or (lambda _: None)
		self._spotify_len = spotify_len
		# True wenn die Suche transient fehlschlug (Selenium-Slot-Timeout,
		# Driver-Crash, Netz). Der Finder schreibt einen so fehlgeschlagenen
		# Track NICHT dauerhaft in die Skip-Liste.
		self.errored: bool = False
		# Exakte Gate-URL (z.B. Hypeddit), wenn der SoundCloud-Track seinen
		# Free Download ueber ein externes Gate anbietet. SoundCloud kennt die
		# praezise Gate-URL (purchase_url) — viel zuverlaessiger als die
		# DDG-Discovery der HypedditSearch. Der Finder liest das nach der Suche.
		self.gate_url: str | None = None
		# Dauer des gefundenen Uploads in Sekunden (Audit 04.12.2026, SC-05):
		# None, wenn unbekannt (kein Dauerfeld, Button-Fallback) oder kein Fund.
		# Der Finder vergleicht sie mit der Spotify-Laenge (Marker gruen/gelb).
		self.found_len: int | None = None
		self._dl_len: int | None = None
		# Ein Firefox je Kandidat statt zwei (Audit 30.11.2026, soundcloud.py:171):
		# waehrend find_download behaelt _parse_page seinen Treiber hier, und der
		# erste Versuch von _check_download uebernimmt ihn (laedt die Trackseite
		# darin neu). Ein nicht uebernommener Treiber wird vor dem naechsten
		# Kandidaten bzw. am Ende von find_download beendet.
		self._hold_page_driver: bool = False
		self._page_driver = None

	# ==============================
	# PUBLIC
	# ==============================

	def find_download(self, spotify_artist: str, spotify_title: str, *, all_artists=None) -> str | None:
		"""
		Sucht auf SoundCloud nach einem passenden Track mit Download.

		Args:
			all_artists: komplette Artist-Liste des Quell-Tracks (Collabs wie
				"Benefice & Enfor - Halloween" oder Upload auf dem Account des
				Co-Artists). None = nur der Erst-Artist zaehlt (Altverhalten).

		Returns:
			SoundCloud-URL wenn Download gefunden, sonst None.
		"""
		self.errored = False
		self.gate_url = None
		self.found_len = None
		# _search re-raised bei endgueltigem Selenium-Fehlschlag (_fetch_search_links).
		# Hier abfangen + errored setzen, statt die Exception bis in den Finder
		# durchzureichen — so laufen die nachfolgenden Shops (Hypeddit/Beatport)
		# noch und der Track wird nicht als kompletter Fehler abgebrochen.
		try:
			sc_urls = self._search(spotify_artist, spotify_title)
		except Exception as e:
			self._log(t("SoundCloud Search-Fehler: {err}").format(err=e))
			self.errored = True
			return None

		self._hold_page_driver = True
		try:
			return self._scan_candidates(sc_urls, spotify_artist, spotify_title, all_artists)
		finally:
			self._hold_page_driver = False
			self._release_page_driver()

	# ==============================
	# PRIVATE
	# ==============================

	def _scan_candidates(self, sc_urls, spotify_artist: str, spotify_title: str, all_artists) -> str | None:
		"""Kandidaten der Reihe nach pruefen (Trackseite, Filter, Download)."""
		for sc_url in sc_urls:
			# Treiber eines verworfenen Vorgaengers (Filter, kein Download-Check)
			# nicht bis zum Ende von find_download halten.
			self._release_page_driver()
			# Stop (ExtendedFinder.stop -> cancel_pending_waits): keine weiteren
			# Firefox-Starts fuer die restlichen Kandidaten, kein Nachzuegler-Fund
			# (Audit 30.11.2026). errored: der Track gilt als nicht
			# fertig gesucht, nicht als 'nichts gefunden'.
			if self._stopped():
				return None
			try:
				sc_title, sc_artist = self._parse_page(sc_url)
			except Exception as e:
				# Ein flakiger Kandidat darf die restlichen nicht abbrechen.
				self._log(t("SoundCloud Parse-Fehler ({url}): {err}").format(url=sc_url, err=e))
				self.errored = True
				continue
			self._log(f"SC Title: {sc_title}")
			self._log(f"SC Artist: {sc_artist}")

			sp_norm = normalize(spotify_title)
			# Artist-Praefix und reine Tags ('[FREE DL]', '[OUT NOW]', '[HN042]')
			# weg, bevor Titel, Fassung und Remix geprueft werden.
			# Genre-Anhang ('/ Hard Techno') nur weg, wenn Spotify keinen traegt.
			genre_suffix = not _has_genre_suffix(spotify_title)
			# Fuehrende Tags VOR dem Artist-Strip (SC-02).
			sc_title_lead = _strip_leading_tags(sc_title, spotify_title)
			sc_title_stripped = _strip_tags(
				self._strip_artist_from_title(sc_title_lead, spotify_artist, all_artists), genre_suffix)
			sp = normalize(clean_base_title(spotify_title))
			sc = normalize(clean_base_title(sc_title_stripped))
			self._log(f"SC title stripped: {sc_title_stripped}")
			# Fuer Ausschlusswoerter und Fassung zaehlt nur der Titel: ein
			# Artist-Segment ('Voila - Radio Killer', 'Be Free - Live Element')
			# ist kein Zusatz.
			sc_version = self._drop_artist_segments(sc_title_stripped, spotify_artist, all_artists)

			# Ausschlusswoerter auf dem artist-bereinigten Titel, gezaehlt gegen
			# den Spotify-Titel: frueher lief die Pruefung
			# auf dem vollen Titel, und 'Radio Killer - Voila' war verboten.
			word = _bad_word(normalize(sc_version), sp_norm)
			if word:
				self._log(f"BAD WORD: {word}")
				continue

			# Leerer Basistitel ist nie ein Titel-Match (utils.base_title_ratio).
			score = base_title_ratio(sp, sc)
			numbers_ok = self._numbers_ok(sp, sc_title_stripped)
			# Auch ersten Segment vor " - " prüfen ("Titel - Artist | FREE DL" Format).
			# Nur wenn ALLES dahinter Artist bzw. Collab-Credit ist (reine Tags
			# sind schon weg): sonst galt 'Halloween - Part 2', '- VIP',
			# '- Medley' oder 'Halloween - Thriller (Mashup)' als 'Halloween'
			# (Audit 30.11.2026). Kostet Uploads 'Titel - Label'.
			for sep in (" - ", " – "):
				if sep in sc_title_stripped:
					sc_first_raw, rest = sc_title_stripped.split(sep, 1)
					sc_first = normalize(clean_base_title(sc_first_raw))
					first_score = base_title_ratio(sp, sc_first)
					if first_score > score and self._only_artists(rest, spotify_artist, all_artists):
						score = first_score
						numbers_ok = self._numbers_ok(sp, sc_first_raw)
					break
			self._log(f"SC Title score: {score}")
			# Zahlen-Tokens der gewerteten Variante muessen identisch sein
			# ('2k26' != '2k20', utils.numeric_tokens_match).
			if score < 85 or not numbers_ok:
				self._log(t("SoundCloud: Titel passt nicht"))
				continue

			artist_ok = (
				self._title_contains_artist(sc_title_lead, spotify_artist, all_artists)
				or self._artist_matches(sc_artist, spotify_artist, all_artists)
			)
			if not artist_ok:
				self._log(t("SoundCloud: Artist passt nicht"))
				continue

			# Dieselbe Fassung (utils.same_version): Nightcore/Bass Boosted/
			# Pitched/TikTok, VIP/Part 2/Reprise/Mashup/Edit-Namen
			# sind andere Fassungen. Eine kuerzere Mix-Art (Short
			# Edit, Cut, Single Version, Radio Edit) nur, wenn Spotify selbst
			# eine kurze Fassung ist — mix_types_compatible(None, 'short') ist
			# True, die Kurzfassung galt als Fund.
			sp_mix = extract_mix_type(spotify_title)
			if not same_version(spotify_title, sc_version, spotify_first=True) or (
				extract_mix_type(sc_version) in _SHORT_MIX_TYPES and sp_mix not in _SHORT_MIX_TYPES
			):
				self._log(t("SoundCloud: andere Fassung"))
				continue

			if not remix_status_matches(spotify_title, _strip_tags(sc_title_lead, genre_suffix), "soundcloud"):
				self._log(t("SoundCloud: Remix passt nicht"))
				continue

			self._log("FILTERS PASSED")
			if self._stopped():
				return None

			# Gate-Links (Hypeddit/Toneden/…) werden in _check_download anhand der
			# purchase_url gefiltert (return None) — der hier zurueckgegebene `dl`
			# ist immer eine soundcloud.com-URL, daher waere ein GATE_DOMAINS-Check
			# auf `dl` wirkungslos.
			prev_gate = self.gate_url
			dl = self._check_download(sc_url)
			# Stop waehrend der Pruefung: kein Nachzuegler-Fund (Gegenpruefung
			# 01.12.2026) — der Finder prueft vor dem Entfernen nicht.
			if self._stopped():
				return None
			if not dl:
				if self.gate_url and self.gate_url != prev_gate:
					# Kein DIREKTER SoundCloud-Download, aber ein externes
					# Free-Download-Gate erkannt und seine exakte URL gemerkt —
					# die Hypeddit-Stufe uebernimmt sie (kein Fehlschlag).
					self._log(t("SoundCloud: kein direkter Download — Free-Download-Gate erkannt, an Hypeddit übergeben"))
				else:
					self._log(t("SoundCloud: kein Download"))
				continue

			self._log(f"SoundCloud Download: {dl}")
			self.found_len = self._dl_len
			return dl

		return None

	def _release_page_driver(self) -> None:
		"""Gehaltenen Trackseiten-Treiber (falls da) beenden."""
		driver, self._page_driver = self._page_driver, None
		safe_quit_driver(driver)

	def _stopped(self) -> bool:
		"""Finder gestoppt? Dann errored setzen (Track nicht fertig gesucht)."""
		if not _STOP_WAITING.is_set():
			return False
		self._log(t("SoundCloud: abgebrochen (Stop)"))
		self.errored = True
		return True

	@staticmethod
	def _is_artist_segment(seg: str, spotify_artist: str, all_artists=None) -> bool:
		"""Ist ein Titel-Segment der Artist bzw. ein Collab-Credit des Tracks?"""
		seg = seg.strip()
		if not seg:
			return False
		names = [spotify_artist] + [a for a in (all_artists or []) if a]
		return any(artist_names_match(a, seg, spotify_first=True) for a in names) or _is_collab_credit(seg, all_artists)

	def _only_artists(self, rest: str, spotify_artist: str, all_artists=None) -> bool:
		"""Besteht der Rest hinter dem ersten Segment nur aus Artist- bzw.
		Collab-Segmenten ('Benefice', 'Benefice | Enfor') oder einer reinen
		Mix-Angabe ('Extended Mix', Gegenpruefung 01.12.2026)?
		Eine Klammer im Segment zaehlt nur, wenn clean_base_title von ihr
		etwas uebrig laesst ('feat. X (Kicks Only)', '(2024)'): dann traegt das
		Segment Titel. Vorher fiel jede Klammer pauschal, 'feat. X (Kicks
		Only)' wurde leer und galt als Credit (02.12.2026). Mix-
		Angaben, Remix und Laenderkuerzel ('(UA)') prueft die Fassungs- und
		Remix-Pruefung danach (sc_version behaelt das Mix-Segment)."""
		return all(self._artist_or_mix_segment(s, spotify_artist, all_artists)
				   for s in _SEGMENT_SPLIT_RE.split(rest)[::2])

	def _artist_or_mix_segment(self, seg: str, spotify_artist: str, all_artists=None) -> bool:
		"""Artist-/Credit-Segment oder reine Mix-Angabe, Klammern ohne Zusatz."""
		bare = _SEGMENT_BRACKET_RE.sub(" ", seg)
		# Ein Segment nur aus Credit-Klammern ('(feat. X)') ist ein Credit-
		# Segment wie 'feat. X' (seekfix1 fand es; 02.12.2026).
		# Andere Klammern allein ('(Extended Mix)', '(UA)') nicht: das waere ein
		# neuer Fundweg.
		only_credit = not bare.strip() and all(
			not strip_credit(f"({inner})") for inner in _SEGMENT_BRACKET_RE.findall(seg))
		# Eine Laenderkuerzel-Klammer gehoert zum Namen: 'dBL (UK)' ist fuer
		# Spotify 'DBL' ein anderer Act (Richtungsregel). Vorher fiel sie vor
		# dem Artist-Vergleich weg, 'Faith - dBL (UK)' galt als Artist-
		# Segment 'dBL' (Audit 04.12.2026, vierte Welle).
		named = _SEGMENT_BRACKET_RE.sub(
			lambda m: f" {m.group(1)} " if m.group(1).strip() in _CREDIT_COUNTRY_CODES else " ", seg)
		if not (self._is_artist_segment(named, spotify_artist, all_artists)
				or (bare.strip() and not normalize(clean_base_title(bare)))
				or only_credit):
			return False
		return not any(
			normalize(clean_base_title(f"x ({inner})")) != "x"
			and not self._neutral_bracket(inner, spotify_artist, all_artists)
			for inner in _SEGMENT_BRACKET_RE.findall(seg)
			if inner.strip() not in _CREDIT_COUNTRY_CODES
		)

	def _neutral_bracket(self, inner: str, spotify_artist: str, all_artists=None) -> bool:
		"""Klammer eines Artist-Segments ohne Aussage ueber Titel oder Fassung:
		Upload-Hinweis, Tag, Genre-Tag oder ein Mitwirkender des Tracks."""
		low = normalize(inner)
		if low in _SEGMENT_UPLOAD_HINTS or _is_tag(inner):
			return True
		if _GENRE_SUFFIX_TEXT_RE.match(low) and low not in _SEGMENT_AMBIGUOUS_GENRES:
			return True
		m = _SEGMENT_CREDIT_RE.match(inner.strip())
		return bool(m) and self._is_artist_segment(m.group(1), spotify_artist, all_artists)

	def _drop_artist_segments(self, title: str, spotify_artist: str, all_artists=None) -> str:
		"""Titel ohne Segmente hinter dem ersten, die nur der Artist bzw. ein
		Collab-Credit sind ('Voila - Radio Killer' -> 'Voila')."""
		parts = _SEGMENT_SPLIT_RE.split(title or "")
		out = parts[:1]
		for i in range(1, len(parts) - 1, 2):
			if not self._is_artist_segment(parts[i + 1], spotify_artist, all_artists):
				out += parts[i:i + 2]
		return "".join(out)

	def _search(self, spotify_artist: str, spotify_title: str) -> list[str]:
		# Anfrage OHNE Fassungszusatz (utils.search_base_title), wie Hardtunes
		# und Bandcamp: 'UMEK gatex 25y remaster' lieferte echt 0 Treffer,
		# 'UMEK gatex' 10 (04.12.2026 gemessen); die
		# leere Seite galt als "keine Treffer" und der Track kam auf die
		# Skip-Liste. Nur die Anfrage: Titel, Fassung und Remix prueft
		# _scan_candidates weiter mit clean_base_title/same_version.
		base_title = search_base_title(spotify_title)
		# Suchanfrage mit dem Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
		remix_author = search_remix_author(spotify_title)
		# quote statt nur Leerzeichen ersetzen: ein '&' im Artist ('Gizmo & Mac')
		# schnitt die Suche sonst auf q='Gizmo ' ab (Audit 30.11.2026, Nachtrag 1).
		if remix_author:
			query = quote(f"{spotify_artist} {base_title} {remix_author} remix", safe="")
		else:
			query = quote(f"{spotify_artist} {base_title}", safe="")
		url = "https://soundcloud.com/search/sounds?q=" + query
		self._log(f"SOUNDCLOUD SEARCH: {url}")

		links = self._fetch_search_links(url)

		# Fallback: Artist-Name ohne Sonderzeichen (z.B. "Mr.Techno" → "Mr Techno")
		# hilft wenn SC-Username abgekürzt ist (z.B. "mrtchno")
		clean_artist = " ".join(normalize_artist_name(spotify_artist).replace(".", " ").split())
		if remix_author:
			query_clean = quote(f"{clean_artist} {base_title} {remix_author} remix", safe="")
		else:
			query_clean = quote(f"{clean_artist} {base_title}", safe="")
		# Nur bei echter Abweichung: normalize_artist_name schreibt klein, und
		# die SoundCloud-Suche unterscheidet keine Gross-/Kleinschreibung —
		# sonst lief dieselbe Suche zweimal (Gegenpruefung 01.12.2026).
		if query_clean.lower() != query.lower():
			url_fallback = "https://soundcloud.com/search/sounds?q=" + query_clean
			self._log(f"SOUNDCLOUD FALLBACK SEARCH: {url_fallback}")
			links |= self._fetch_search_links(url_fallback)

		ordered = self._rank_links(links, spotify_title)
		self._log("SOUNDCLOUD FOUND:")
		for l in ordered:
			self._log(f"  {l}")
		return ordered

	@staticmethod
	def _rank_links(links, spotify_title: str) -> list[str]:
		"""Links mit Titelwoertern (mind. 3 Zeichen) im Pfad zuerst, sonst
		alphabetisch (Audit 04.12.2026, SC-06: jeder Kandidat kostet einen
		Seitenaufruf, die Reihenfolge einer Menge war zufaellig). NUR
		sortieren, nichts verwerfen: SoundCloud kuerzt Links
		('warp-brothers-flymeon-phat') und behaelt sie nach einer Umbenennung -
		ein gekuerztes Wort zaehlt deshalb als Treffer, ein Link ohne jedes
		Titelwort kommt nur nach hinten."""
		words = {w for w in normalize(clean_base_title(spotify_title)).split() if len(w) >= 3}

		def hits(url: str) -> int:
			slug = normalize(urlparse(url).path.replace("-", " ").replace("_", " "))
			tokens = slug.split()
			compact = "".join(tokens)
			return sum(1 for w in words if w in compact
					   or any(len(tok) >= 3 and w.startswith(tok) for tok in tokens))

		return sorted(links, key=lambda u: (-hits(u), u))

	def _fetch_search_links(self, url: str) -> set:
		"""Track-Links einer Suche. Leer nur, wenn die Seite SoundClouds
		Leer-Hinweis traegt; eine gerenderte Seite ohne Treffer und ohne Hinweis
		wirft in _wait_for_search_links und wird wie jeder Fehlschlag einmal
		frisch geladen, danach errored (Audit 04.12.2026)."""
		return self._load_search_links(url)

	def _load_search_links(self, url: str) -> set:
		# Wie _check_download zwei Versuche: ein einzelner Firefox-Start kann
		# transient mit "Process unexpectedly closed with status 0" sterben
		# (z.B. wenn parallel ein anderes Firefox-Fenster hochkommt). Frueher
		# riss so ein Hiccup den ganzen Track in den Fehler-Zweig. Bei
		# endgueltigem Fehlschlag reichen wir die Exception weiter, damit der
		# Track wie bisher als Fehler zaehlt (statt still in die Skip-Liste).
		links = set()
		last_exc = None
		for attempt in range(2):
			driver = None
			try:
				driver = make_firefox_driver()
				driver.set_page_load_timeout(20)
				driver.get(url)
				return self._wait_for_search_links(driver)
			except Exception as e:
				last_exc = e
				self._log(f"SC SEARCH ERROR attempt {attempt + 1}: {e}")
				# Stop: kein zweiter Firefox (Gegenpruefung 01.12.2026).
				if _STOP_WAITING.is_set():
					raise
			finally:
				safe_quit_driver(driver)
		if last_exc is not None:
			raise last_exc
		return links

	# Erster Pfadteil von Links, die nur eine fertig gerenderte SoundCloud-Seite
	# traegt (Kopfleiste, Such-Reiter) — eine Captcha-/Consent- oder leere
	# Seite hat keine davon.
	_APP_ROUTES = frozenset({"discover", "feed", "upload", "you", "search", "stream"})

	# Leer-Hinweis einer Suche ohne Ergebnis ("Sorry we didn't find any
	# results for ..."): ueber die Klasse, nicht den Text. Echt gemessen am
	# 04.12.2026 (vier leere Suchen, Browser auf Englisch und Deutsch): die
	# Seite traegt div.searchList__empty mit zwei p.searchList__emptyText, ab
	# der ersten Abfrage (3,6-4,4 s) durchgehend; auf sechs Trefferseiten
	# steht keins davon. Vorlagen: tests/fixtures/soundcloud/. Trifft keine
	# Klasse (Seite umgebaut), gilt eine leere Suche als errored (Fail-closed:
	# kein Skip-Listen-Eintrag, der Track laeuft neu).
	_EMPTY_SEARCH_CSS = ".searchList__empty, .searchList__emptyText, .emptyNetworkPage"

	@staticmethod
	def _pause(seconds: float) -> None:
		"""Auf die Seite warten; nach einem Stop nicht weiter warten, sondern
		werfen (Gegenpruefung 01.12.2026: je Seite bis zu 10 s)."""
		time.sleep(seconds)
		if _STOP_WAITING.is_set():
			raise RuntimeError(t("SoundCloud: abgebrochen (Stop)"))

	def _wait_for_search_links(self, driver) -> set:
		"""Track-Links der Suchseite. Wartet, bis Treffer da sind; zeigt die
		Seite auch danach keine, gilt sie nur als 'keine Treffer', wenn sie
		gerendert wurde UND SoundClouds Leer-Hinweis traegt — sonst Exception
		(-> errored). Frueher zaehlte eine nach festen 3 s noch leere oder
		gesperrte Seite als 'kein Treffer' und der Track kam in die Skip-Liste
		(Audit 30.11.2026); ebenso eine gerenderte Seite, deren
		Trefferliste nicht lud (Audit 04.12.2026)."""
		self._pause(3)
		rendered = False
		found = set()
		empty_seen = False
		for poll in range(self._RENDER_POLLS + 1):
			if poll:
				self._pause(1)
			links = set()
			for a in driver.find_elements(By.TAG_NAME, "a"):
				href = a.get_attribute("href")
				if not href:
					continue
				if self._is_valid_track_url(href):
					links.add(href.split("?")[0])
				elif "soundcloud.com" in href:
					first = urlparse(href).path.strip("/").split("/")[0]
					rendered = rendered or first in self._APP_ROUTES
			# Erst zurueck, wenn eine weitere Abfrage nichts Neues bringt: eine
			# halb gerenderte Liste lieferte sonst still nur die ersten Links
			# (Audit 04.12.2026). Kostet eine Abfrage (1 s) mehr.
			if found and links <= found:
				return found
			found |= links
			# Leer-Hinweis in zwei Abfragen hintereinander und kein Treffer:
			# die Suche ist leer — nicht die restlichen Sekunden absitzen (eine
			# leere Suche kostete 10 s, so 4 s). Ein einzelnes Aufblitzen des
			# Hinweises reicht nicht.
			if rendered and not found:
				empty = bool(driver.find_elements(By.CSS_SELECTOR, self._EMPTY_SEARCH_CSS))
				if empty and empty_seen:
					return set()
				empty_seen = empty
		if found:
			return found
		if rendered and driver.find_elements(By.CSS_SELECTOR, self._EMPTY_SEARCH_CSS):
			return set()
		if rendered:
			raise RuntimeError(t("SoundCloud-Suchseite ohne Treffer und ohne Leer-Hinweis"))
		raise RuntimeError(t("SoundCloud-Suchseite nicht gerendert oder gesperrt"))

	def _check_download(self, track_url: str) -> str | None:
		self._log(f"SC CHECK DOWNLOAD: {track_url}")
		for attempt in range(2):
			driver = None
			self._dl_len = None
			try:
				# Erster Versuch: den Treiber der Trackseite uebernehmen, falls
				# _parse_page ihn gehalten hat — get + Warten + Lesen wie mit
				# eigenem Firefox. Der Wiederholungsversuch startet neu.
				driver, self._page_driver = self._page_driver, None
				if driver is None:
					driver = make_firefox_driver()
				driver.set_page_load_timeout(25)
				driver.get(track_url)
				self._pause(3)

				page_source = driver.page_source
				# Hydration da, aber nicht lesbar: erst der Button-Fallback,
				# danach Fehler statt 'kein Free Download' (Gegenpruefung
				# 01.12.2026).
				unreadable = None
				try:
					sound = self._get_sound_data(page_source)
				except _HydrationUnreadable as e:
					sound, unreadable = None, e

				if sound:
					downloadable = sound.get("downloadable", False)
					has_dl_left = sound.get("has_downloads_left", False)
					purchase_title = (sound.get("purchase_title") or "").lower()
					purchase_url = sound.get("purchase_url") or ""
					self._log(f"SC: downloadable={downloadable}, has_downloads_left={has_dl_left}, purchase_title={purchase_title!r}")

					# Nachweislich kuerzer als der Spotify-Track: Teaser, Short
					# Edit, Vorschau — kein Download dieses Tracks und auch kein
					# Gate fuer Hypeddit (Audit 30.11.2026, extended_finder.py:983).
					# Ohne Dauerfeld oder Spotify-Laenge wie bisher.
					dur_ms = sound.get("full_duration") or sound.get("duration")
					if isinstance(dur_ms, (int, float)) and not isinstance(dur_ms, bool) and dur_ms > 0:
						# Ganze Sekunden, abgeschnitten wie die Spotify-Laenge im
						# Finder (int(duration_ms / 1000)): gerundet stand ein
						# gleich langer Upload gruen als laenger ('133s -> 134s'
						# fuer 133,882 s gegen 133 s, Audit 04.12.2026, M-SC05).
						# Nur Anzeige/Marker; entschieden wird mit dur_ms.
						self._dl_len = int(dur_ms / 1000)
					if (
						isinstance(self._spotify_len, (int, float)) and self._spotify_len > 0
						and isinstance(dur_ms, (int, float)) and dur_ms > 0
						and dur_ms / 1000 < self._spotify_len - self._LEN_TOLERANCE
					):
						self._log(t("SoundCloud: Upload kürzer als das Original ({sc}s < {sp}s)").format(
							sc=int(dur_ms / 1000), sp=self._spotify_len))
						return None

					# Obergrenze wie in den anderen Shops (utils.exceeds_max_len,
					# Audit 04.12.2026, QU-05): ein Upload mit dem Titel des Tracks,
					# der laenger ist als das 2,5-fache bzw. Original + 10 Minuten,
					# ist ein Set oder Album-Stream - kein Download dieses Tracks
					# und kein Gate fuer Hypeddit. Ohne Dauerfeld oder
					# Spotify-Laenge wie bisher.
					if (
						isinstance(self._spotify_len, (int, float)) and self._spotify_len > 0
						and isinstance(dur_ms, (int, float)) and not isinstance(dur_ms, bool)
						and exceeds_max_len(self._spotify_len, dur_ms / 1000)
					):
						# Aufgerundet: abgeschnitten nannte das Log fuer 810,999 s
						# genau die erlaubte Grenze (810 s bei 210 s Spotify-Laenge,
						# Audit 04.12.2026). Nur die Anzeige.
						self._log(t("SoundCloud: Upload zu lang ({sc}s) -> kein Download dieses Tracks").format(
							sc=math.ceil(dur_ms / 1000)))
						return None

					# Direkter SoundCloud-Download (downloadable=True + Downloads verfügbar)
					if downloadable and has_dl_left:
						self._log(t("SoundCloud: direkter Free Download bestaetigt"))
						return track_url

					# Gate-Domain (Hypeddit/Toneden/…) als externer "Download":
					# dafuer existiert die dedizierte HypedditSearch-Stufe — hier
					# ablehnen, damit der extended_finder dorthin durchfaellt statt
					# nur einen Browser-Tab zu oeffnen.
					if purchase_url and any(gate in purchase_url.lower() for gate in GATE_DOMAINS):
						gate = next(g for g in GATE_DOMAINS if g in purchase_url.lower())
						# Die purchase_url IST die exakte Gate-URL. Fuer den Finder
						# merken — sie ist zuverlaessiger als HypedditSearchs
						# DDG-Discovery, die genau diese Seite oft gar nicht
						# indexiert (siehe Trypdø - The Cult). Wir lehnen hier
						# weiterhin ab (return None), damit der Track die dedizierte
						# Hypeddit-Stufe durchlaeuft — die nutzt jetzt bevorzugt
						# diese exakte URL (resolve_gate_url) statt nur zu suchen.
						self.gate_url = purchase_url
						self._log(t("SoundCloud: Gate erkannt ({gate}) — Gate-URL gemerkt: {url}").format(
						gate=gate, url=purchase_url))
						return None

					# Externer Free-Download-Link (z.B. Toneden-Gate mit "Free Download"-Titel)
					# Nur akzeptieren wenn "free" explizit im Titel steht -- "download" allein bedeutet oft Kauf
					BUY_TERMS_TITLE = ("buy", "purchase", "shop", "kaufen", "beatport", "juno")
					if purchase_url and "free" in purchase_title:
						if not any(b in purchase_title for b in BUY_TERMS_TITLE):
							self._log(t("SoundCloud: externer Free-Download via purchase_title={title}").format(
						title=repr(purchase_title)))
							return track_url

					# Fallback: Track-Titel enthält "free dl" / "free download" → purchase_url akzeptieren
					# (manche Artists setzen purchase_title nur auf "Download", aber der Titel zeigt "[FREE DL]")
					if purchase_url and not any(b in purchase_title for b in BUY_TERMS_TITLE):
						track_title = (sound.get("title") or "").lower()
						if any(tag in track_title for tag in ("free dl", "free download")):
							self._log(t("SoundCloud: Free-Download erkannt via Track-Titel ({title})").format(
						title=repr(track_title)))
							return track_url

					self._log(t("SoundCloud: kein Free Download in hydration"))
					return None

				# Fallback falls hydration nicht parsebar: sichtbarer Free-Download-Button
				self._log(t("SoundCloud: hydration nicht parsebar, prüfe Buttons"))
				BUY_TERMS = ("buy", "purchase", "shop", "kaufen")
				for el in driver.find_elements(By.XPATH, "//a | //button"):
					try:
						txt = (el.text or "").lower()
						aria = (el.get_attribute("aria-label") or "").lower()
						combined = txt + " " + aria
						if any(term in combined for term in ("free dl", "free download")):
							if not any(bad in combined for bad in BUY_TERMS):
								self._log("FOUND FREE DOWNLOAD BUTTON (FALLBACK)")
								return track_url
					except:
						pass

				# Ganz ohne Hydration-Skript ist die Seite nicht geladen oder
				# gesperrt (Challenge, Redesign) — kein Beleg fuer 'kein
				# Download'. Werfen -> zweiter Versuch, danach errored statt
				# Skip-Liste (Audit 30.11.2026, Nachtrag 2).
				if "__sc_hydration" not in page_source:
					raise RuntimeError(t("SoundCloud-Trackseite ohne Hydration-Daten (nicht geladen oder gesperrt)"))
				if unreadable is not None:
					raise RuntimeError(t("SoundCloud-Trackseite: Hydration-Daten nicht lesbar ({err})").format(err=unreadable))
				self._log(t("SoundCloud: kein Free Download erkannt"))
				return None

			except Exception as e:
				self._log(f"SC ERROR attempt {attempt + 1}: {e}")
				# Stop: kein zweiter Firefox und kein Nachzuegler-Fund
				# (Gegenpruefung 01.12.2026).
				if self._stopped():
					return None
				if attempt == 1:
					# Transienter Fehler (Slot-Timeout, Driver-Crash, Netz) —
					# NICHT als "kein Download" werten, sonst schreibt der
					# Finder den Track dauerhaft in die Skip-Liste.
					self.errored = True
					return None
			finally:
				safe_quit_driver(driver)

	def _get_sound_data(self, page_source: str) -> dict | None:
		"""
		Parst window.__sc_hydration und gibt die Daten des Haupttracks (hydratable='sound') zurück.
		"""
		idx = page_source.find("window.__sc_hydration =")
		if idx == -1:
			idx = page_source.find("window.__sc_hydration=")
		if idx == -1:
			self._log(t("SC HYDRATION: window.__sc_hydration nicht gefunden"))
			return None
		# Direkt hinter '=' muss die Liste stehen; frueher wurde das naechste
		# '[' irgendwo auf der Seite gesucht und ein Lesefehler still zu None
		# ('kein Free Download', Skip-Liste). Jetzt: werfen.
		bracket_idx = page_source.index("=", idx) + 1
		while bracket_idx < len(page_source) and page_source[bracket_idx].isspace():
			bracket_idx += 1
		if not page_source.startswith("[", bracket_idx):
			raise _HydrationUnreadable("no JSON list after window.__sc_hydration")
		try:
			decoder = json.JSONDecoder()
			hydration, _ = decoder.raw_decode(page_source, bracket_idx)
		except (json.JSONDecodeError, ValueError) as e:
			self._log(f"SC HYDRATION: JSON parse error: {e}")
			raise _HydrationUnreadable(f"JSON parse error: {e}") from e
		for item in hydration:
			if isinstance(item, dict) and item.get("hydratable") == "sound":
				data = item.get("data", {})
				if isinstance(data, dict):
					return data
		return None

	def _parse_page(self, url: str) -> tuple[str, str]:
		driver = None
		try:
			driver = make_firefox_driver()
			driver.set_page_load_timeout(25)
			driver.get(url)
			self._pause(3)

			# Auf den Titel warten; fehlt er auch dann, ist die Seite nicht
			# gerendert oder gesperrt: Exception -> errored im Aufrufer statt
			# 'Titel passt nicht' und Skip-Liste (Audit 30.11.2026).
			title = ""
			for poll in range(self._RENDER_POLLS + 1):
				if poll:
					self._pause(1)
				try:
					title = driver.find_element(By.TAG_NAME, "h1").text.strip()
				except Exception:
					title = ""
				if title:
					break
			if not title:
				raise RuntimeError(t("SoundCloud-Trackseite ohne Titel (h1) — nicht gerendert oder gesperrt"))

			artist = ""
			try:
				artist_el = driver.find_element(By.XPATH, "//h1/following::a[1]")
				artist = artist_el.text.strip()
			except:
				pass

			# In find_download bleibt der Treiber fuer _check_download offen.
			if self._hold_page_driver:
				self._release_page_driver()
				self._page_driver, driver = driver, None
			return title, artist
		finally:
			safe_quit_driver(driver)

	@staticmethod
	def _is_valid_track_url(url: str) -> bool:
		if not url or "soundcloud.com" not in url:
			return False
		url = url.replace("m.soundcloud.com", "soundcloud.com")
		parts = urlparse(url).path.strip("/").split("/")
		if len(parts) != 2:
			return False
		bad = {
			"search", "tags", "charts", "pages", "you", "discover",
			"feed", "jobs", "settings", "upload", "logout", "login",
			"getstarted", "company",
		}
		# Profil-Reiter eines Uploaders sind keine Tracks (Audit
		# 30.11.2026) — jeder kostete einen Firefox-Start.
		profile_tabs = {
			"sets", "tracks", "likes", "reposts", "albums", "popular-tracks",
			"followers", "following", "comments",
		}
		return parts[0] not in bad and parts[1] not in bad and parts[1] not in profile_tabs

	def _title_contains_artist(self, sc_title: str, spotify_artist: str, all_artists=None) -> bool:
		"""Prueft, ob ein SEGMENT des SC-Titels ('Artist - Titel',
		'Titel - Artist | FREE DL') dem gesuchten Artist entspricht.
		Frueher Substring/token_set_ratio gegen den GANZEN Titel — dadurch
		passierte ein fremder Artist, dessen Name den gesuchten als Token
		enthaelt ('Mbk Heem - Paranoia' bei Suche nach 'MBK', Vorfall
		2026-08-30). Jetzt Subset-sicher pro Segment."""
		if not sc_title:
			return False
		segments = re.split(r"\s+[-–|]\s+", sc_title)
		if any(
			artist_names_match(spotify_artist, seg, spotify_first=True)
			for seg in segments if seg.strip()
		):
			return True
		# Collab-Credit als Segment ("Benefice & Enfor - Halloween"): nur per
		# _is_collab_credit — Erst-Artist im Credit, jeder Teil ein
		# Quell-Artist, sonst ist es eine fremde Collab. Nur wenn neben dem
		# Credit noch ein Segment (der Titel) steht: ein Titel, der allein
		# wie der Credit aussieht ('Love & Peace' von Love und Peace),
		# belegt keinen Artist — sonst ginge jeder Uploader durch.
		named = [seg for seg in segments if seg.strip()]
		if all_artists and len(named) >= 2:
			return any(_is_collab_credit(seg, all_artists) for seg in named)
		return False

	def _artist_matches(self, sc_artist: str, spotify_artist: str, all_artists=None) -> bool:
		# Subset-sicher (utils.artist_names_match) statt Substring-Containment
		# + token_set_ratio>=75: 'mbk' in 'mbk heem' war frueher ein Match.
		# Spotify-Name zuerst: ein Laenderkuerzel nur am Uploader ist ein
		# anderer Act ('dBL (UK)' fuer 'DBL', utils.artist_names_match).
		if artist_names_match(spotify_artist, sc_artist, spotify_first=True):
			return True
		# Collab: Upload auf dem Account eines Co-Artists ("Enfor") zaehlt,
		# wenn der Uploader EINEM Quell-Artist entspricht (weiterhin
		# Subset-sicher pro Name).
		if all_artists:
			if any(artist_names_match(a, sc_artist, spotify_first=True) for a in all_artists if a):
				return True
			# Das Artist-Feld nennt den ganzen Credit ("sin:port, Gizmo & Mac"):
			# nur, wenn jeder Teil exakt ein Quell-Artist ist.
			return _is_exact_collab_credit(sc_artist, all_artists)
		return False

	@staticmethod
	def _numbers_ok(sp_base: str, sc_raw: str) -> bool:
		"""Zahlen-Tokens des SC-Kandidaten gegen den Spotify-Basistitel.

		SoundCloud-Uploads tragen Qualifier mit Zahlen in Klammern
		("[FREE DL 2024]", "[200 BPM]", Katalognummer "[HN042]"), die kein Teil
		des Titels sind — clean_base_title entfernt Klammerinhalte NICHT (sie
		werden von normalize() vorher zu Leerzeichen). Darum zaehlt der
		Kandidat als passend, wenn seine Zahlen MIT oder OHNE Klammerinhalte
		denen des Spotify-Titels entsprechen. Ein Versionswechsel im freien
		Titel ('Mindcontroller 2k20' zu '... 2k26') faellt in beiden Varianten
		durch (Review 11.10.2026)."""
		sc_base = normalize(clean_base_title(sc_raw))
		if numeric_tokens_match(sp_base, sc_base):
			return True
		sc_no_brackets = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", sc_raw)
		return numeric_tokens_match(sp_base, normalize(clean_base_title(sc_no_brackets)))

	def _strip_artist_from_title(self, sc_title: str, spotify_artist: str, all_artists=None) -> str:
		if not sc_title:
			return sc_title
		title = sc_title.strip()
		# Separator auf dem ROHEN (kleingeschriebenen) Titel erkennen: normalize()
		# wuerde Bindestriche/Doppelpunkte/Leerzeichen entfernen, sodass jeder
		# Separator zu "" kollabierte — dann passte der Prefix immer auf den nackten
		# Artist und es wurden konstant len(" - ")=3 Zeichen geschnitten (": Song" →
		# "ong"). Hier validieren wir Praesenz UND echte Laenge des Separators.
		tl = title.lower()
		al = spotify_artist.lower().strip()
		seps = (" - ", " – ", " — ", ": ", " -", " –", " —")
		for sep in seps:
			if tl.startswith(al + sep):
				return title[len(spotify_artist) + len(sep):].strip()
		# Collab-Credit vor dem ERSTEN Separator ("Benefice & Enfor - Halloween",
		# "Benefice x Enfor - Halloween"): nur streichen, wenn er ein echter
		# Mehrteiler ist und _is_collab_credit ihn Teil fuer Teil akzeptiert.
		# Fremde Collabs und nur aehnliche Einzelnamen bleiben im Titel und
		# fallen beim Titel-Score durch.
		first = None
		for sep in seps:
			i = title.find(sep)
			# Bei gleichem Index gewinnt der laengere (zuerst gelistete) Separator.
			if i > 0 and (first is None or i < first[0]):
				first = (i, sep)
		if first:
			i, sep = first
			# Der Erst-Artist in anderer Schreibweise ('Mad Dog' fuer 'Dj Mad
			# Dog': DJ/MC vorn zaehlen nicht), Audit 04.12.2026, SC-03. NUR
			# gegen spotify_artist: ein Co-Artist allein ('Enfor - Halloween'
			# bei Benefice & Enfor) bleibt stehen, das kann sein eigener
			# Solo-Track sein (tests/test_soundcloud_collab.py).
			if artist_names_match(spotify_artist, title[:i], spotify_first=True):
				return title[i + len(sep):].strip()
			if all_artists and _is_collab_credit(title[:i], all_artists):
				return title[i + len(sep):].strip()
		return title