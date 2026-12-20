"""
Bandcamp Search - Sucht laengere Track-Versionen auf Bandcamp.

Usage:
    from musicautomate.shops.bandcamp import BandcampSearch

    bc = BandcampSearch(log=print)
    found = bc.find_upgrade(artist, title, spotify_len_seconds)
    # -> (Bandcamp-URL, Laenge in s) oder None

Kandidaten kommen aus der Bandcamp-Suchseite. Vor der Suche wird einmal die
Artist-Seite (<artist>.bandcamp.com/music) geladen (MAX_SEARCH_WARMUPS), sonst
zeigt die Suchseite ein Captcha (siehe _CHALLENGE_*); bleibt das Captcha,
werden sie ueber die Artist-Seite und DuckDuckGo gesucht (_discover).
"""

import random
import re
import time
import traceback
from collections import Counter
from urllib.parse import quote_plus, urlsplit

from ddgs import DDGS
from selenium.webdriver.common.by import By
from rapidfuzz import fuzz
from musicautomate.shops import utils as _shop_utils
from musicautomate.shops.utils import (
	MIN_EXTRA_SECONDS, TRANSLIT_MAP,
	artist_credit_matches, exceeds_max_len, artist_names_match,
	normalize,
	clean_base_title, extract_remix_author, remix_status_matches, make_firefox_driver,
	safe_quit_driver, numeric_tokens_match, base_title_ratio, same_version,
	strip_credit, search_base_title, search_remix_author, split_artist_credit,
)
from musicautomate.core.i18n import t

# HTTP-Status der zuletzt geladenen Seite (Navigation Timing Level 2,
# responseStatus; Firefox >= 109). Selenium selbst liefert keinen Status,
# und Bandcamps 404-Text ist lokalisiert ("Sorry, that something isn't
# here." / "Entschuldigung, das gibt es hier nicht.") — der Status ist
# das sprachunabhaengige Signal.
_NAV_STATUS_JS = (
	"var n = performance.getEntriesByType('navigation')[0];"
	" return n ? n.responseStatus : null;"
)

# Bandcamps Suchseite (bandcamp.com/search) steht hinter einer Bot-Abfrage
# (Fastly "Client Challenge"): der Selenium-Firefox bekommt HTTP 200, den
# Titel "Client Challenge", ein Captcha und KEINEN Link. Das galt als
# "nichts gefunden" — laut Log von Ende April bis 14.11.2026 55+ Suchen
# ohne einen einzigen geprueften Kandidaten, obwohl es z.B.
# amazingblaze.bandcamp.com/track/kick-back gab (Beispiel vom 14.11.2026). Die
# Artist-/Label-Seiten (<name>.bandcamp.com) sind NICHT gesperrt.
# Erkennung ueber den Titel ODER die Asset-Pfade der Challenge (der Titel
# kann sich aendern).
_CHALLENGE_TITLE = "client challenge"
_CHALLENGE_MARKER = "/_fs-ch-"

# Beleg der Suchseite, dass sie geantwortet hat (Audit 04.12.2026, BC-04):
# Treffer stehen als li.searchresult in div.results >
# ul.result-items; ohne Treffer steht dort div#search-no-results (Text
# lokalisiert: "No matching results" / "Keine passenden Ergebnisse" — gezaehlt
# wird nur die ID). Gemessen 04.12.2026 mit dem Firefox der App, Accept-
# Language en und de, an echten Bandcamp-Suchseiten (Auszug in
# tests/fixtures/bandcamp/suchseiten_auszug.json). Beides steht sofort im
# gelieferten HTML (nicht erst per Skript). Bekannte Grenze: benennt Bandcamp
# das Element um, enden alle Tracks ohne Bandcamp-Treffer als unvollstaendig
# (Laufzeit, aber kein falscher Fund und keine vergiftete Skip-Liste).
_NO_RESULTS_ID = "search-no-results"
_RESULT_ITEM_CSS = "li.searchresult"


def _search_page_recognized(page_title, query: str) -> bool:
	"""Ist die geladene Seite erkennbar Bandcamps Suchseite? Nur dann sind
	0 Treffer ein "nichts gefunden" (Audit 04.12.2026).

	Echt (12 Leerseiten und 4 Trefferseiten, 04.12.2026, englisch): der
	<title> ist 'Search: <Anfrage> | Bandcamp'. Geprueft wird die Anfrage im
	Titel ODER der Seitenname am Ende — nicht das Wort 'Search' und nicht der
	Text 'No matching results' (beides lokalisiert, BC-04). Eine leere
	Seite, eine fremde Bot-/Zwischenseite ('Just a moment...') oder eine
	Fehlerseite ohne diesen Titel galt sonst als vollstaendige Suche ohne
	Treffer und der Track kam still in die Skip-Liste."""
	title = " ".join(page_title.lower().split()) if isinstance(page_title, str) else ""
	asked = " ".join((query or "").lower().split())
	return bool(title) and ((asked and asked in title) or title.endswith("| bandcamp"))

# Track-/Album-Links der geladenen Bandcamp-Seite als [url, titel, art]
# (art = "track" | "album"), nur vom selben Host (der Seitenfuss verlinkt
# fremde Bands): Raster von /music (auch die nachgeladenen Eintraege aus
# data-client-items), Trackliste einer Album-Seite, und — auf einer
# Track-Seite — die Seite selbst. Im Label-Raster steht der Artist als
# .artist-override im Titel-Element; er wird fuer den Titelvergleich entfernt.
_LINKS_JS = r"""
var out = [];
var host = location.host;
function add(href, title) {
	try {
		var u = new URL(href, location.href);
		if (u.host !== host) { return; }
		var m = u.pathname.match(/^\/(track|album)\/[^\/]+\/?$/);
		if (!m) { return; }
		out.push([u.origin + u.pathname.replace(/\/$/, ''), (title || '').trim(), m[1]]);
	} catch (e) {}
}
function titleOf(a) {
	var t = a.querySelector('.title');
	if (!t) { return a.textContent; }
	var c = t.cloneNode(true);
	c.querySelectorAll('.artist-override').forEach(function (x) { x.remove(); });
	return c.textContent;
}
document.querySelectorAll('#music-grid li a[href], .music-grid li a[href]').forEach(function (a) {
	add(a.href, titleOf(a));
});
document.querySelectorAll('#track_table .title a[href]').forEach(function (a) {
	add(a.href, a.textContent);
});
var grid = document.querySelector('#music-grid');
if (grid && grid.getAttribute('data-client-items')) {
	try {
		JSON.parse(grid.getAttribute('data-client-items')).forEach(function (it) {
			if (it && it.page_url) { add(it.page_url, it.title); }
		});
	} catch (e) {}
}
var h2 = document.querySelector('h2.trackTitle');
if (h2 && /^\/track\//.test(location.pathname)) { add(location.href, h2.textContent); }
return out;
"""

# og:title einer Track-Seite: "<Titel>, by <Artist>" — sprachunabhaengig
# (die sichtbare Zeile ist lokalisiert: "von Aphøtic").
_OG_TITLE_JS = (
	"var m = document.querySelector('meta[property=\"og:title\"]');"
	" return m ? m.content : null;"
)

# <name>.bandcamp.com — die Seite eines Artists oder Labels.
_BAND_HOST_RE = re.compile(r"^([a-z0-9][a-z0-9-]*)\.bandcamp\.com$")
# Pfad einer Track-Seite auf einer eigenen Domain (BandcampSearch._is_custom_track_url).
_CUSTOM_TRACK_PATH_RE = re.compile(r"/track/[^/]+/?")
# Subdomains, die keine Artist-/Label-Seiten sind.
_NOT_A_BAND = frozenset({"www", "daily", "get", "blog"})


def _ascii_fold(s: str) -> str:
	"""Faltet Sonderbuchstaben (ø, æ, ß ...) auf ASCII — wie hypeddit._ascii_fold,
	fuer die zweite DuckDuckGo-Query."""
	for k, v in TRANSLIT_MAP.items():
		s = s.replace(k, v)
	return s


def _time_to_sec(text) -> int | None:
	"""Laenge aus span.time_total: 'm:ss' oder 'h:mm:ss' in Sekunden. None
	bei leerem, unlesbarem Text oder 0 (Player noch nicht befuellt) —
	utils.mmss_to_sec kennt nur m:s, '1:02:03' ergab None (Audit
	30.11.2026, bandcamp.py:627)."""
	parts = str(text or "").strip().split(":")
	if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
		return None
	sec = 0
	for p in parts:
		sec = sec * 60 + int(p)
	return sec or None


# Woerter ohne eigene Aussage fuer den Wortvergleich der Titel ('Rock & Roll'
# = 'Rock and Roll'); 'pt' ist 'part' ('Fire Pt. 2' = 'Fire Part 2').
_TITLE_FILLER_WORDS = frozenset({"the", "a", "an", "and", "n"})
_TITLE_WORD_ALIASES = {"pt": "part", "pt.": "part"}


def _title_word_variant(w: str, v: str) -> bool:
	"""Schreibvariante zweier Titelwoerter: fuzz.ratio >= 90, aber keins
	Praefix/Suffix des anderen — 'Close'/'Closer', 'Ghost'/'Ghosts',
	'Believe'/'Believer' sind verschiedene Titel (Gegenpruefung 01.12.2026,
	bandcamp.py:152). Ausnahme: weggelassenes g ('Lovin'/'Loving')."""
	if fuzz.ratio(w, v) < 90:
		return False
	short, long_ = sorted((w, v), key=len)
	if long_.startswith(short) or long_.endswith(short):
		return long_ == short + "g" and short.endswith("in") and len(short) >= 5
	return True


def _title_words_match(sp: str, bc: str) -> bool:
	"""Jedes Wort, das nur ein Basistitel traegt, braucht auf der anderen
	Seite eine Schreibvariante ('Colour'/'Color', _title_word_variant).
	Fuzz >= 80 auf dem ganzen Titel liess Nachbartitel desselben Artists
	durch: 'Into The Light' fuer 'Into The Night' (92.9), 'Paranoid' fuer
	'Paranoia', 'With You' fuer 'Without You' (Audit 30.11.2026,
	bandcamp.py:219). Der Ersatzweg prueft den ganzen /music-Katalog.
	Woerter werden GEZAEHLT ('Na Na Na' != 'Na Na Na Na') und die
	gemeinsamen muessen in derselben Folge stehen ('You And Me' != 'Me And
	You'); Kuerzel-Fragmente des Apostrophs haengen am Wort ("Don't" =
	'Dont', Gegenpruefung 01.12.2026). Punkte wie im Kern
	(utils._title_words): in einem Wort ohne Ziffer fallen sie weg ('Mr.' =
	'Mr', 'S.O.S' = 'SOS', 'U.K.' = 'UK'); ein Wort mit Ziffer behaelt sie
	('Trip 2.0' ist nicht 'Trip 20'). Bis zur neunten Welle trennte words nur
	an Leerzeichen: 'Mr. Brightside' fand 'Mr Brightside (Extended Mix)' nur
	bei Bandcamp nicht (Audit 04.12.2026)."""
	def words(s):
		s = re.sub(r"\b(\w+) (s|t|ll|re|ve|d|m)\b", r"\1\2", s)
		toks = (w if any(c.isdigit() for c in w) else w.replace(".", "") for w in s.split())
		return [w for w in (_TITLE_WORD_ALIASES.get(w, w) for w in toks if w)
				if w not in _TITLE_FILLER_WORDS]
	a, b = words(sp), words(bc)
	ca, cb = Counter(a), Counter(b)
	only_a, only_b = list((ca - cb).elements()), list((cb - ca).elements())
	if not (all(any(_title_word_variant(w, v) for v in only_b) for w in only_a)
			and all(any(_title_word_variant(w, v) for v in only_a) for w in only_b)):
		return False
	def shared(ws):
		left = ca & cb
		out = []
		for w in ws:
			if left[w]:
				left[w] -= 1
				out.append(w)
		return out
	return shared(a) == shared(b)


# Sammelwoerter eines Album-Namens ('Kick Back (Remixes)', '- The Remixes',
# '(Incl. Extended Mix)', 'EP'): nur fuer den Vorfilter, jeder Track laeuft
# danach durch die volle Pruefung (Audit 30.11.2026, Nachtrag 2).
_ALBUM_WORDS_RE = re.compile(
	r"(?i)\b(?:the\s+)?remixes\b|\bincl(?:uding|\.|\b)|\bep\b"
)


# "what s" -> "what's" (dieselben Fragmente wie in _title_words_match).
_CONTRACTION_RE = re.compile(r"\b(\w+) (s|t|ll|re|ve|d|m)\b")
# Apostroph-Kuerzel im Spotify-Titel ("What's", "Don’t"): (Wort, Fragment).
_APOSTROPHE_RE = re.compile(r"(\w+)['’`´](s|t|ll|re|ve|d|m)\b", re.IGNORECASE)


def _query_title(base_title: str, spotify_title: str) -> str:
	"""Suchabfrage aus dem Basistitel: clean_base_title macht aus "What's"
	"what s", Bandcamp findet damit nichts (Echtlauf 01.12.2026: 0 Treffer,
	mit "what's" 1). Der Apostroph kommt nur dort zurueck, wo ihn der
	Spotify-Titel traegt — geraten wurde aus 'Vitamin D' "vitamin'd"
	(Gegenpruefung 01.12.2026)."""
	pairs = {(normalize(w), f.lower()) for w, f in _APOSTROPHE_RE.findall(spotify_title or "")}
	if not pairs:
		return base_title
	return _CONTRACTION_RE.sub(
		lambda m: f"{m.group(1)}'{m.group(2)}" if (m.group(1), m.group(2)) in pairs else m.group(0),
		base_title)


# Klammer mit einem Zusatz ohne Aussage, den same_version ignoriert
# (utils.py:2174), clean_base_title aber stehen laesst: Werbung und
# Katalognummer ('(Official Audio)', '(Premiere)', '(Out Now)', '[HN042]').
# Nur als Beleg fuer "derselbe Titel" — ein Fund wird daraus nicht, solange
# die Liste nicht in utils steht (Gegenpruefung 02.12.2026).
_NOISE_BRACKET_RE = re.compile(
	r"\s*[(\[]\s*(?:(?i:official\s+(?:audio|video|music\s+video|visuali[sz]er)|premiere|out\s+now)"
	r"|[A-Z]{2,6}-?\d{2,5}[A-Z]?)\s*[)\]]"
)


class _PageGone(Exception):
	"""Track-Seite antwortet mit HTTP 404/410: geloescht, die Bandcamp-Suche
	listet sie nur noch. Endgueltiges "kein Treffer", KEIN transienter
	Fehler — find_upgrade setzt dafuer kein errored (13.10.2026)."""

	def __init__(self, status_code: int):
		super().__init__(f"HTTP {status_code}")
		self.status_code = status_code


class BandcampSearch:
	"""
	Sucht auf Bandcamp nach einer laengeren Version eines Spotify-Tracks.

	Args:
		log: Logging-Callback. Wenn None, kein Output.
	"""

	# Die Suchseite zeigte in dieser Sitzung ein Captcha. Klassenweit, weil
	# der Finder pro Track eine neue Instanz baut: einmal erkannt, wird die
	# Seite nicht mehr geladen (pro Track ein Firefox-Start fuer ein Captcha
	# waere reine Wartezeit) — fuer den laufenden Finder-Lauf. Ein neuer Lauf
	# versucht die Suchseite wieder: ein voruebergehendes Captcha schaltete
	# sie sonst bis zum Programmende ab (Audit 30.11.2026, bandcamp.py:295).
	# Erkannt wird der neue Lauf am Slot-Pool, den der Finder zu jedem
	# Laufstart frisch anlegt (utils.reset_selenium_slots).
	_search_blocked: bool = False
	_search_blocked_pool = None
	# Ursache der Sperre: "captcha" (Zwischenseite blieb nach dem Vorab-
	# Besuch) oder "http" (403/429/5xx). Nach einer HTTP-Sperre gelten
	# Folge-Tracks ohne Fund als unvollstaendig — der Ersatzweg kennt z. B.
	# Label-Treffer nicht, die nur die Suchseite liefert (Audit 04.12.2026,
	# BC-02: "VEENA - Hardcore Sound" nur auf interdark.bandcamp.com).
	_search_blocked_reason: str | None = None

	# Grenzen der Ersatzsuche (_discover): Artist-Seiten, Seitenaufrufe im
	# Browser und Kandidaten, die danach einzeln geprueft werden.
	MAX_DISCOVERY_SITES = 5
	MAX_DISCOVERY_PAGES = 8
	MAX_DISCOVERY_LINKS = 6
	# So viele Quell-Artists bekommen eine geratene Seite (<artist>.bandcamp.com).
	MAX_DISCOVERY_ARTISTS = 3
	# So viele von DuckDuckGo genannte Seiten, deren Subdomain den Artist-Namen
	# nur ENTHAELT ("aphotic4", "aphoticuk" — meist fremde Artists).
	MAX_DISCOVERY_DDG_SITES = 2

	# Vorab-Besuche je Suche (_search): EINMAL je Track die Artist-Seite im
	# selben Browser, VOR der Suche — seit 04.12.2026 vor der ersten statt
	# nach einer Zwischenseite (Audit BC-06: in 37 von 37 Echtlaeufen war der
	# erste Suchabruf die Zwischenseite, +5 s und ein Abruf mehr auf die
	# gesperrte Seite). Gemessen 01.12.2026: ein frischer headless Firefox bekommt auf
	# bandcamp.com/search immer "Client Challenge" (auch nach bandcamp.com
	# und nach 20 s); nach <name>.bandcamp.com/music (auch einer 404-Seite,
	# sie setzt das Cookie cart_client_id) laedt die Suche normal, im selben
	# Browser auch mehrfach; ohne das Cookie kommt die Zwischenseite wieder.
	MAX_SEARCH_WARMUPS = 1
	# Kandidaten der Suchseite, die einzeln geprueft werden (je einer ein
	# Browser-Start). Die Seite liefert jeden Track-Link ungefiltert
	# (Echtlauf 01.12.2026, "Mansy - Na Na Na": 12 fremde Treffer). Vorher
	# (Ersatzweg) hoechstens 1 + MAX_DISCOVERY_PAGES + MAX_DISCOVERY_LINKS =
	# 15 Abrufe je Track; jetzt hoechstens 3 + MAX_SEARCH_LINKS = 17 (mit Timeout-Wiederholung 18).
	MAX_SEARCH_LINKS = 14

	def __init__(self, log=None):
		self._log = log or (lambda _: None)
		# Laengster Treffer, der zwar der richtige Track war, aber NICHT laenger
		# als das Original (Sek.). Vom ExtendedFinder nach find_upgrade ausgelesen,
		# um in der Konsole sichtbar zu machen, dass ein Treffer existierte.
		self.not_longer_len: int | None = None
		# True wenn die Suche transient fehlschlug (Selenium-Slot-Timeout,
		# Driver-Crash, Netz). Der Finder unterscheidet damit "sauber nichts
		# gefunden" von "Suche fehlgeschlagen" und schreibt Letzteres NICHT
		# dauerhaft in die Skip-Liste.
		self.errored: bool = False
		# _search: Captcha nur im zweiten Browser ohne Vorab-Besuch -> dieser
		# Track nimmt den Ersatzweg, ohne die Suche fuer den Lauf zu sperren.
		self._search_fallback: bool = False
		# Die Suchseite war fuer diesen Track nicht nutzbar (HTTP-Sperre im
		# Lauf, Zwischenseite ohne moeglichen Vorab-Besuch, Seite ohne Treffer
		# und ohne Leer-Meldung — BC-04): findet der
		# Ersatzweg nichts, ist die Suche unvollstaendig (Audit 04.12.2026, BC-02).
		self._search_unsure: bool = False
		# Trefferkopf je Link der Suchseite (Titel des Treffers), von _search
		# gefuellt; leer im Ersatzweg.
		self._search_headings: dict[str, str] = {}

	# ==============================
	# PUBLIC
	# ==============================

	def find_upgrade(self, spotify_artist: str, spotify_title: str, spotify_len: int, *, all_artists: list[str] | None = None) -> tuple[str, int] | None:
		"""
		Sucht auf Bandcamp nach einer laengeren Version.

		Args:
			all_artists: komplette Artist-Liste des Quell-Tracks. Bandcamp
				schreibt Collabs als EINEN Credit ("A & B") — der wird gegen
				die ganze Liste korroboriert (utils.artist_credit_matches).
				Fehlt die Liste, zaehlt nur spotify_artist (Legacy-Aufruf).

		Returns:
			(Bandcamp-URL, Laenge in s), wenn eine laengere Version gefunden ist, sonst None.
		"""
		self.errored = False
		src_artists = [a for a in (all_artists or [spotify_artist]) if a and str(a).strip()]
		if spotify_artist and spotify_artist not in src_artists:
			src_artists.insert(0, spotify_artist)
		# Anfrage OHNE Fassungszusatz (search_base_title): die Bandcamp-Suche
		# verlangt jedes Wort ('Warp Brothers phatt bass' 6 Treffer, mit
		# 'remaster' oder 'spotify' 0, echt 04.12.2026, BC-07). Schrieb
		# Bandcamp die Fassung anders ('(Remastered 2026)') oder gar nicht,
		# fand die Suche nichts. Nur die Anfrage (Suchseite und Websuche des
		# Ersatzwegs): Titel, Fassung und Remix prueft weiter clean_base_title.
		query_base = search_base_title(spotify_title)
		# Suchanfrage mit dem Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
		remix_author = search_remix_author(spotify_title)
		if remix_author:
			search_title = f"{query_base} {remix_author} remix"
		else:
			search_title = query_base
		self._search_fallback = False
		self._search_unsure = False
		bc_links = self._search(spotify_artist, _query_title(search_title, spotify_title), src_artists=src_artists)
		if not bc_links and (BandcampSearch._search_is_blocked() or self._search_fallback):
			if BandcampSearch._search_blocked and BandcampSearch._search_blocked_reason == "http":
				# Logtext mit der echten Ursache (Audit 04.12.2026, BC-08).
				self._search_unsure = True
				self._log(t("Bandcamp: Suchseite nach HTTP-Fehler gesperrt -> suche über Artist-Seite und DuckDuckGo"))
			elif BandcampSearch._search_blocked:
				self._log(t("Bandcamp: Suchseite gesperrt (Captcha) -> suche über Artist-Seite und DuckDuckGo"))
			# Sonst (_search_fallback, keine Laufsperre) hat _search den Grund
			# schon geloggt; "gesperrt" waere dort falsch (Gegenpruefung
			# 04.12.2026 zu BC-08, Probe '東京 - Kick').
			bc_links = self._discover(src_artists, spotify_title, search_title)
		elif self._search_headings:
			# Suchtreffer mit anderem Titel gar nicht erst oeffnen: die Suchseite
			# nennt jeden Track, der ein Wort der Abfrage traegt (Echtlauf
			# 02.12.2026 "Mansy - Na Na Na": 12 Treffer, einer passt, geoeffnet
			# wurden alle 12 — 79 s). Der Trefferkopf ist die Ueberschrift der
			# Track-Seite (auf Label-Seiten ohne das 'Artist - ' davor);
			# geprueft wird er getrennt und ungetrennt mit derselben Zerlegung
			# und derselben Titelpruefung wie dort. Ohne Trefferkopf bleibt der
			# Link.
			# Ebenso ein Trefferkopf mit anderer Remix-Identitaet: dieselbe
			# Pruefung wie auf der Seite, auf dem zerlegten Trefferkopf (Audit
			# 04.12.2026, BC-05: 'Phatt Bass - Extended Mix' oeffnete vier
			# fremde Remixe, 39,7 s).
			sp_check = normalize(clean_base_title(spotify_title))
			kept, remix_skipped = [], 0
			for u in bc_links:
				heading = self._search_headings.get(u)
				if heading is None:
					kept.append(u)
				elif not self._heading_may_fit(sp_check, heading):
					continue
				elif not self._heading_remix_fits(spotify_title, heading):
					remix_skipped += 1
				else:
					kept.append(u)
			title_skipped = len(bc_links) - len(kept) - remix_skipped
			if title_skipped:
				self._log(t("Bandcamp: {n} Suchtreffer mit anderem Titel übersprungen").format(n=title_skipped))
			if remix_skipped:
				self._log(t("Bandcamp: {n} Suchtreffer mit anderer Remix-Identität übersprungen").format(n=remix_skipped))
			bc_links = kept
		# Passende Fassung, extended/club zuerst — wie im Ersatzweg; die
		# Suchseite lieferte das Extended sonst irgendwo (Echtlauf
		# 01.12.2026). Nur Reihenfolge, geprueft wird jeder Kandidat voll.
		# Davor: Links des Artists (seine Seite oder sein Name vorn im Slug)
		# mit passendem Titel-Slug, dann passende Titel, dann uebrige Links
		# des Artists — sonst schoben 14 fremde '<titel>-extended-mix' das
		# Original auf der Seite des Artists hinter die Grenze (Gegenpruefung
		# 01.12.2026, bandcamp.py:305).
		author_slug = self._slugify(remix_author) if remix_author else ""
		sp_base = normalize(clean_base_title(spotify_title))
		# Bandcamp macht aus Nicht-ASCII-Zeichen '-' ('Schön' -> 'sch-n',
		# 'Café del Mar' -> 'caf-del-mar'); ascii_slug ist dieselbe Stelle
		# gefaltet ('schon'), wie _title_matches sie vergleicht.
		body = re.split(r"\s+-\s+|\s*[(\[]", strip_credit(spotify_title), maxsplit=1)[0]
		body = re.sub(r"['’`´]", "", body)
		bc_slug = re.sub(r"[^a-z0-9]+", "-", body.lower()).strip("-")
		ascii_slug = self._slugify(body)
		title_words = {w for w in sp_base.split() + bc_slug.split("-")
					   if w and w not in _TITLE_FILLER_WORDS}
		# Kurzwoerter ('to', 'me', 'you') traegt in einem grossen Katalog fast
		# jeder Track — sie belegen keinen Bezug zum Titel (Gegenpruefung
		# 02.12.2026); nur wenn der Titel keine laengeren hat, zaehlen alle.
		title_words = {w for w in title_words if len(w) >= 4} or title_words
		site_slugs = [s for s in (self._site_slugs(a) for a in src_artists) if s]
		compact_slugs = [s[0] for s in site_slugs]
		artist_slugs = [s[-1] for s in site_slugs]   # mit Bindestrich, wie im Track-Slug

		def track_slug(u):
			return urlsplit(u).path.rstrip("/").rsplit("/", 1)[-1]

		def slug_fits(u):
			return slug_text_fits(track_slug(u))

		def slug_text_fits(slug):
			"""Koennte der Slug der gesuchte Titel sein? Auch mit laufender
			Nummer ('kick-back-2', Bandcamp bei doppeltem Titel), mit
			vorangestelltem Artist (Label-Seite) und — bei einer Remix-Suche
			— bis zum gesuchten Remixer ('kick-back-someone-remix'); so ein
			Link fiel sonst still hinter die Grenze (01.12.2026).
			Ebenso mit Bandcamps Slug fuer Nicht-ASCII ('sch-n') und mit
			'-extended' am Ende ('Kick Back (Extended)'), Gegenpruefung
			02.12.2026."""
			variants = {slug}
			variants |= {re.sub(r"-\d+$", "", v) for v in variants}
			variants |= {v[len(a) + 1:] for v in variants for a in artist_slugs if v.startswith(a + "-")}
			if bc_slug and ascii_slug and bc_slug != ascii_slug:
				variants |= {ascii_slug + v[len(bc_slug):] for v in variants
							 if v == bc_slug or v.startswith(bc_slug + "-")}
			variants |= {v[:-len("-extended")] for v in variants if v.endswith("-extended")}
			if author_slug:
				variants |= {f"-{v}-".split(f"-{author_slug}-", 1)[0].strip("-")
						for v in variants if f"-{author_slug}-" in f"-{v}-"}
			return any(v and self._title_matches(sp_base, v.replace("-", " ")) for v in variants)

		def host_own(u):
			m = _BAND_HOST_RE.match((urlsplit(u).hostname or "").lower())
			return bool(m and self._host_is_artist(m.group(1), compact_slugs))

		def prefix_own(u):
			"""Artist-Slug vorn im Track-Slug und dahinter der Titel
			('efesian-hardcore-extended-mix' auf einer Label-Seite). Ohne die
			Titel-Bedingung war bei Artist 'Kick' jeder fremde
			'kick-back-extended-mix' eigen, bei 'X'/'DJ'/'MC' jeder zufaellige
			Praefix (Gegenpruefung 02.12.2026, bandcamp.py:352)."""
			s = track_slug(u)
			return any(s.startswith(a + "-") and slug_text_fits(s[len(a) + 1:]) for a in artist_slugs)

		def artist_link(u):
			"""Link des Artists mit einem Wort des Titels im Slug: seine Seite
			oder — auf einer Label-Seite — sein Name vorn im Track-Slug (nur
			lange Namen wie in _host_is_artist; 'Kick'/'X'/'DJ' treffen als
			Praefix zufaellig). Passt der Rest-Slug nicht
			('...-kick-back-w-someone-extended-mix'), fiel so ein Link hinter
			14 fremden still weg (02.12.2026)."""
			s = track_slug(u)
			named = any(len(a.replace("-", "")) >= 6 and s.startswith(a + "-") for a in artist_slugs)
			return (host_own(u) or named) and bool(title_words & set(s.split("-")))

		def rank(u):
			host, fits = host_own(u), slug_fits(u)
			own = host or prefix_own(u)
			return ((not (host and fits), not (own and fits), not fits, not artist_link(u), not own)
					+ self._link_rank(u, spotify_title, author_slug))
		bc_links = sorted(bc_links, key=rank)
		# Bleiben Kandidaten mit passendem Titel ungeprueft, ist "kein Fund"
		# nicht sicher: unvollstaendig, nicht in die Skip-Liste. Links des
		# Artists nur, wenn ihr Slug ein Wort des Titels traegt — 18 eigene
		# andere Titel machten sonst jede Suche unvollstaendig
		# (Gegenpruefung 02.12.2026, bandcamp.py:364).
		cut_fitting = any(slug_fits(u) or artist_link(u) for u in bc_links[self.MAX_SEARCH_LINKS:])
		bc_links = bc_links[:self.MAX_SEARCH_LINKS]

		for url in bc_links:
			self._log(t("Prüfe Bandcamp (Selenium): {url}").format(url=url))
			try:
				data = self._parse_page(url)

				# Ganzer Titel gegen ganzen Titel: _parse_page trennt die letzte
				# Klammer als 'mix' ab. Ohne sie verglichen fiel ein Zusatz nur
				# auf der Bandcamp-Seite ('(Uptempo)', '(Kicks Only)',
				# '(Reimagined)', '(Reboot)') unter den Tisch — die laengere
				# andere Fassung galt als Upgrade —, und derselbe Zusatz auf
				# beiden Seiten hiess 'Titel passt nicht'. Reine Mix-Angaben
				# streicht clean_base_title selbst (gemessen 02.12.2026); einen
				# Gast-Credit trennt es einzeln ab, ein Zusatz dahinter bleibt
				# stehen (utils.strip_credit — die eine Credit-Regel aller
				# Shops; einen Credit, der sich nicht sauber abgrenzen laesst,
				# laesst sie im Basistitel stehen: der Titel passt dann nicht).
				bc_full = data["title"] + (f" ({data['mix']})" if data.get("mix") else "")
				sp = normalize(clean_base_title(spotify_title))
				reject = self._title_reject(sp, bc_full)
				# Passt der Titel nur ohne Werbe-/Katalog-Klammer: kein Fund,
				# aber auch nicht still in die Skip-Liste (unten, errored).
				noise_only = False
				if reject:
					quiet = _NOISE_BRACKET_RE.sub("", bc_full).strip()
					noise_only = quiet != bc_full and self._title_reject(sp, quiet) is None
					if not noise_only:
						self._log(reject)
						continue

				# Artist-Korroboration als HARTES Kriterium (frueher nur ein
				# Log): h2-Artist ("Artist - Titel") oder Seiten-Artist
				# (byArtist/Band-Sidebar) muss Subset-sicher passen. Ohne
				# jede Artist-Info wird der Kandidat verworfen — der Titel
				# allein ("Paranoia") reicht als Beleg nicht (Audit 2026-08-30).
				# Achtung Label-Pages: dort ist der Seiten-Artist das Label,
				# der echte Artist steht im h2 oder in der "von <Artist>"-Zeile
				# (track_artist) — deshalb reicht EIN Match.
				artist_candidates = [
					a for a in (
						data["artist"], data.get("track_artist"), data.get("page_artist"),
					) if a
				]
				if not artist_candidates:
					self._log(t("Bandcamp: kein Artist auf der Seite ermittelbar -> verworfen"))
					continue
				# Collab-Credit ("A & B") gegen ALLE Quell-Artists korroborieren
				# — nur gegen den Erst-Artist war das nie ein Match (2026-09-13).
				if not any(
					artist_credit_matches(a, src_artists) for a in artist_candidates
				):
					self._log(
						t("Bandcamp: Artist passt nicht: BC={bc} SP={sp}").format(bc=repr(artist_candidates), sp=repr(src_artists))
					)
					continue
				# Nennt der h2 einen Credit, der nicht passt (fremder Artist
				# oder ohne den Erst-Artist, artist_credit_matches: 'Mbk Heem
				# - Paranoia' auf mbk.bandcamp.com), ueberstimmt ihn der
				# Seiten-Artist nicht (Audit 30.11.2026, bandcamp.py:241). Ist
				# der 'Artist' nur der abgetrennte Titel, zaehlt er nicht.
				# Ohne h2-Artist gilt dasselbe fuer og:title/'von'-Zeile
				# ('Paranoia, by Mbk Heem'), ausser sie nennt nur den
				# Seiten-Inhaber (Label-Compilation, Gegenpruefung
				# 01.12.2026, bandcamp.py:304). Zwei Shop-Namen sind nur mit
				# gleichem Laenderkuerzel derselbe Act: 'by dBL (UK)' auf der
				# Seite 'DBL' ist fremd (Audit 04.12.2026, vierte Welle).
				h2_artist = data["artist"]
				track_artist = data.get("track_artist")
				page_artist = data.get("page_artist")
				if h2_artist:
					foreign = (not artist_credit_matches(h2_artist, src_artists)
							   and normalize(clean_base_title(h2_artist)) != sp)
					claimed = h2_artist
				else:
					foreign = bool(
						track_artist and not artist_credit_matches(track_artist, src_artists)
						and not (page_artist and artist_names_match(track_artist, page_artist, strict_country=True))
					)
					claimed = track_artist
				# Gehoert die Seite einem Namensvetter mit Laenderkuerzel ('dBL
				# (UK)' fuer Spotify 'DBL'), ist auch ein Credit OHNE Kuerzel
				# dessen Track ('dBL' auf der Seite von 'dBL (UK)' — beide
				# Acts haben einen Track 'Faith'; 05.12.2026).
				# Eine Label-Seite mit anderem Namen aendert nichts. Fuehrt
				# Spotify selbst ein Kuerzel und die Seite ein ANDERES ('Rein
				# (DE)' fuer Spotify 'Rein (NL)'), gilt dasselbe, solange kein
				# Credit der Seite den Spotify-Artist mit dessen Kuerzel nennt
				# (05.12.2026, NB-B-1).
				if not foreign and page_artist and self._namesake_page(
						page_artist, src_artists, (h2_artist, track_artist)):
					foreign = True
					claimed = page_artist
				if foreign:
					self._log(
						t("Bandcamp: Artist passt nicht: BC={bc} SP={sp}").format(bc=repr(claimed), sp=repr(src_artists))
					)
					continue

				# Titel MIT allen Klammern: der Remix steht oft nicht in der
				# letzten ('Kick Back (Someone Remix) (Extended Mix)', Audit
				# 30.11.2026, utils.py:1003).
				if not remix_status_matches(spotify_title, bc_full, "bandcamp"):
					self._log(t("Bandcamp: Remix-Identität passt nicht"))
					continue
				# Fassung: Slowed, Live, Remaster, VIP, '(X Edit)' ... muessen
				# auf beiden Seiten gleich sein (Audit 30.11.2026,
				# bandcamp.py:249/610).
				if not same_version(spotify_title, bc_full, spotify_first=True):
					self._log(t("Bandcamp: andere Fassung: {title}").format(title=bc_full))
					continue

				if data.get("length_unreadable"):
					# Richtiger Track, aber die Laenge ist leer/'00:00'/
					# unlesbar: Parserfehler, nicht "nicht laenger" (Audit
					# 30.11.2026, bandcamp.py:627).
					self._log(t("Bandcamp: Länge nicht lesbar, Suche unvollständig"))
					self.errored = True
					continue

				length = data["length"]
				self._log(f"Bandcamp length: {length}")

				# Zu lang fuer eine Fassung desselben Tracks (DJ-Mix, Album
				# als ein Stueck): dieselbe Grenze wie im Spotify-Schritt
				# (utils.exceeds_max_len). Vorher hielt nur ein Mix-Wort so
				# einen Eintrag auf, ohne eins war er ein Fund (Audit
				# 04.12.2026, QU-05). Kein errored, kein "nicht
				# laenger": eine Entscheidung, kein Fehler.
				if exceeds_max_len(spotify_len, length):
					self._log(t("Bandcamp: Kandidat zu lang: {title} ({sec}s)").format(title=repr(bc_full), sec=length))
					continue

				if length and length > spotify_len + MIN_EXTRA_SECONDS and noise_only:
					self._log(t("Bandcamp: Titel passt nur ohne Zusatz ohne Aussage, Suche unvollständig: {title}").format(title=bc_full))
					self.errored = True
					continue
				if length and length > spotify_len + MIN_EXTRA_SECONDS:
					self._log(f"Bandcamp Upgrade: {url}")
					return url, length
				else:
					self._log(t("Bandcamp: Nicht länger"))
					if length and (self.not_longer_len is None or length > self.not_longer_len):
						self.not_longer_len = length

			except _PageGone as e:
				# Track geloescht, nur noch im Suchindex: endgueltig, die
				# Suche bleibt vollstaendig (kein errored).
				self._log(t("  -> Seite existiert nicht mehr (HTTP {status})").format(status=e.status_code))
				continue
			except Exception as e:
				self._log(t("Bandcamp Fehler: {err}").format(err=e))
				traceback.print_exc()
				self.errored = True

		if cut_fitting:
			self._log(t("Bandcamp: mehr als {n} passende Kandidaten, Suche unvollständig").format(n=self.MAX_SEARCH_LINKS))
			self.errored = True
		if self._search_unsure and not self.errored:
			self._log(t("Bandcamp: Suchseite nicht nutzbar, Ersatzweg ohne Fund -> Suche unvollständig"))
			self.errored = True
		return None

	# ==============================
	# PRIVATE
	# ==============================

	@classmethod
	def _search_is_blocked(cls) -> bool:
		"""Gilt die Captcha-Sperre der Suchseite noch? Nur im Finder-Lauf,
		in dem sie erkannt wurde (neuer Slot-Pool = neuer Lauf)."""
		if (cls._search_blocked and cls._search_blocked_pool is not None
				and cls._search_blocked_pool is not _shop_utils._DRIVER_SEMAPHORE):
			cls._search_blocked = False
			cls._search_blocked_pool = None
			cls._search_blocked_reason = None
		return cls._search_blocked

	@classmethod
	def _block_search(cls, reason: str = "captcha") -> None:
		cls._search_blocked_pool = _shop_utils._DRIVER_SEMAPHORE
		cls._search_blocked_reason = reason
		cls._search_blocked = True

	def _search(self, spotify_artist: str, base_title: str, *, src_artists: list[str] | None = None) -> list[str]:
		self._search_headings = {}
		if BandcampSearch._search_is_blocked():
			return []  # Captcha schon gesehen: find_upgrade nimmt die Ersatzsuche
		# Abfrage kodiert: ein '&' im Artist ('Above & Beyond') schnitt q ab
		# (Audit 30.11.2026, bandcamp.py:288).
		query_text = f"{spotify_artist} {base_title}"
		query = quote_plus(query_text)
		search_url = f"https://bandcamp.com/search?q={query}"
		# Vorab-Besuch: dieselbe Artist-Seite, die der Ersatzweg zuerst laedt —
		# vom ersten Quell-Artist mit Slug. Bei einem Collab, dessen Erst-
		# Artist keinen Slug hat ('東京' & 'Dr. Peacock'), setzt die Seite
		# des naechsten das Cookie genauso (Gegenpruefung 04.12.2026).
		warmup_url = None
		for name in [spotify_artist, *(src_artists or [])]:
			slugs = self._site_slugs(name)
			if slugs:
				warmup_url = f"https://{slugs[0]}.bandcamp.com/music"
				break
		warmups_left = self.MAX_SEARCH_WARMUPS if warmup_url else 0
		for attempt in range(2):
			driver = None
			try:
				driver = make_firefox_driver()
				driver.set_page_load_timeout(20)

				warmed_here = False
				if warmups_left:
					# Erst die Artist-Seite im selben Browser (Cookie), dann
					# die Suche — einmal je Track (MAX_SEARCH_WARMUPS), auch
					# ueber einen zweiten Browser hinweg nicht mehr. Vorher
					# kam der Vorab-Besuch erst nach der Zwischenseite, die
					# ein frischer Browser immer bekam (Audit 04.12.2026, BC-06).
					warmed_here = True
					warmups_left -= 1
					self._log(t("Bandcamp: erst {url} (Cookie für die Suchseite), dann die Suche").format(url=warmup_url))
					driver.get(warmup_url)
					time.sleep(1)
					if _shop_utils._STOP_WAITING.is_set():
						# Stop: keine Suche mehr, keine Sperre fuer den Lauf;
						# unvollstaendig, nicht in die Skip-Liste.
						self.errored = True
						return []
				driver.get(search_url)
				time.sleep(3)

				if self._is_challenge(driver):
					# KEIN errored: find_upgrade sucht ueber die Artist-Seite
					# und DuckDuckGo weiter; erst wenn auch das scheitert,
					# ist die Suche unvollstaendig.
					if warmup_url and not warmed_here:
						# Zweiter Browser ohne Cookie, der Vorab-Besuch lief im
						# ersten (und scheiterte dort): kein Beleg fuer eine
						# Sperre — nur dieser Track nimmt den Ersatzweg
						# (Gegenpruefung 01.12.2026, bandcamp.py:500).
						self._log(t("Bandcamp: Suchseite zeigt im neuen Browser Captcha -> nur für diesen Track über Artist-Seite und DuckDuckGo"))
						self._search_fallback = True
						return []
					if not warmup_url:
						# Artist ohne Bandcamp-Adresse ('東京', '+'): kein
						# Vorab-Besuch moeglich, die Zwischenseite ist kein
						# Beleg fuer eine Sperre. Frueher sperrte sie die Suche
						# fuer den RESTLICHEN Lauf (Audit 04.12.2026, uebersehen
						# [bandcamp]). Nur dieser Track nimmt den Ersatzweg;
						# ohne Fund ist er unvollstaendig (find_upgrade).
						self._log(t("Bandcamp: Suchseite zeigt Captcha, Artist ohne Bandcamp-Adresse (kein Vorab-Besuch) -> nur für diesen Track über Artist-Seite und DuckDuckGo"))
						self._search_fallback = True
						self._search_unsure = True
						return []
					BandcampSearch._block_search("captcha")
					return []
				status = self._page_status(driver)
				if status is not None and status >= 400 and status not in (404, 410):
					# 429/5xx ohne Captcha-Marker: keine Antwort, kein "kein
					# Treffer" — unvollstaendig, die Ersatzsuche uebernimmt
					# (Audit 30.11.2026, bandcamp.py:298). Die Sperre merkt
					# sich die Ursache: Folge-Tracks ohne Fund sind dann
					# unvollstaendig (Audit 04.12.2026, BC-02).
					self._log(t("  -> HTTP {status}, Suche unvollständig").format(status=status))
					self.errored = True
					BandcampSearch._block_search("http")
					return []

				# Ohne Such-Parameter (from=search ... search_sig, je Treffer
				# ~250 Zeichen) und ohne Doppelte, in der Folge der Seite
				# (Echtlauf 01.12.2026: der Fund trug sie in die Ergebnisliste).
				# Je Treffer drei Anker: Bild (ohne Text), Trefferkopf (Titel),
				# URL — der Titel-Anker liefert den Trefferkopf fuer den
				# Vorfilter in find_upgrade (gemessen 02.12.2026).
				# Track-Seiten auf eigenen Domains von Artists/Labels
				# (echt: getmusic.teamsmileandnod.com/track/..., Audit
				# 04.12.2026, BC-01) fielen still weg. Sie zaehlen nur MIT
				# Trefferkopf: dann sortiert der Vorfilter in find_upgrade
				# fremde Titel aus, bevor eine Seite geoeffnet wird; der
				# Aufbau ihrer Anker ist nicht gemessen.
				links = []
				custom = []
				for a in driver.find_elements(By.TAG_NAME, "a"):
					href = a.get_attribute("href")
					if not href:
						continue
					parts = urlsplit(href)
					if ".bandcamp.com/track/" in href:
						bucket = links
					elif self._is_custom_track_url(parts):
						bucket = custom
					else:
						continue
					url = f"{parts.scheme}://{parts.netloc}{parts.path}"
					if url not in bucket:
						bucket.append(url)
					# Der Trefferkopf spart nur Abrufe: laesst sich der Text
					# nicht lesen (veraltetes Element), bleibt der Link ohne
					# Trefferkopf — die Suche scheitert daran nicht.
					try:
						text = a.text
					except Exception:
						text = None
					if isinstance(text, str) and url not in self._search_headings:
						head = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
						if head and not head.lower().startswith(("http://", "https://")):
							self._search_headings[url] = head
				links += [u for u in custom if u in self._search_headings and u not in links]

				if not links:
					if not self._search_answered(driver):
						# Weder Treffer noch Bandcamps Leer-Meldung (halb
						# geladen, umgebaut, fremde Hinweis-/Wartungsseite): kein
						# Beleg fuer "keine Treffer" (Audit 04.12.2026, BC-04).
						# Nur dieser Track nimmt den Ersatzweg; ohne Fund ist er
						# unvollstaendig (find_upgrade). Keine Sperre fuer den
						# Lauf: eine unklare Seite belegt keine Sperre.
						try:
							page_title = driver.title
						except Exception:
							page_title = None
						self._log(t("Bandcamp: Suchseite zeigt weder Treffer noch „keine Treffer“ ({title}) -> nur für diesen Track über Artist-Seite und DuckDuckGo").format(
							title=repr(page_title if isinstance(page_title, str) else "")))
						self._search_fallback = True
						self._search_unsure = True
						return []
					try:
						page_title = driver.title
					except Exception:
						page_title = None
					if not _search_page_recognized(page_title, query_text):
						# Kein Beleg fuer "keine Treffer" (leere Seite, fremde
						# Zwischenseite): unvollstaendig, nicht in die Skip-Liste
						# (Audit 04.12.2026). Keine Sperre fuer den Lauf.
						self._log(t("Bandcamp: Suchseite ohne Treffer und nicht als Suchseite erkennbar ({title}), Suche unvollständig").format(
							title=repr(page_title if isinstance(page_title, str) else "")))
						self.errored = True
				return links

			except Exception as e:
				self._log(f"Bandcamp Selenium Error: {e}")
				if attempt == 1:
					self.errored = True
					return []
			finally:
				safe_quit_driver(driver)
		return []

	@staticmethod
	def _search_answered(driver) -> bool:
		"""Hat die Suchseite geantwortet — Treffer (li.searchresult) oder
		Bandcamps Leer-Meldung (#search-no-results)? Nur dann sind 0 Track-
		Links ein "keine Treffer" (_NO_RESULTS_ID, BC-04). Laesst sich die
		Seite nicht lesen: nein."""
		try:
			return bool(driver.find_elements(By.CSS_SELECTOR, _RESULT_ITEM_CSS)
						or driver.find_elements(By.ID, _NO_RESULTS_ID))
		except Exception:
			return False

	@staticmethod
	def _is_custom_track_url(parts) -> bool:
		"""Track-Seite auf einer eigenen Domain eines Artists/Labels
		('https://getmusic.teamsmileandnod.com/track/still-alive-in-me'):
		http(s), ein Host ausserhalb von bandcamp.com, Pfad genau
		/track/<slug>."""
		host = (parts.hostname or "").lower()
		return (parts.scheme in ("http", "https") and "." in host
				and host != "bandcamp.com" and not host.endswith(".bandcamp.com")
				and bool(_CUSTOM_TRACK_PATH_RE.fullmatch(parts.path)))

	@staticmethod
	def _is_challenge(driver) -> bool:
		"""True, wenn statt der Seite die Bot-Abfrage (Captcha) geladen wurde."""
		try:
			title = driver.title
			if isinstance(title, str) and title.strip().lower() == _CHALLENGE_TITLE:
				return True
			source = driver.page_source
			return isinstance(source, str) and _CHALLENGE_MARKER in source
		except Exception:
			return False

	# ------------------------------
	# Ersatzsuche ohne die Suchseite
	# ------------------------------

	def _discover(self, src_artists: list[str], spotify_title: str, search_title: str) -> list[str]:
		"""Kandidaten-Track-URLs ohne Bandcamps Suchseite:

		1. DuckDuckGo "<artist> <titel> bandcamp": Track-Links mit passendem
		   Titel direkt (findet auch Label-Seiten), passende Alben zum
		   Durchsehen, und die Bandcamp-Seite des Artists, falls ihre
		   Subdomain vom Namen abweicht.
		2. Geratene Artist-Seiten <artist>.bandcamp.com: /music listet alle
		   Tracks und Alben; Alben mit passendem Titel werden geoeffnet.
		3. Fuehrt eine vorhandene Seite den Track nicht (er steckt in einem
		   Album mit anderem Namen), wird /track/<titel-slug> probiert.

		Jeder Kandidat laeuft danach durch dieselbe Pruefung wie ein Treffer
		der Suchseite (Titel, Artist, Remix, Laenge) — hier wird nur
		vorgefiltert, damit nicht fuer jeden Link ein Browser startet."""
		sp_base = normalize(clean_base_title(spotify_title))
		if not sp_base or not src_artists:
			return []

		slug_lists = [s for s in (
			self._site_slugs(a) for a in src_artists[:self.MAX_DISCOVERY_ARTISTS]
		) if s]
		compact_slugs = [s[0] for s in slug_lists]

		ddg_tracks: list[str] = []
		ddg_sites: list[str] = []
		album_pages: list[str] = []
		for url, result_title in self._ddg_results(src_artists[0], search_title):
			parts = urlsplit(url)
			m = _BAND_HOST_RE.match((parts.hostname or "").lower())
			if not m or m.group(1) in _NOT_A_BAND:
				continue
			site = f"https://{m.group(0)}"
			path = parts.path.rstrip("/")
			kind, _, slug = path.lstrip("/").partition("/")
			if kind in ("track", "album") and slug and "/" not in slug:
				# DuckDuckGo-Titel: "Kick Back | Amazingblaze" -> erster Teil.
				texts = (slug.replace("-", " "), result_title.split("|")[0])
				if any(self._title_matches(sp_base, text, album=(kind == "album")) for text in texts):
					target = ddg_tracks if kind == "track" else album_pages
					if site + path not in target:
						target.append(site + path)
			if self._host_is_artist(m.group(1), compact_slugs) and site not in ddg_sites:
				ddg_sites.append(site)

		# Reihenfolge: die Seite mit genau dem Artist-Namen (kompakt), dann
		# von DuckDuckGo genannte Seiten, die den Namen nur enthalten (hoechstens
		# MAX_DISCOVERY_DDG_SITES — "aphotic4"/"aphoticuk" sind meist Fremde),
		# zuletzt die Bindestrich-Form.
		exact_sites = [
			f"https://{slug}.bandcamp.com"
			for slug in compact_slugs + [v for s in slug_lists for v in s[1:]]
		]
		ddg_only = [s for s in ddg_sites if s not in exact_sites][:self.MAX_DISCOVERY_DDG_SITES]
		sites: list[str] = []
		for site in exact_sites[:len(compact_slugs)] + ddg_only + exact_sites[len(compact_slugs):]:
			if site not in sites:
				sites.append(site)
		sites = sites[:self.MAX_DISCOVERY_SITES]

		guess = self._track_slug(spotify_title)
		# Suchanfrage mit dem Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
		remix_author = search_remix_author(spotify_title)
		if guess and remix_author:
			guess = f"{guess}-{self._slugify(remix_author)}-remix"

		# Geraten wird nur auf Seiten mit genau dem Artist-Namen.
		links = self._scan_pages(sites, album_pages, sp_base, guess, set(exact_sites))
		for url in ddg_tracks:
			if url not in links:
				links.append(url)
		# Vor der Kappung die wahrscheinlichen Kandidaten nach vorn: eine
		# Remix-EP mit Radio Edit, Original und vier fremden Remixen warf
		# sonst das Extended an 7. Stelle weg (Audit 30.11.2026,
		# bandcamp.py:401). sorted ist stabil, sonst bleibt die Reihenfolge.
		author_slug = self._slugify(remix_author) if remix_author else ""
		links = sorted(links, key=lambda u: self._link_rank(u, spotify_title, author_slug))
		links = links[:self.MAX_DISCOVERY_LINKS]
		self._log(t("Bandcamp Kandidaten: {n}").format(n=len(links)))
		return links

	def _ddg_results(self, artist: str, search_title: str) -> list[tuple[str, str]]:
		"""(url, titel) aller DuckDuckGo-Treffer fuer "<artist> <titel> bandcamp"
		(ohne site:-Operator, wie die Hypeddit-Suche), dazu die ASCII-gefaltete
		Query, falls sie sich unterscheidet ('Aphøtic' -> 'Aphotic')."""
		query = f"{artist} {search_title} bandcamp"
		queries = [query]
		folded = _ascii_fold(query)
		if folded != query:
			queries.append(folded)

		out: list[tuple[str, str]] = []
		for q in queries:
			self._log(f"DDG Query: {q}")
			try:
				# Gemeinsame Websuche (Audit 04.12.2026, WS-01): bis zu
				# WEB_SEARCH_TRIES Versuche mit frischem DDGS samt Pause davor,
				# nur Lexikon-Treffer zaehlen nicht, Ruhe bei Totalausfall.
				results = _shop_utils.web_search(q, DDGS, max_results=30, log=self._log, sleep=time.sleep)
			except Exception as e:
				# Label-Seiten findet nur DuckDuckGo — ohne die Antwort ist
				# die Suche unvollstaendig (nicht in die Skip-Liste). Das gilt
				# AUCH fuer "No results found.": ddgs meldet damit sowohl
				# "wirklich keine Treffer" als auch "alle Suchmaschinen
				# gedrosselt/gesperrt" (HTTP 429/403/202) — nicht
				# unterscheidbar, also wie bei Hypeddit als Fehler werten.
				self._log(t("DDG Fehler: {err}").format(err=e))
				self.errored = True
				continue
			for r in results:
				url = r.get("href") or r.get("url") or ""
				if url:
					out.append((url, str(r.get("title") or "")))
		return out

	def _scan_pages(self, sites: list[str], extra_pages: list[str], sp_base: str, guess_slug: str,
					guess_sites: set[str] | None = None) -> list[str]:
		"""Laedt /music der Seiten (plus extra_pages) in EINEM Browser und
		sammelt Track-Links mit passendem Titel; Alben mit passendem Titel
		werden als naechstes geoeffnet. Zum Schluss wird fuer vorhandene
		Seiten ohne Treffer /track/<guess_slug> probiert — nur auf
		guess_sites (None = alle)."""
		found: list[str] = []
		if not sites and not extra_pages:
			return found  # z.B. Artist ohne lateinische Buchstaben: kein Browser-Start
		queue = [f"{site}/music" for site in sites] + list(extra_pages)
		seen: set[str] = set()
		alive: list[str] = []      # Seiten, die es gibt (kein 404, kein Captcha)
		hit_sites: set[str] = set()
		guessed = False
		loads = 0
		driver = None
		try:
			driver = make_firefox_driver()
			driver.set_page_load_timeout(20)
			while loads < self.MAX_DISCOVERY_PAGES:
				if not queue:
					if guessed or not guess_slug:
						break
					guessed = True
					queue = [
						f"{site}/track/{guess_slug}" for site in alive
						if site not in hit_sites and (guess_sites is None or site in guess_sites)
					]
					continue
				url = queue.pop(0)
				if url in seen:
					continue
				seen.add(url)
				loads += 1
				parts = urlsplit(url)
				site = f"{parts.scheme}://{parts.netloc}"

				self._log(t("Bandcamp Seite: {url}").format(url=url))
				driver.get(url)
				status = self._page_status(driver)
				if status in (404, 410):
					continue  # Artist-Seite/Track gibt es nicht: sauberes "nichts"
				if status is not None and status >= 400:
					# 429 (Drosselung), 5xx (Wartung): Bandcamp antwortet, aber
					# nicht mit der Seite — die Suche ist unvollstaendig, die
					# Seite zaehlt NICHT als "vorhanden, ohne Treffer".
					self._log(t("  -> HTTP {status}, Suche unvollständig").format(status=status))
					self.errored = True
					continue
				time.sleep(1)
				if self._is_challenge(driver):
					self._log(t("  -> Captcha statt Seite, Suche unvollständig"))
					self.errored = True
					continue
				if site not in alive:
					alive.append(site)

				albums = []
				for entry in driver.execute_script(_LINKS_JS) or []:
					try:
						href, title, kind = entry[0], entry[1], entry[2]
					except (IndexError, TypeError):
						continue
					if not href or not self._title_matches(sp_base, title, album=(kind == "album")):
						continue
					if kind == "track":
						hit_sites.add(site)
						if href not in found:
							found.append(href)
					elif kind == "album" and href not in seen and href not in albums:
						albums.append(href)
				queue[0:0] = albums  # Alben dieser Seite vor den uebrigen Seiten

		except Exception as e:
			self._log(f"Bandcamp Selenium Error: {e}")
			self.errored = True
		finally:
			safe_quit_driver(driver)
		return found

	@staticmethod
	def _title_problem(sp: str, full: str) -> tuple[str | None, str, float | None]:
		"""Titelpruefung einer Ueberschrift: (Grund, Basistitel, Score). Grund
		None = passt, 'lang' = viel zu lang, 'anders' = passt nicht. Eine
		Pruefung fuer Track-Seite (_title_reject) und Trefferkopf
		(_heading_may_fit)."""
		bc = normalize(clean_base_title(full))
		if len(bc.split()) > len(sp.split()) + 2:
			return "lang", bc, None
		# Leerer Basistitel (nicht-lateinische Schrift) ist nie ein
		# Titel-Match (utils.base_title_ratio, Audit 30.11.2026).
		score = base_title_ratio(sp, bc)
		# Zahlen-Tokens muessen identisch sein ('2k26' != '2k20'),
		# ein Wort nur auf einer Seite nur als Schreibvariante.
		if score < 80 or not numeric_tokens_match(sp, bc) or not _title_words_match(sp, bc):
			return "anders", bc, score
		return None, bc, score

	@staticmethod
	def _namesake_page(page_artist: str, src_artists, credits=()) -> bool:
		"""Ist der Seiten-Inhaber — oder ein Name seines Credits — bis auf
		ein Laenderkuerzel, das nur ER fuehrt, einer der Spotify-Artists? Dann
		gehoert die Seite dem Namensvetter. Gelesen an der Richtungsregel von
		artist_names_match: ungerichtet derselbe Name, gerichtet nicht — die
		beiden Vergleiche unterscheiden sich nur im Kuerzel am Shop-Namen.

		Ebenso, wenn BEIDE ein Kuerzel fuehren und die Kuerzel verschieden
		sind ('Rein (DE)' fuer Spotify 'Rein (NL)': zwei Kuerzel meinen nur
		gleich denselben Act) — ausser ein Credit der Seite (credits:
		h2-Artist, Track-Credit) nennt einen der namensgleichen
		Spotify-Artists mit DESSEN Kuerzel; dann entscheidet der Credit
		('Exceed (UK)' auf der Seite 'Exceed (NL)'). Vorher war 'Rein' auf der
		Seite von 'Rein (DE)' ein Fund (05.12.2026, NB-B-1).

		Ein Name, der selbst — mit gleichem Kuerzel oder beidseitig ohne —
		ein Spotify-Artist dieses Tracks ist, ist nie der eines
		Namensvetters (Track zweier namensgleicher Acts); das gilt auch
		fuer einen Namen aus dem Credit einer Seite mehrerer Acts ('Kai (UK)
		& Exceed' fuer die Spotify-Artists 'Kai' und 'Kai (UK)')."""
		def core_code(name):
			return _shop_utils._core_artist_tokens(_shop_utils._artist_tokens(name))

		names = [page_artist] + split_artist_credit(page_artist)
		credit_names = [n for c in credits if c for n in [c] + split_artist_credit(c)]
		for name in names:
			if any(artist_names_match(src, name, strict_country=True) for src in src_artists):
				continue
			core, code = core_code(name)
			twins = [src for src in src_artists if artist_names_match(" ".join(core_code(src)[0]), " ".join(core))]
			for src in src_artists:
				if artist_names_match(src, name) and not artist_names_match(src, name, spotify_first=True):
					return True
				src_code = core_code(src)[1]
				if (src in twins and src_code and code and src_code != code
						and not any(artist_names_match(twin, c, strict_country=True)
									for twin in twins for c in credit_names)):
					return True
		return False

	def _title_reject(self, sp: str, full: str) -> str | None:
		"""Titelpruefung einer Track-Seite: None = passt, sonst die Logzeile."""
		why, bc, score = self._title_problem(sp, full)
		self._log(f"SP: {sp}")
		self._log(f"BC: {bc}")
		if why == "lang":
			return t("Bandcamp: Titel viel zu lang / offensichtlich falsch")
		self._log(f"FUZZ SCORE: {score}")
		if why == "anders":
			return t("Bandcamp: Titel passt nicht: {title}").format(title=full)
		return None

	@staticmethod
	def _split_heading(raw: str) -> tuple[str | None, str, str | None]:
		"""Ueberschrift einer Track-Seite -> (Artist oder None, Titel, Mix oder
		None): die letzte runde Klammer ist der Mix, 'Artist - Titel' wird
		getrennt. Von _parse_page und vom Vorfilter der Suchtreffer benutzt."""
		mix = None
		m = re.search(r"\(([^)]*)\)$", raw)
		if m:
			mix = m.group(1).strip()
			raw = raw[:m.start()].strip()

		artist = None
		title = raw.strip()
		if " - " in raw:
			left, right = (p.strip() for p in raw.split(" - ", 1))
			# 'Kick Back - Extended Mix' hat keinen Artist: ein rechter
			# Teil, der den Basistitel nicht aendert, ist eine reine
			# Mix-/Remix-Angabe — frueher wurde 'Kick Back' zum Artist
			# und 'Extended Mix' zum Titel (Audit 30.11.2026, Nachtrag 1).
			# Beurteilt wird nur der rechte Teil: ein 'feat. X' links
			# schnitt sonst alles ab ('Artist feat. X - Titel' blieb
			# ungetrennt, Gegenpruefung 01.12.2026, bandcamp.py:758).
			if clean_base_title(f"x - {right}") != clean_base_title("x"):
				artist, title = left, right
		return artist, title, mix

	@classmethod
	def _heading_may_fit(cls, sp: str, heading: str) -> bool:
		"""Koennte die Track-Seite zu diesem Trefferkopf die Titelpruefung
		bestehen? Dieselbe Zerlegung und Pruefung wie auf der Seite; dazu
		grosszuegig — auch ungetrennt und ohne Werbe-/Katalog-Klammer (die
		Seite wertet das als unvollstaendig, nicht als "passt nicht")."""
		raw = (heading or "").replace("–", "-").replace("—", "-").strip()
		_artist, title, mix = cls._split_heading(raw)
		full = title + (f" ({mix})" if mix else "")
		for cand in (full, raw, _NOISE_BRACKET_RE.sub("", full).strip(), _NOISE_BRACKET_RE.sub("", raw).strip()):
			if cand and cls._title_problem(sp, cand)[0] is None:
				return True
		return False

	@classmethod
	def _heading_remix_fits(cls, spotify_title: str, heading: str) -> bool:
		"""Koennte die Track-Seite zu diesem Trefferkopf die Remix-Pruefung
		bestehen? Dieselbe Zerlegung (_split_heading) und dieselbe Pruefung
		(remix_status_matches, ohne Artist-Liste) wie auf der Seite — auf dem
		ZERLEGTEN Kopf, damit ein Artist-Name mit Mix-Wort ('Remix Kid - ...')
		nicht als Remix gilt (BC-05, 04.12.2026)."""
		raw = (heading or "").replace("–", "-").replace("—", "-").strip()
		_artist, title, mix = cls._split_heading(raw)
		full = title + (f" ({mix})" if mix else "")
		return remix_status_matches(spotify_title, full, "bandcamp")

	@staticmethod
	def _title_matches(sp_base: str, text, album: bool = False) -> bool:
		"""Vorfilter: koennte `text` (Linktext, Slug, Suchtreffer-Titel) der
		gesuchte Track sein? Gleiche Schwelle wie die Pruefung der Track-Seite
		in find_upgrade (Fuzz >= 80, Zahlen-Tokens identisch). album=True:
		Sammelwoerter des Album-Namens ('(Remixes)', 'EP') zaehlen nicht."""
		text = str(text or "")
		if album:
			text = _ALBUM_WORDS_RE.sub(" ", text)
		variants = [text]
		first_line = next((ln for ln in text.splitlines() if ln.strip()), "")
		if first_line.strip() != text.strip():
			variants.append(first_line)   # Raster-Link mit Artist-Zeile darunter
		for v in list(variants):
			if " - " in v:
				variants.append(v.split(" - ", 1)[1])   # Label-Seite: "Artist - Titel"
		for v in variants:
			bc = normalize(clean_base_title(" ".join(v.split())))
			if base_title_ratio(sp_base, bc) >= 80 and numeric_tokens_match(sp_base, bc):
				return True
		return False

	@staticmethod
	def _link_rank(url: str, spotify_title: str, author_slug: str) -> tuple[int, int]:
		"""Sortierschluessel eines Kandidaten nach seinem Slug (kleiner =
		frueher pruefen): passende Fassung bzw. der gesuchte Remixer vorn,
		innerhalb davon extended/club. Nur Reihenfolge — geprueft wird
		jeder Kandidat danach voll."""
		slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
		words = slug.split("-")
		longer = 0 if ("extended" in words or "club" in words) else 1
		if author_slug:
			fits = f"-{author_slug}-" in f"-{slug}-"
		else:
			fits = same_version(spotify_title, " ".join(words))
		return (0 if fits else 1, longer)

	@staticmethod
	def _host_is_artist(sub: str, compact_slugs: list[str]) -> bool:
		"""Gehoert die Subdomain einem der Quell-Artists? Gleich, oder der
		Artist-Name steckt erkennbar darin ("amazingblazemusic"). Kurze Namen
		zaehlen nur exakt — "mbk" steckt auch in "mbkheem" (fremder Artist)."""
		sub = sub.replace("-", "")
		for slug in compact_slugs:
			if sub == slug:
				return True
			if len(slug) >= 6 and (slug in sub or fuzz.ratio(sub, slug) >= 85):
				return True
		return False

	@staticmethod
	def _slugify(text: str) -> str:
		return re.sub(r"[^a-z0-9]+", "-", normalize(text or "")).strip("-")

	@staticmethod
	def _site_slugs(artist: str) -> list[str]:
		"""Moegliche Bandcamp-Subdomains eines Artists: "Bailey Ibbs" ->
		["baileyibbs", "bailey-ibbs"], "Kos:mo" -> ["kosmo", "kos-mo"]."""
		words = re.sub(r"[^a-z0-9 ]", "", normalize(artist or "")).split()
		if not words:
			return []
		compact, dashed = "".join(words), "-".join(words)
		return [compact] if dashed == compact else [compact, dashed]

	@staticmethod
	def _track_slug(title: str) -> str:
		"""Bandcamp-Slug des Basis-Titels: "Kick Back - Radio Edit" ->
		"kick-back", "Don't Stop (Extended Mix)" -> "dont-stop" (Bandcamp
		laesst Apostrophe weg)."""
		raw = re.sub(r"['’`´]", "", title or "")
		return re.sub(r"[^a-z0-9]+", "-", clean_base_title(raw)).strip("-")

	@staticmethod
	def _page_status(driver) -> int | None:
		"""HTTP-Status der geladenen Seite oder None, wenn nicht ermittelbar
		(alter Firefox ohne responseStatus -> 0, Skript-Fehler). _parse_page
		behandelt None ohne trackTitle wie einen transienten Fehler;
		_scan_pages und _search lesen None als 'Seite vorhanden' — sonst
		hielte ein dauerhaft alter Firefox jeden Track aus der Skip-Liste
		(Audit 30.11.2026, bandcamp.py:481)."""
		try:
			status = driver.execute_script(_NAV_STATUS_JS)
		except Exception:
			return None
		if isinstance(status, bool) or not isinstance(status, int) or status <= 0:
			return None
		return status

	def _parse_page(self, url: str) -> dict:
		self._log(f"BANDCAMP SELENIUM OPEN: {url}")
		driver = None
		try:
			driver = make_firefox_driver()
			driver.set_page_load_timeout(20)
			driver.get(url)
			time.sleep(3)

			try:
				h2 = driver.find_element(By.CSS_SELECTOR, "h2.trackTitle")
				raw = h2.text.strip()
			except:
				# Ohne Titel: geloeschte Seite (404/410 -> kein errored) von
				# Render-Fehler/Captcha (Status 200 oder unbekannt -> errored)
				# unterscheiden.
				status = self._page_status(driver)
				if status in (404, 410):
					raise _PageGone(status)
				raise RuntimeError(t("Bandcamp: Konnte trackTitle nicht finden"))

			raw = raw.replace("–", "-").replace("—", "-").strip()

			artist, title, mix = self._split_heading(raw)

			length = None
			length_unreadable = False
			try:
				total = driver.find_element(By.CSS_SELECTOR, "span.time_total")
			except:
				total = None   # Track nicht abspielbar: keine Laenge, kein Fehler
			if total is not None:
				length = _time_to_sec(total.text)
				length_unreadable = length is None

			# Seiten-Artist fuer die Korroboration in find_upgrade: das
			# byArtist-Feld bzw. der Band-Name in der Sidebar. Auf
			# Label-Pages ist das das Label — dann traegt der h2-Artist.
			page_artist = None
			for sel in ('[itemprop="byArtist"] a', "#band-name-location .title"):
				try:
					el = driver.find_element(By.CSS_SELECTOR, sel)
					txt = (el.text or "").strip()
					if txt:
						page_artist = txt
						break
				except:
					pass

			# Track-Artist: die "von <Artist>"-Zeile unter dem Titel. Auf einer
			# Label-Seite der EINZIGE Ort, an dem der Artist steht — der h2
			# traegt nur den Titel, page_artist ist das Label. Das fruehere
			# [itemprop="byArtist"] gibt es auf Bandcamp nicht mehr; ohne diese
			# Zeile wurde jeder Label-Track mit "Artist passt nicht" verworfen
			# (14.11.2026: Aphøtic - Ethereal auf synthesislabel.bandcamp.com).
			# Quelle 1: og:title "<Titel>, by <Artist>" (sprachunabhaengig);
			# Quelle 2: der letzte Link der Zeile ("aus <Album> von <Artist>").
			track_artist = None
			try:
				og = driver.execute_script(_OG_TITLE_JS)
				if isinstance(og, str) and ", by " in og:
					track_artist = og.rsplit(", by ", 1)[1].strip() or None
			except:
				pass
			if not track_artist:
				try:
					by_links = driver.find_elements(By.CSS_SELECTOR, "#name-section h3 a")
					txt = (by_links[-1].text or "").strip()
					if isinstance(txt, str) and txt:
						track_artist = txt
				except:
					pass

			self._log(f"BANDCAMP PARSED: {title} | {artist} | {track_artist} | {page_artist} | {length}")
			return {
				"title": title, "artist": artist, "track_artist": track_artist,
				"page_artist": page_artist, "length": length, "mix": mix,
				"length_unreadable": length_unreadable,
			}

		finally:
			safe_quit_driver(driver)
