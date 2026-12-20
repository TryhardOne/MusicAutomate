"""
Hypeddit Search - Durchsucht Hypeddit via DuckDuckGo (DDGS, ohne site:-Operator).

Usage:
    from musicautomate.shops.hypeddit import HypedditSearch

    searcher = HypedditSearch(log=print)

    # Alle Free-Download-Tracks für einen Query
    tracks = searcher.search("artist title")
    # -> [{"title": ..., "artist": ..., "genre": ..., "uid": ..., "hypeddit_url": ...}, ...]

    # Exakten Track-URL suchen (inkl. Remixer)
    url = searcher.find_track_url("Artist", "Track Title (Remixer Remix)")
    # -> "https://hypeddit.com/..." oder None
"""

import json
import math
import re
import time
import random
import unicodedata
import requests
from urllib.parse import urlparse
from ddgs import DDGS

from musicautomate.shops.utils import TRANSLIT_MAP, exceeds_max_len
from musicautomate.shops.utils import artist_names_match, artist_credit_variants, split_artist_credit_for
# 404/410 = Seite weg (endgueltig), kein errored — seit 13.10.2026 als
# utils.is_gone mit Hardtunes/Blackreaper geteilt.
from musicautomate.shops.utils import is_gone as _is_gone
from musicautomate.shops.utils import web_search
from musicautomate.core.i18n import t

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


# Pfade die definitiv keine Download-Gate-Seiten sind
_SKIP_PATHS = {
	"/newreleases", "/newreleases/downloads", "/music", "/music/genre",
	"/pricing", "/about", "/blog", "/contact", "/help", "/terms",
	"/privacy", "/login", "/register", "/dashboard",
}


_FREE_DOWNLOAD_PATTERN = re.compile(
	r"[\(\[\*\s]*"
	r"(free\s*(download|dl)|buy\s*=\s*free\s*(download|dl)|no\s*copyright)"
	r"[\)\]\*\s]*",
	re.IGNORECASE,
)


def _ascii_fold(s: str) -> str:
	"""Faltet Sonderbuchstaben (ø, æ, œ, ß, ł, đ, ð, þ ...) auf ASCII.

	NOETIG, weil diese KEINE kombinierenden Zeichen sind: unicodedata.NFKD +
	combining-Strip laesst 'ø' (U+00F8) unveraendert. Erst diese explizite
	Translit-Tabelle (geteilt mit shops.utils.normalize) macht 'Trypdø' -> 'Trypdo'.
	"""
	for k, v in TRANSLIT_MAP.items():
		s = s.replace(k, v)
	return s


def _normalize(s: str) -> str:
	"""Normalisiert einen String für Vergleiche: lowercase, Leerzeichen kollabieren, Akzente entfernen.
	Entfernt ausserdem gaengige 'Free Download'-Suffixe die Hypeddit an Titel anhängt.

	Wendet zuerst _ascii_fold an, damit Sonderbuchstaben wie 'ø' identisch zur
	restlichen Pipeline (shops.utils.normalize, TRANSLIT_MAP-aware) gefaltet werden —
	sonst matchte ein Hypeddit-Track mit ASCII-Artist ('Trypdo') nie gegen die
	Spotify-Schreibweise ('Trypdø'). Der _FREE_DOWNLOAD_PATTERN-Strip bleibt erhalten
	(deshalb KEIN 1:1-Tausch gegen utils.normalize)."""
	s = _ascii_fold(s)
	s = unicodedata.normalize("NFKD", s)
	s = "".join(c for c in s if not unicodedata.combining(c))
	s = _FREE_DOWNLOAD_PATTERN.sub(" ", s)
	return " ".join(s.lower().split())


def _normalize_strict(s: str) -> str:
	"""Wie _normalize, entfernt zusaetzlich alle Sonderzeichen (behält nur Buchstaben/Zahlen/Leerzeichen).
	Wird für den Fallback-Vergleich genutzt um z.B. '&' vs Leerzeichen zu egalisieren."""
	s = _normalize(s)
	s = re.sub(r"[^a-z0-9\s]", " ", s)
	return " ".join(s.split())


def _is_collab_credit(credit: str, all_artists) -> bool:
	"""Ist `credit` ein Collab-Credit ("Benefice & Enfor") des Quell-Tracks?

	Nur echte Mehrteiler (split_artist_credit_for >= 2; ein Quell-Artist mit
	eigenem Verbinder wie "Gizmo & Mac" ist EIN Teil) zaehlen — ein einzelner
	Name laeuft in Pass 1 direkt ueber artist_names_match gegen den
	Erst-Artist (_gate_match_pass). Die fruehere Sonderregel 'Solo nur bei
	normalisierter Gleichheit' (Begruendung: Fuzzy-Schwelle) ist seit dem
	Audit 04.12.2026 (HY-03/KA-01) weg: artist_names_match hat seit 30.11.
	keine Fuzzy-Schwelle mehr ('Benefice'/'Benefise' = False), und der
	Collab-Weg nahm 'Straikerz & Villain' an, solo 'Straikerz' nicht.
	Erst-Artist in einem Teil + jeder Teil ein Quell-Artist, Teil fuer Teil
	per artist_names_match. BEWUSST ohne den ungeteilten Shortcut von
	utils.artist_credit_matches: der liess 'Benefice & JD' (Zusatz-Token
	<= 2 Zeichen = "harmlos") als Collab von Benefice durch (Review 2026-11).
	Der Ein-Namen-Fall ('Florence and the Machine') laeuft in Pass 1 als
	einzelner Name (artist_names_match gegen den Erst-Artist).
	all_artists sind die Spotify-Namen (spotify_first: Laenderkuerzel nur
	im Gate-Credit = anderer Act; Audit 04.12.2026, vierte Welle, Paket lk)."""
	srcs = [a for a in (all_artists or []) if a and str(a).strip()]
	if not srcs:
		return False
	# Gegen beide Zerlegungen (utils.artist_credit_variants), wie SoundCloud.
	for parts in artist_credit_variants(credit, srcs):
		if len(parts) < 2:
			continue
		if not any(artist_names_match(srcs[0], p, spotify_first=True) for p in parts):
			continue
		if all(any(artist_names_match(s, p, spotify_first=True) for s in srcs) for p in parts):
			return True
	return False


# Ein reines 'Original Mix' am Ende ist dieselbe Fassung wie ohne Angabe
# (Spotify 'X - Original Mix', Gate 'X' oder 'X (Original Mix)').
_ORIGINAL_MIX_TAIL = re.compile(r"\s+original\s+mix$")


def _title_key(s: str) -> str:
	"""Vergleichsschluessel fuer Titel: _normalize ohne Satzzeichen (Klammern,
	Bindestriche, Apostrophe fallen weg — Woerter und Reihenfolge bleiben
	gleich) und ein reines ' original mix' am Ende wird gestrichen.

	Audit 30.11.2026, hypeddit.py:319: der Vergleich ueber _normalize liess
	Satzzeichen stehen, Spotify 'Recalibrate - Original Mix' traf das Gate
	'Recalibrate (Original Mix)' nie, 'Halloween - X Remix' nie
	'Halloween (X Remix)'. Andere Mix-Angaben (Extended, Remix) bleiben
	Teil des Schluessels und muessen auf beiden Seiten stehen."""
	# Nur Satzzeichen (und _) streichen, Schriftzeichen jeder Schrift
	# bleiben: _normalize_strict behielt nur [a-z0-9], kyrillische/CJK-
	# Titel schrumpften auf ihre lateinischen Reste und fremde Titel
	# desselben Artists galten als gleich (Audit
	# 30.11.2026).
	s = re.sub(r"[^\w\s]|_", " ", _normalize(s or ""))
	return _ORIGINAL_MIX_TAIL.sub("", " ".join(s.split()))


# Gast-Credit im Titel: in Klammern '(feat. X)', '(ft. X)', '(featuring X)',
# '(with X)'; ohne Klammer nur feat./ft./featuring am Titelende — ein 'with'
# ohne Klammer ist ein Titelwort ('Stay With Me').
_TITLE_GUEST_BRACKET_RE = re.compile(
	r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^\(\)\[\]]+?)\s*[\)\]]",
	re.IGNORECASE,
)
_TITLE_GUEST_TAIL_RE = re.compile(
	r"\s+(?:feat\.?|ft\.?|featuring)\s+([^\(\)\[\]]+?)\s*$",
	re.IGNORECASE,
)


def _strip_proven_guests(title: str, known, *, known_is_spotify: bool):
	"""Streicht die Gast-Credits aus `title`, wenn JEDER dort genannte Name
	einem Namen aus `known` entspricht (artist_names_match).

	known_is_spotify: True = `known` sind die Spotify-Artists und `title` der
	Gate-Titel; False = `known` ist der Gate-Credit und `title` der
	Spotify-Titel. Danach richtet sich die Laenderkuerzel-Regel
	(spotify_first, Audit 04.12.2026, vierte Welle, Paket lk).

	Rueckgabe: (Titel ohne Gaeste, Gast-Namen) oder None, wenn der Titel
	keinen Gast-Credit traegt oder ein Gast nicht belegt ist — dann bleibt
	der Gast Teil des Titels und das Gate ein anderer Track (Gegenpruefung
	01.12.2026, R1)."""
	known = [k for k in (known or []) if k and str(k).strip()]
	if not title or not known:
		return None
	guests: list[str] = []

	def _take(m):
		guests.append(m.group(1))
		return " "

	rest = _TITLE_GUEST_TAIL_RE.sub(_take, _TITLE_GUEST_BRACKET_RE.sub(_take, title))
	if not guests:
		return None
	names: list[str] = []
	for guest in guests:
		for parts in artist_credit_variants(guest, known):
			if parts and all(any(
					artist_names_match(k, p, spotify_first=True) if known_is_spotify
					else artist_names_match(p, k, spotify_first=True)
					for k in known) for p in parts):
				names.extend(parts)
				break
		else:
			return None
	return rest, names


def _gate_match_pass(gate_artist: str, gate_title: str, artist: str, title: str, all_artists=None):
	"""Gehoert ein Hypeddit-Gate (Artist/Titel aus jsonGateData) zum gesuchten Track?

	Rueckgabe: 1 = Artist und Titel gleich (Pass 1), 2 = Remixer/Uploader als
	Artist, 'Artist Titel' steht als Gate-Titel (Pass 2), 3 = Collab-Credit
	vor dem Separator im Gate-Titel (Pass 2b), None = anderer Track.
	Kleinere Zahl = staerkerer Beleg. Gemeinsam genutzt von find_track_url
	und resolve_gate_url (Audit 30.11.2026, hypeddit.py:383: die von
	SoundCloud gelieferte Gate-URL wurde ohne jeden Abgleich uebernommen).
	Ein leerer Titel-Schluessel ist nie ein Match (Audit 30.11.2026,
	bandcamp.py:215)."""
	title_key = _title_key(title)
	if not title_key:
		return None
	gate_artist = gate_artist or ""
	gate_title = gate_title or ""
	gate_key = _title_key(gate_title)

	# Pass 1: Artist + Titel. Collab: Gate-Artist darf der Credit
	# "Benefice & Enfor" sein (_is_collab_credit).
	# Gast-Credits im Titel (R1, Gegenpruefung 01.12.2026): ein
	# '(feat. X)' im Gate-Titel faellt weg, wenn X ein Spotify-Artist ist;
	# ein '(feat. X)' im Spotify-Titel, wenn X im Gate-Artist steht — dann
	# darf der Gate-Artist auch der Credit mit X sein. Unbelegte Gaeste
	# bleiben Teil des Titels.
	srcs = list(all_artists) if all_artists else [artist]
	title_keys = {title_key}
	gate_keys = {gate_key}
	stripped = _strip_proven_guests(gate_title, srcs, known_is_spotify=True)
	if stripped and _title_key(stripped[0]):
		gate_keys.add(_title_key(stripped[0]))
	stripped = _strip_proven_guests(title, split_artist_credit_for(gate_artist, srcs), known_is_spotify=False)
	if stripped and _title_key(stripped[0]):
		title_keys.add(_title_key(stripped[0]))
		srcs = srcs + stripped[1]
	# Solo-Credit wie im Kern und wie der Collab-Weg ueber artist_names_match
	# ('Dr Peacock' = 'Dr. Peacock', 'Mad Dog' = 'Dj Mad Dog', 'Straikerz' =
	# 'The Straikerz'; Audit 04.12.2026 HY-03/KA-01). Die normalisierte
	# Gleichheit bleibt davor, damit kein bisheriger Treffer wegfaellt.
	# Spotify-Name zuerst: ein Laenderkuerzel nur am Gate ist ein anderer Act
	# ('dBL (UK)' fuer 'DBL', Audit 04.12.2026, vierte Welle, Paket lk).
	norm_artist = _normalize(artist or "")
	artist_ok = (
		(norm_artist and (_normalize(gate_artist) == norm_artist or artist_names_match(artist, gate_artist, spotify_first=True)))
		or _is_collab_credit(gate_artist, srcs)
	)
	if artist_ok and title_keys & gate_keys:
		return 1

	# Pass 2: Remixer/Uploader als Artist, der Originalkuenstler steckt im
	# Titel (z.B. "OrigArtist - Title (Remixer Bootleg)").
	if _title_key(f"{artist} {title}") == gate_key:
		return 2

	# Pass 2b (Collab): Gate-Titel "Benefice & Enfor - Halloween" — der Teil
	# vor dem ersten Separator muss ein Collab-Credit des Quell-Tracks sein,
	# der Rest dem Titel entsprechen.
	if all_artists:
		for sep in (" - ", " – ", " — "):
			if sep in gate_title:
				credit, rest = gate_title.split(sep, 1)
				if _is_collab_credit(credit, all_artists) and _title_key(rest) == title_key:
					return 3
				break
	return None


class _GatePageError(Exception):
	"""HTTP 200, aber die Seite ist nachweislich keine lesbare Antwort:
	Cloudflare-Zwischenseite (blocked=True), leerer Body oder eine Gate-Seite
	(step_array vorhanden), deren Gate-Daten sich nicht lesen lassen. Die
	Aufrufer setzen dafuer errored wie bei einem Netzfehler (Audit
	04.12.2026, HY-05)."""

	def __init__(self, message: str, blocked: bool = False):
		super().__init__(message)
		self.blocked = blocked


# Eindeutige Merkmale einer Cloudflare-Zwischenseite. BEWUSST nicht
# '/cdn-cgi/challenge-platform/': das Bot-Management-Skript steckt auch in
# normal ausgelieferten Seiten. Nur geprüft, wenn die Seite weder
# step_array noch jsonGateData hat: Hypeddit setzt den Gate-Titel an den
# Anfang des <title>, ein Gate 'Just a Moment' ist keine Zwischenseite.
_CHALLENGE_RE = re.compile(r"<title>\s*Just a moment|cf[-_]chl", re.IGNORECASE)
_STEP_ARRAY_RE = re.compile(r"var\s+step_array\s*=")
# Rahmen jeder echten Hypeddit-Seite (alle 10 gespeicherten Seiten,
# 04.12.2026): <meta property="og:site_name" content="Hypeddit"> und
# 'Hypeddit' im <title>.
_SITE_NAME_RE = re.compile(r"<meta\b[^>]*og:site_name[^>]*content=[\"']\s*hypeddit\s*[\"']", re.IGNORECASE)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _is_hypeddit_page(html: str) -> bool:
	"""Traegt die Seite den Rahmen von Hypeddit (og:site_name oder der Name
	im <title>)? Sonst ist eine Seite ohne Gate-Daten kein Beleg fuer "kein
	Free Download" (Audit 04.12.2026)."""
	if _SITE_NAME_RE.search(html or ""):
		return True
	m = _TITLE_RE.search(html or "")
	return bool(m and "hypeddit" in m.group(1).lower())


# Laenge der Gate-Fassung in ms, echt: <input type="hidden" name="duration"
# id="duration" value="168000" /> (leer bei manchen Gates).
_DURATION_INPUT_RE = re.compile(r"<input\b[^>]*\bid=[\"']duration[\"'][^>]*>", re.IGNORECASE)
_VALUE_ATTR_RE = re.compile(r"\bvalue=[\"'](\d*)[\"']", re.IGNORECASE)


def _parse_duration(html: str) -> float | None:
	"""Gate-Laenge in Sekunden aus dem duration-Feld, None wenn leer/fehlt."""
	m = _DURATION_INPUT_RE.search(html or "")
	if not m:
		return None
	v = _VALUE_ATTR_RE.search(m.group(0))
	if not (v and v.group(1)):
		return None
	ms = int(v.group(1))
	return ms / 1000 if ms > 0 else None


def _is_blocked(exc: BaseException) -> bool:
	"""429/403, Timeout oder Verbindungsabbruch: Hypeddit drosselt, blockt oder
	haengt. Weitere Abrufe verschaerfen die Sperre nur (Audit 30.11.2026,
	hypeddit.py:240). Andere HTTP-Fehler (z.B. 500 einer einzelnen kaputten
	Seite) zaehlen nicht, sonst fiele ein dahinter liegendes Gate bei jedem
	Lauf weg."""
	if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
		return True
	if isinstance(exc, _GatePageError):
		return exc.blocked
	resp = getattr(exc, "response", None)
	return isinstance(exc, requests.HTTPError) and resp is not None and getattr(resp, "status_code", None) in (403, 429)


def _is_track_url(url: str) -> bool:
	"""Prüft ob eine Hypeddit-URL eine Download-Gate-Seite sein könnte."""
	parsed = urlparse(url)
	if "hypeddit.com" not in parsed.netloc:
		return False

	path = parsed.path.rstrip("/")

	# /link/ = Streaming Smart-Links (Spotify/Apple Music etc.) - kein Download
	if path.startswith("/link/"):
		return False

	# Explizite Track-URLs
	if "/track/" in path:
		return True

	# Bekannte Nicht-Track-Pfade skippen
	if path in _SKIP_PATHS:
		return False
	for skip in _SKIP_PATHS:
		if path.startswith(skip + "/"):
			return False

	# Short-URLs: /abc123 oder /username/trackname (genau 1-2 Segmente)
	segments = [s for s in path.split("/") if s]
	if len(segments) in (1, 2):
		return True

	return False


def _extract_js_value(html: str, key: str) -> str:
	"""Extrahiert einen Wert aus jsonGateData['key'] = 'value' Zuweisungen."""
	pattern = rf"""jsonGateData\[['"]({re.escape(key)})['"]\]\s*=\s*['"]([^'"]*?)['"]"""
	m = re.search(pattern, html)
	return m.group(2) if m else ""


class HypedditSearch:
	"""
	Durchsucht Hypeddit via DuckDuckGo nach Free Download Gates.
	Nutzt DDGS ohne site:-Operator und filtert Ergebnisse nach hypeddit.com URLs.

	Args:
		log: Optionaler Logging-Callback (z.B. print). Wenn None, kein Output.
		spotify_len: Laenge des Spotify-Tracks in Sekunden. Ein Gate, dessen
			duration-Feld nachweislich kuerzer ist, gilt nicht als Fund
			(Teaser, Short Edit). None = Laenge unbekannt, wie bisher.
	"""

	# Kuerzer als die Spotify-Laenge um mehr als diese Sekunden = andere
	# (kuerzere) Fassung, wie SoundCloud._LEN_TOLERANCE. Gleich lang bleibt
	# ein Fund (Free Download statt laenger, bekannte Entscheidung; Audit
	# 04.12.2026 HY-01).
	_LEN_TOLERANCE = 5

	def __init__(self, log=None, spotify_len=None):
		self._log = log or (lambda _: None)
		self._spotify_len = spotify_len
		# True wenn die Suche transient fehlschlug (DDG/Netz). Der Finder
		# schreibt einen so fehlgeschlagenen Track NICHT in die Skip-Liste.
		self.errored: bool = False
		# True wenn Hypeddit selbst sperrte (403/429, Timeout, Verbindung weg;
		# _is_blocked). Getrennt von errored: ein HTTP 500 einer einzelnen
		# Seite ist errored, aber keine Sperre. Der Finder laesst nach einer
		# Sperre der Gate-Seite die Websuche weg (R2, Gegenpruefung
		# 01.12.2026).
		self.blocked: bool = False
		# Abbruch-Praedikat fuer search(), nur waehrend find_track_url gesetzt.
		self._stop_when = None
		# Laenge des gefundenen Gates in ganzen Sekunden (abgeschnitten wie die
		# Spotify-Laenge im Finder), None ohne duration-Feld oder ohne Fund.
		# Der Finder zeigt sie in der Fundzeile wie bei SoundCloud (Audit
		# 04.12.2026, HY-01, Rest).
		self.found_len: int | None = None

	@staticmethod
	def _whole_seconds(duration) -> int | None:
		"""Gate-Laenge (Sekunden, float) als ganze Sekunden, None wenn unbekannt."""
		if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0:
			return int(duration)
		return None

	def _is_shorter(self, duration) -> bool:
		"""Ist das Gate nachweislich kuerzer als der Spotify-Track (mehr als
		_LEN_TOLERANCE)? Ohne Gate- oder Spotify-Laenge: False (ungeprueft)."""
		sp = self._spotify_len
		return (
			isinstance(sp, (int, float)) and sp > 0
			and isinstance(duration, (int, float)) and duration > 0
			and duration < sp - self._LEN_TOLERANCE
		)

	def _is_too_long(self, duration) -> bool:
		"""Ist das Gate zu lang fuer eine Fassung desselben Tracks (DJ-Mix,
		Album als ein Stueck)? Dieselbe Grenze wie im Spotify-Schritt
		(utils.exceeds_max_len; ohne Spotify-Laenge gilt dort der Zuschlag
		allein). Ohne Gate-Laenge: False (Audit 04.12.2026)."""
		return isinstance(duration, (int, float)) and duration > 0 and exceeds_max_len(self._spotify_len, duration)

	def _is_wrong_length(self, duration, url: str) -> bool:
		"""Kuerzer oder zu lang (mit Grund im Log): kein Fund, kein errored."""
		if self._is_shorter(duration):
			self._log_shorter(duration, url)
			return True
		if self._is_too_long(duration):
			# Aufgerundet: abgeschnitten nannte die Zeile bei 768,5 s genau den
			# erlaubten Wert (wie SoundCloud "Upload zu lang").
			self._log(t("Hypeddit: Gate zu lang ({gate}s): {url}").format(gate=math.ceil(duration), url=url))
			return True
		return False

	def _log_shorter(self, duration, url: str):
		self._log(t("Hypeddit: Gate kürzer als das Original ({gate}s < {sp}s): {url}").format(
			gate=int(duration), sp=self._spotify_len, url=url))

	def _ddg_search(self, query: str, max_results: int = 30) -> list[str]:
		"""
		Sucht via DDGS ohne site:-Operator und gibt gefilterte Hypeddit-Track-URLs zurück.
		'hypeddit.com' wird dem Query angehängt damit DDG relevant indexierte Seiten bevorzugt.

		Setzt NEBEN der rohen Query eine ASCII-gefaltete Variante ab (z.B.
		'Trypdø ...' -> 'Trypdo ...'), falls sie sich unterscheidet, und vereint die
		Treffer — analog zum SoundCloud-Fallback (soundcloud.py). So bleibt die Gate-
		Seite auch dann auffindbar, wenn DuckDuckGo das Sonderzeichen nicht selbst
		faltet (der Hypeddit-Slug nutzt die ASCII-Form, z.B. hypeddit.com/trypd/...).
		"""
		queries = [query]
		folded = _ascii_fold(query)
		if folded != query:
			queries.append(folded)

		urls: list[str] = []
		for q in queries:
			ddg_query = f"{q} hypeddit.com"
			self._log(f"DDG Query: {ddg_query}")

			try:
				# Bis zu WEB_SEARCH_TRIES Versuche mit frischem DDGS (Zufalls-
				# kennung) samt Pause davor; leer, Ausnahme oder nur Lexikon-
				# Treffer = nicht beantwortet (Audit 04.12.2026, WS-01).
				# Faellt nur eine einzelne Engine aus, kommen die Treffer der
				# uebrigen ohne Fehler zurueck — bekannte Grenze, wie bei
				# Bandcamp (Audit 30.11.2026, hypeddit.py:194, bewusst offen).
				results = web_search(ddg_query, DDGS, max_results=max_results, log=self._log, sleep=time.sleep)
			except Exception as e:
				self._log(t("DDG Fehler: {err}").format(err=e))
				self.errored = True
				continue

			self._log(t("DDG Treffer gesamt: {n}").format(n=len(results)))

			for r in results:
				url = r.get("href") or r.get("url") or ""
				if _is_track_url(url) and url not in urls:
					urls.append(url)

		return urls

	def search(self, query: str, max_results: int = 30) -> list:
		"""
		Sucht auf Hypeddit nach Free Downloads für den gegebenen Query.

		Args:
			query:       Suchbegriff (Artist, Titel, Keywords)
			max_results: Max DDG-Ergebnisse (default 30)

		Returns:
			Liste von dicts:
			  {
			    "title": str,
			    "artist": str,
			    "genre": str,
			    "uid": str,
			    "hypeddit_url": str,
			    "duration": float | None,  # Gate-Laenge in s, None = unbekannt
			  }
			Nur Treffer mit echtem Free Download (step_array vorhanden).
		"""
		self._log(t("Hypeddit Suche: {query}").format(query=query))

		candidates = self._ddg_search(query, max_results=max_results)
		self._log(t("Kandidaten nach URL-Filter: {n}").format(n=len(candidates)))

		tracks = []
		seen_uids = set()

		for i, url in enumerate(candidates, 1):
			self._log(f"[{i}/{len(candidates)}] {url}")
			try:
				time.sleep(random.uniform(0.4, 1.0))
				info = self._fetch_track_info(url)

				if not info:
					self._log(t("  -> keine Track-Seite"))
					continue

				if not info.get("has_download"):
					self._log(t("  -> kein Free Download"))
					continue

				uid = info.get("uid", "")
				if uid and uid in seen_uids:
					self._log(t("  -> Duplikat ({uid})").format(uid=uid))
					continue
				if uid:
					seen_uids.add(uid)

				track = {
					"title": info["title"],
					"artist": info["artist"],
					"genre": info["genre"],
					"uid": uid,
					"hypeddit_url": url,
					"duration": info.get("duration"),
				}
				tracks.append(track)
				self._log(f"  -> {track['artist']} - {track['title']} [{track['genre']}]")

			except Exception as e:
				if _is_gone(e):
					# Kandidat geloescht, nur noch im DDG-Index: endgueltig,
					# die Suche bleibt vollstaendig (kein errored).
					self._log(t("  -> Seite existiert nicht mehr (HTTP {status})").format(status=e.response.status_code))
					continue
				self._log(t("  -> Fehler: {err}").format(err=e))
				self.errored = True
				if _is_blocked(e):
					self.blocked = True
					# Gedrosselt/geblockt/haengt: keine weiteren Abrufe
					# (Audit 30.11.2026, hypeddit.py:240). Der Track gilt als
					# unvollstaendig und wird beim naechsten Lauf erneut gesucht.
					self._log(t("  -> Hypeddit blockt oder antwortet nicht, restliche Kandidaten übersprungen"))
					break
				continue

			# Nur fuer find_track_url gesetzt: ein Pass-1-Treffer (staerkster
			# Beleg) macht die restlichen Abrufe ueberfluessig. Pass 2/2b
			# beenden NICHT, ein spaeterer Pass-1-Treffer hat Vorrang.
			stop_when = getattr(self, "_stop_when", None)
			if stop_when and stop_when(track):
				self._log(t("  -> exakter Treffer, restliche Kandidaten übersprungen"))
				break

		# Gezaehlt VOR dem Artist/Titel-Abgleich (Audit 30.11.2026, hypeddit.py:280).
		self._log(t("Hypeddit Gate-Seiten mit Free Download (vor Abgleich): {n}").format(n=len(tracks)))
		return tracks

	def find_track_url(self, artist: str, title: str, *, all_artists=None) -> str | None:
		"""
		Sucht einen exakten Track auf Hypeddit und gibt seine URL zurück.

		Artist und Title müssen normalisiert exakt übereinstimmen – inkl. Remixer-Angaben
		(z.B. "Song Title (Remixer Remix)"). Gross-/Kleinschreibung und Akzente werden ignoriert.

		Args:
			artist: Kuenstlername
			title:  Vollstaendiger Titelname inkl. Remix-Klammer, falls vorhanden
			all_artists: komplette Artist-Liste des Quell-Tracks. Dann zaehlt
				auch ein Collab-Credit ("Benefice & Enfor") als Gate-Artist —
				NUR die Artist-Seite wird collab-faehig, der Titel bleibt exakt.
				None = Altverhalten (nur `artist`).

		Returns:
			Hypeddit-URL des Tracks als String, oder None wenn kein exakter Match gefunden.
		"""
		# BEWUSST kein errored-Reset: der Finder ruft resolve_gate_url und
		# find_track_url nacheinander auf DERSELBEN (per-Track frischen)
		# Instanz auf — ein Reset hier loeschte den Fehlerstatus des
		# Gate-Versuchs und der Track landete trotz transientem Fehler
		# dauerhaft in der Skip-Liste (Audit 2026-08-31).
		self.found_len = None
		query = f"{artist} {title}"
		# Pass-1-Treffer beendet die Abrufschleife in search() frueh
		# (Audit 30.11.2026, hypeddit.py:240).
		# Ein nachweislich kuerzeres Gate beendet nichts, ein passendes
		# dahinter wird noch abgerufen (Audit 04.12.2026 HY-01).
		self._stop_when = lambda tr: not (self._is_shorter(tr.get("duration")) or self._is_too_long(tr.get("duration"))) and _gate_match_pass(
			tr.get("artist", ""), tr.get("title", ""), artist, title, all_artists) == 1
		try:
			tracks = self.search(query)
		finally:
			self._stop_when = None

		# Abgleich je Gate (_gate_match_pass, gemeinsam mit resolve_gate_url):
		# Pass 1 vor Pass 2 vor Pass 2b, innerhalb eines Passes der erste Treffer.
		best = None
		for track in tracks:
			p = _gate_match_pass(track.get("artist", ""), track.get("title", ""), artist, title, all_artists)
			if p is not None and self._is_wrong_length(track.get("duration"), track.get("hypeddit_url", "")):
				continue
			if p is not None and (best is None or p < best[0]):
				best = (p, track)
		if best:
			p, track = best
			url = track["hypeddit_url"]
			if p == 1:
				self._log(t("Exakter Match: {url}").format(url=url))
			elif p == 2:
				self._log(t("Strict Match (Remixer als Artist): {url}").format(url=url))
			else:
				self._log(t("Strict Match (Collab-Credit im Titel): {url}").format(url=url))
			self.found_len = self._whole_seconds(track.get("duration"))
			return url

		self._log(t("Kein Match für: {artist} - {title}").format(artist=artist, title=title))
		return None

	def resolve_gate_url(self, url: str, artist: str = None, title: str = None, *, all_artists=None) -> str | None:
		"""Validiert eine BEKANNTE Hypeddit-Gate-URL direkt — OHNE DDG-Discovery.

		SoundCloud liefert bei einem Hypeddit-Gate die exakte Gate-URL
		(purchase_url). DuckDuckGo indexiert genau diese Seite oft nicht (siehe
		Trypdø - The Cult: die Track-Seite taucht in keiner DDG-Antwort auf,
		obwohl SoundCloud direkt darauf verlinkt). Statt blind zu suchen,
		bestaetigen wir, dass die uebergebene Seite ein echtes
		Free-Download-Gate ist (step_array vorhanden) UND dass Artist/Titel
		aus jsonGateData zum gesuchten Track passen (dieselben Paesse wie
		find_track_url). artist/title/all_artists wie bei find_track_url;
		fehlen artist oder title, ist das Gate nicht pruefbar -> None.

		Returns: die URL, wenn sie ein gueltiges Gate dieses Tracks ist, sonst None.
		"""
		# Kein errored-Reset — siehe find_track_url (Flag akkumuliert pro
		# Track-Instanz).
		self.found_len = None
		if not url or "hypeddit.com" not in url.lower():
			return None
		try:
			info = self._fetch_track_info(url)
		except Exception as e:
			if _is_gone(e):
				# Gate geloescht, SoundCloud verlinkt nur noch darauf: kein
				# transienter Fehler — die DDG-Suche laeuft danach regulaer.
				self._log(t("Hypeddit Gate-URL existiert nicht mehr (HTTP {status}): {url}").format(
					status=e.response.status_code, url=url))
				return None
			self._log(t("Hypeddit Gate-URL Fehler ({url}): {err}").format(url=url, err=e))
			self.errored = True
			if _is_blocked(e):
				self.blocked = True
			return None
		if not (info and info.get("has_download")):
			self._log(t("Hypeddit Gate-URL ohne erkennbaren Free Download: {url}").format(url=url))
			return None
		# Gehoert das Gate zum gesuchten Track? SoundClouds purchase_url setzt
		# der Uploader frei (altes Gate, Gate eines aehnlich benannten Tracks
		# wie 'Recalibrated' fuer 'Recalibrate'). Ohne Abgleich galt jedes
		# Gate als Fund und der Track flog aus der Playlist (Audit 30.11.2026,
		# hypeddit.py:383/384). Nicht pruefbar oder anderer Track: None OHNE
		# errored, der Finder faellt regulaer auf find_track_url zurueck.
		gate_artist = info.get("artist", "") or ""
		gate_title = info.get("title", "") or ""
		if not (artist and title and gate_title):
			self._log(t("Hypeddit Gate-URL nicht gegen den Track prüfbar: {url}").format(url=url))
			return None
		if _gate_match_pass(gate_artist, gate_title, artist, title, all_artists) is None:
			self._log(t("Hypeddit Gate-URL gehört zu einem anderen Track ({artist} - {title}): {url}").format(
				artist=gate_artist, title=gate_title, url=url))
			return None
		# Nachweislich kuerzer (Teaser, Short Edit) oder zu lang (DJ-Mix):
		# kein Fund, kein errored (Audit 04.12.2026, HY-01). Ohne
		# Laenge ungeprueft wie bisher.
		if self._is_wrong_length(info.get("duration"), url):
			return None
		self._log(t("Hypeddit Free-Download-Gate via SoundCloud bestätigt: {url}").format(url=url))
		self.found_len = self._whole_seconds(info.get("duration"))
		return url

	@staticmethod
	def _fetch_track_info(url: str) -> dict | None:
		"""
		Laedt eine Hypeddit-Seite und extrahiert Track-Infos aus jsonGateData.
		Gibt None zurück wenn keine gueltigen Daten gefunden wurden.

		Netz-/HTTP-Fehler (Timeout, 429, 503) werden NICHT verschluckt,
		sondern fliegen zum Aufrufer — search() und resolve_gate_url()
		setzen dort errored, damit der Finder den Track nicht als "kein
		Treffer" dauerhaft in die Skip-Liste schreibt (Audit 2026-08-30).
		None bedeutet ausschliesslich: Seite geladen, aber keine
		Gate-Daten gefunden. 404/410 (Seite weg) fliegt ebenfalls, wird vom
		Aufrufer aber ueber _is_gone() als endgueltig eingestuft (kein errored).

		HTTP 200 ohne lesbare Antwort wirft _GatePageError (errored, Audit
		04.12.2026 HY-05): Cloudflare-Zwischenseite (nur ohne step_array und
		ohne jsonGateData), leerer Body, oder eine Gate-Seite MIT step_array,
		deren jsonGateData sich nicht lesen laesst oder weder title noch
		artist_name enthaelt (Seitenaufbau geaendert). jsonGateData OHNE step_array ist dagegen eine
		echte Nicht-Download-Seite (hypeddit.com/benefice/sweat) und eine Seite
		ohne beides keine Gate-Seite (Profil) — beides kein Fehler.

		'duration': Laenge des Gates in Sekunden aus dem duration-Feld, None
		wenn leer (echt: drpeacock/vielleichtvielleicht) oder nicht vorhanden.
		"""
		resp = requests.get(url, headers=HEADERS, timeout=20, allow_redirects=True)
		resp.raise_for_status()

		html = resp.text

		if not (html or "").strip():
			raise _GatePageError(t("Hypeddit lieferte eine leere Seite"))

		# step_array = echte Download-Gate-Seite
		has_download = bool(_STEP_ARRAY_RE.search(html))
		if not has_download and "jsonGateData" not in html and _CHALLENGE_RE.search(html):
			raise _GatePageError(t("Hypeddit lieferte eine Cloudflare-Zwischenseite"), blocked=True)
		duration = _parse_duration(html)

		# Primaer: jsonGateData als JSON-Objekt
		gate_match = re.search(r"jsonGateData\s*=\s*(\{.*?})\s*;", html, re.DOTALL)
		if gate_match:
			try:
				gate_data = json.loads(gate_match.group(1))
			except json.JSONDecodeError:
				gate_data = None
			# Ohne title UND artist_name (Schlüssel umbenannt) zum
			# Fallback und notfalls zu _GatePageError, nicht still zum
			# 'anderen Track'.
			if isinstance(gate_data, dict) and (gate_data.get("title") or gate_data.get("artist_name")):
				return {
					"title": gate_data.get("title", ""),
					"artist": gate_data.get("artist_name", ""),
					"genre": gate_data.get("genre", ""),
					"uid": gate_data.get("uid", ""),
					"has_download": has_download,
					"duration": duration,
				}

		# Fallback: einzelne jsonGateData-Zuweisungen
		title = _extract_js_value(html, "title")
		artist = _extract_js_value(html, "artist_name")
		genre = _extract_js_value(html, "genre")
		uid = _extract_js_value(html, "uid")

		if title or artist:
			return {
				"title": title,
				"artist": artist,
				"genre": genre,
				"uid": uid,
				"has_download": has_download,
				"duration": duration,
			}

		if has_download:
			# Download-Gate, aber keine lesbaren Gate-Daten: Seitenaufbau
			# geaendert — kein Beleg fuer "kein Treffer".
			raise _GatePageError(t("Hypeddit Gate-Seite ohne lesbare Gate-Daten (Seitenaufbau geändert?)"))
		# Weder Gate-Daten noch der Rahmen einer Hypeddit-Seite: eine andere
		# Bot-/Zwischenseite ('Verifying you are human') oder eine Fehlerseite
		# galt als "keine Track-Seite" ohne errored (Audit 04.12.2026, Luecke
		# 9). Eine Weiterleitung auf eine fremde Seite (Kurz-Link) bleibt
		# "keine Track-Seite" wie bisher.
		final_url = getattr(resp, "url", None)
		redirected_away = isinstance(final_url, str) and final_url and "hypeddit.com" not in urlparse(final_url).netloc.lower()
		if not redirected_away and not _is_hypeddit_page(html):
			raise _GatePageError(t("Hypeddit lieferte eine Seite ohne Gate-Daten und ohne Hypeddit-Rahmen"))
		return None
