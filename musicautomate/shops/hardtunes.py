"""
Hardtunes Search - Sucht laengere Track-Versionen auf Hardtunes.

Usage:
    from musicautomate.shops.hardtunes import HardtunesSearch

    ht = HardtunesSearch(log=print)
    found = ht.find_upgrade(artist, title, spotify_len_seconds)
    # -> (Hardtunes-URL, Laenge in s) oder None
"""

import re
import traceback
import requests
from urllib.parse import unquote, urlparse
from bs4 import BeautifulSoup
from rapidfuzz import fuzz
from musicautomate.shops import utils as _shop_utils
from musicautomate.shops.utils import (
	HEADERS, MIN_EXTRA_SECONDS,
	artist_credit_matches, exceeds_max_len,
	normalize, normalize_artist_name,
	clean_base_title, search_base_title, remix_status_matches, numeric_tokens_match,
	is_gone, base_title_ratio, same_version,
)
from musicautomate.shops.blackreaper import (
	_BLOCK_STATUSES, _BLOCKED_TITLE_MARKERS, _amp, _http_status, _link_words, _looks_blocked, _squash, _title_words,
)
from musicautomate.core.i18n import t

# Trenner zwischen Artist-Credit und Titel in der Hardtunes-H1
# ("Artist & Artist - Titel (Mix)"): Bindestrich, Gedanken- oder Geviertstrich
# mit Leerzeichen drumherum. Nur der ERSTE Treffer trennt — Titel duerfen
# selbst " - " enthalten.
_H1_SPLIT_RE = re.compile(r"\s+[-\u2013\u2014]\s+")

# Hoechstens so viele Ergebnisseiten je Suche (Seite 1 eingerechnet). Echte
# Seiten 01.12.2026: 25 Eintraege je Seite (Tunes + Alben), Folgeseiten unter
# /search/all/page/<n>/?search=<q>; 'Fire' hatte 31 Seiten. Jede weitere Seite
# ist ein Abruf mehr — gelesen wird sie nur, wenn der Track noch nicht dabei war.
MAX_SEARCH_PAGES = 3

# Seitennummer in einem Paginierungs-Link (/search/all/page/2/?search=fire).
_PAGE_NO_RE = re.compile(r"/page/(\d+)/")

# Rahmen einer echten Hardtunes-Suchseite (01./04.12.2026): das Trefferfeld
# ('Search results', panel-artists) oder die Top-10-Leiste, die auch eine
# Suche ohne Treffer zeigt. NICHT die kleine Release-Liste der Seitenleiste:
# die steht auf jeder Seite.
_SEARCH_FRAME_SELECTOR = ".top-10-list, .panel-artists"

# Endung des <title> einer Hardtunes-Seite (Tunes-Seiten 01.12.2026: "<H1> -
# MP3 and WAV downloads at Hardtunes").
_PAGE_TITLE_SUFFIXES = (" - MP3 and WAV downloads at Hardtunes", " | Hardtunes", " - Hardtunes")


# Woerter ab so vielen Zeichen stehen im Vorfilter auch ohne ihren letzten
# Buchstaben: artist_names_match nimmt eine Klang-Variante am Wortende als
# denselben Act ('Blastoyz'/'Blastoys', utils._soundalike_variant).
_SOUNDALIKE_MIN_LEN = 5

# Deutsche Umschrift in einem ASCII-Namen ('Kamaeleon'): Hardtunes laesst den
# Umlaut im Link weg ('Boessels' -> 'bssels'), artist_names_match setzt beide
# Schreibweisen gleich.
_TRANSCRIPTIONS = (("ae", "a"), ("oe", "o"), ("ue", "u"))


def _artist_needles(src_artists) -> list[str] | None:
	"""Was von den Quell-Artists im Tunes-Link stehen kann — oder None, wenn
	der Vorfilter den Artist nicht beurteilen kann.

	Je Artist: der ganze Name zusammengezogen ('t e s t p r e s s' ->
	'testpress', 'A.D.H.S.' -> 'adhs', 'O.B.I.' -> 'obi'; HT-01,
	04.12.2026: Namen ohne Wort ab 3 Zeichen fielen sonst durch), jedes
	aussagekraeftige Wort ('Dj Mad Dog' -> 'mad', 'dog'; 'The Straikerz' ->
	'straikerz'), ein langes Wort auch ohne seinen letzten Buchstaben und mit
	Umlaut-Umschrift ohne bzw. mit einfachem Vokal. None bei Nicht-ASCII (wie
	Hardtunes Umlaute schreibt, ist nicht sicher) und bei einem Namen ohne
	Buchstaben/Ziffern — gerade dieser Artist koennte allein im Link stehen."""
	needles = []
	for artist in src_artists:
		name = str(artist or "")
		if not name.isascii():
			return None
		name = name.replace("$", "s")      # 'A$AP Rocky' = 'ASAP Rocky' (utils._artist_tokens)
		whole = _squash(name)
		if not whole:
			return None
		needles.append(whole)
		for word in _link_words(name):
			needles.append(word)
			if len(word) >= _SOUNDALIKE_MIN_LEN:
				needles.append(word[:-1])
			for pair, vowel in _TRANSCRIPTIONS:
				if pair in word:
					needles.extend((word.replace(pair, ""), word.replace(pair, vowel)))
	return [n for n in needles if n]


def _slug_may_match(track_url: str, title_words, artist_needles=None) -> bool:
	"""Kann der Tunes-Link der gesuchte Titel sein? Es genuegt EIN
	aussagekraeftiges Titelwort im zusammengezogenen Slug (wie Blackreapers
	Vorfilter): Hardtunes schreibt '&' als 'and' und laesst Punkte und
	Apostrophe weg — die alte Nadel 'raise-revolt' bzw. 'mr.-brightside' stand
	nie im Link, der richtige Track wurde ohne errored verworfen (Audit
	30.11.2026). Gematcht wird weiter an der H1.

	Dazu muss eine Nadel eines Quell-Artists (_artist_needles) im Slug stehen:
	bei allgemeinen Titeln wurde sonst jede gleichnamige Produktseite geladen
	und an der H1 mit 'Artist passt nicht' verworfen (Audit 04.12.2026, HT-01:
	fuer 'TAKE CONTROL' 37 fremde Seiten in 15 s). Leere Titelwoerter bzw.
	artist_needles None = dieser Teil urteilt nicht."""
	path = unquote(urlparse(track_url).path).lower()
	slug = path.split("/tunes/", 1)[-1]
	squashed = _squash(slug)
	if title_words and not any(word in squashed for word in title_words):
		return False
	return artist_needles is None or any(n in squashed for n in artist_needles)


class _HardtunesBlocked(RuntimeError):
	"""Hardtunes zeigt eine Bot-Abfrage statt der Seite."""


def _block_reason(exc: BaseException) -> str | None:
	"""Warum diese Antwort eine Sperre ist (jeder weitere Abruf bekaeme
	dieselbe), oder None. Sperre: 403/429/430, Zeitueberschreitung, Bot-
	Abfrage. 503 und ein abgebrochener Verbindungsaufbau ohne Timeout bleiben
	Fehler nur dieses Abrufs (wie bei Blackreaper)."""
	if isinstance(exc, _HardtunesBlocked):
		return t("Bot-Abfrage")
	if isinstance(exc, requests.Timeout):
		return t("Zeitüberschreitung")
	status = _http_status(exc)
	if status in _BLOCK_STATUSES:
		return f"HTTP {status}"
	return None


class HardtunesSearch:
	"""
	Sucht auf Hardtunes nach einer laengeren Version eines Spotify-Tracks.

	Args:
		log: Logging-Callback. Wenn None, kein Output.
	"""

	# Nach einer Sperre (403/429, Zeitueberschreitung, Bot-Abfrage) ruht
	# Hardtunes fuer den Rest des Finder-Laufs: jeder weitere Abruf verlaengert
	# die Drosselung (02.12.2026 nach rund 150 Suchen, 04.12.2026 Read timeout
	# nach rund 130 Anfragen), und jede Zeitueberschreitung kostet 20 s. Wie
	# bei Bandcamp erkannt am Slot-Pool, den der Finder zu jedem Laufstart
	# frisch anlegt (utils.reset_selenium_slots): ein neuer Lauf sucht wieder.
	_rest_pool = None

	def __init__(self, log=None):
		self._log = log or (lambda _: None)
		# Laengster Treffer, der zwar der richtige Track war, aber NICHT laenger
		# als das Original (Sek.). Vom ExtendedFinder nach find_upgrade ausgelesen,
		# um in der Konsole sichtbar zu machen, dass ein Treffer existierte.
		self.not_longer_len: int | None = None
		# True wenn die Suche transient fehlschlug (Netz/Parse). Der Finder
		# schreibt einen so fehlgeschlagenen Track NICHT in die Skip-Liste.
		self.errored: bool = False
		# Diese Suche hat eine Sperre gesehen (selbst oder in einem parallelen
		# Track): keine weiteren Abrufe.
		self._blocked: bool = False

	@classmethod
	def _is_resting(cls) -> bool:
		"""Ruht Hardtunes nach einer Sperre? Nur im Finder-Lauf, in dem sie
		kam (neuer Slot-Pool = neuer Lauf)."""
		return cls._rest_pool is not None and cls._rest_pool is _shop_utils._DRIVER_SEMAPHORE

	@classmethod
	def _rest(cls) -> None:
		cls._rest_pool = _shop_utils._DRIVER_SEMAPHORE

	def _note_block(self, exc: BaseException, unchecked: int | None = None) -> bool:
		"""Ist exc eine Sperre: errored, Schluss fuer diesen Track, Hardtunes
		ruht fuer den Lauf. Returns True, wenn es eine Sperre war."""
		reason = _block_reason(exc)
		if reason is None:
			return False
		if unchecked:
			self._log(t("Hardtunes: Sperre ({reason}) – Hardtunes ruht für den Rest des Laufs, nicht mehr geprüfte Kandidaten: {n}").format(reason=reason, n=unchecked))
		else:
			self._log(t("Hardtunes: Sperre ({reason}) – Hardtunes ruht für den Rest des Laufs").format(reason=reason))
		self.errored = True
		self._blocked = True
		HardtunesSearch._rest()
		return True

	def _stop_if_resting(self) -> bool:
		"""Ruht Hardtunes (Sperre in diesem oder einem parallelen Track): die
		Suche ist unvollstaendig (errored, nicht in die Skip-Liste)."""
		if self._blocked:
			return True
		if not HardtunesSearch._is_resting():
			return False
		self._log(t("Hardtunes ruht nach einer Sperre für den Rest des Laufs – Suche unvollständig"))
		self.errored = True
		self._blocked = True
		return True

	# ==============================
	# PUBLIC
	# ==============================

	def find_upgrade(self, spotify_artist: str, spotify_title: str, spotify_len: int, *, all_artists: list[str] | None = None) -> tuple[str, int] | None:
		"""
		Sucht auf Hardtunes nach einer laengeren Version.

		Args:
			all_artists: komplette Artist-Liste des Quell-Tracks. Die H1 auf
				Hardtunes traegt ALLE Artists ("A & B - Titel (Mix)") — fuer
				die Titel-Treue muessen die Tokens JEDES Quell-Artists aus dem
				Kandidaten raus, nicht nur die des Erst-Artists. Fehlt die
				Liste, wird nur spotify_artist gestrichen (Legacy-Aufruf).

		Returns:
			(Hardtunes-URL, Laenge in s), wenn eine laengere Version gefunden ist, sonst None.
		"""
		self.errored = False
		self._blocked = False
		if self._stop_if_resting():
			return None
		base_title = clean_base_title(spotify_title)
		# Die ANFRAGE an Hardtunes traegt keine Mix-/Fassungsangabe: die Shop-
		# Suche durchsucht sie nicht. 'f the world remaster' lieferte nur die
		# Top-10-Leiste, 'f the world' das Produkt 'Dione - F The World
		# (Remaster)' (04.12.2026, HT-05). Nur fuer Suchadresse,
		# Folgeseiten und Sperr-/Leerseiten-Erkennung; verglichen wird weiter
		# mit base_title (der Zusatz gehoert zur Identitaet der Fassung).
		query = search_base_title(spotify_title)
		# '&' = 'and' im Titelvergleich ('Raise & Revolt' gegen 'Raise And
		# Revolt', Gegenpruefung 01.12.2026); gesucht wird weiter mit query.
		spotify_track_norm = normalize(clean_base_title(_amp(spotify_title)))
		# [] = Vorfilter urteilt nicht (Nicht-ASCII, kein aussagekraeftiges
		# Wort). Hat der Basistitel selbst keins ('The One (feat. MC Nolz)'),
		# blieb nur der Feat-Name als Nadel, der im Slug fehlt — der richtige
		# Treffer fiel ohne errored weg (Gegenpruefung 01.12.2026).
		need = _title_words(spotify_title) if _link_words(base_title) else []
		src_artists = [a for a in (all_artists or [spotify_artist]) if a and str(a).strip()]
		if spotify_artist and spotify_artist not in src_artists:
			src_artists.insert(0, spotify_artist)
		artist_need = _artist_needles(src_artists)

		# Folgeseite der Suche, von _search/_search_page gesetzt (None = keine).
		self._next_search_url = None
		try:
			ht_urls = self._search(query)
		except Exception as e:
			if self._note_block(e):
				return None
			self._log(t("Hardtunes Search-Fehler: {err}").format(err=e))
			traceback.print_exc()
			self.errored = True
			return None

		# Weitere Ergebnisseiten (Audit 30.11.2026, hardtunes.py:183): nur Seite
		# 1 wurde gelesen, ein spaeter gelisteter Track galt still als "nicht
		# gefunden". Gefolgt wird nur, solange der Track noch nicht dabei war.
		seen_links = set(ht_urls)
		pages = 1
		while True:
			result, seen_here = self._check_candidates(
				ht_urls, spotify_artist, spotify_title, spotify_len,
				spotify_track_norm, need, src_artists, artist_need)
			if result:
				return result
			next_url = self._next_search_url
			if seen_here or not next_url or self._stop_if_resting():
				return None
			if pages >= MAX_SEARCH_PAGES:
				# Bewusste Grenze, kein transienter Fehler: errored wuerde den
				# Track jeden Lauf erneut durch alle Shops schicken.
				self._log(t("Hardtunes: weitere Ergebnisseiten nicht geprüft (Obergrenze {n})").format(n=MAX_SEARCH_PAGES))
				return None
			try:
				links = self._search_page(next_url, query, follow_up=True)
			except Exception as e:
				if self._note_block(e):
					return None
				self._log(t("Hardtunes Search-Fehler: {err}").format(err=e))
				traceback.print_exc()
				self.errored = True
				return None
			pages += 1
			ht_urls = [u for u in links if u not in seen_links]
			seen_links.update(ht_urls)

	def _check_candidates(self, ht_urls, spotify_artist, spotify_title, spotify_len,
			spotify_track_norm, need, src_artists, artist_need=None):
		"""Prueft die Kandidaten EINER Ergebnisseite.

		Returns:
			(Upgrade-Tupel oder None, ob der gesuchte Track dabei war — auch
			nicht laenger oder mit unlesbarer Laenge).
		"""
		track_seen = False

		# Per-Kandidat-try: ein einzelner fehlschlagender/timeoutender
		# _parse_page-Fetch darf NICHT die restlichen Kandidaten abbrechen
		# (frueher umschloss ein try die ganze Schleife). Bei Fehler errored
		# setzen + naechsten Kandidaten pruefen. Ausnahme Sperre (_note_block):
		# dann ist fuer den Track Schluss (Audit 04.12.2026, QU-03).
		for pos, track_url in enumerate(ht_urls):
			try:
				# Vorfilter am Link: fremde Treffer der Shop-Suche werden
				# gar nicht erst abgerufen — und stehen deshalb auch nicht als
				# "geprueft" im Log (30.11.2026: 10 von 15 Zeilen ohne Ergebnis).
				if not _slug_may_match(track_url, need, artist_need):
					continue
				if self._stop_if_resting():
					break

				self._log(t("Prüfe Hardtunes: {url}").format(url=track_url))

				title, text, length = self._parse_page(track_url, spotify_title)

				# Titel-Treue SYMMETRISCH pruefen: die H1 enthaelt Artist +
				# Mix-Namen ("Artist - Titel (Extended Mix)") — token_set_ratio
				# dagegen war bei Token-Teilmengen immer 100, wodurch ein
				# laengerer ANDERER Song desselben Artists ("Fire Rages On"
				# bei Suche nach "Fire") bestand (Audit 2026-08-30).
				#
				# Die H1 wird STRUKTURIERT zerlegt (wie Bandcamp/Blackreaper):
				# links vom ersten " - " der Artist-Credit, rechts der Titel.
				# Der Credit muss ALLE Quell-Artists korroborieren (Collabs
				# "A & B - Titel": "Lil Texas & Gezellige Uptempo - Self
				# Aware", 2026-09-13), NUR der rechte Teil wird per
				# token_sort_ratio gegen den Spotify-Titel verglichen. Ein
				# Token-Strip ueber alle Artist-Namen waere gefaehrlich:
				# "Uptempo Hooligan" verloere bei Artist "Gezellige Uptempo"
				# sein Titelwort und ein ANDERER Track ginge als Upgrade durch
				# (Review 13.09.2026). Ohne Trenner: Legacy-Fallback, nur die
				# Tokens des Erst-Artists streichen; fremder Credit = 'Artist
				# passt nicht'.
				cand_base = self._candidate_title(title, src_artists, spotify_artist)
				credit = _H1_SPLIT_RE.split(title, maxsplit=1)
				credit_ok = len(credit) == 2 and artist_credit_matches(credit[0], src_artists)
				if len(credit) == 2 and not credit_ok:
					# Fremder Credit links vom Trenner = andere Collab bzw.
					# Feature-/MC-Fassung (utils.artist_credit_matches, HT-02).
					# Der Legacy-Weg nahm 'Radical Redemption featuring ATILAX -
					# Man Of The Hour' als Extended der Fassung ohne Feature an:
					# clean_base_title strich 'featuring ATILAX', die Teilstring-
					# Sperre bestand (Gegenpruefung 04.12.2026). Der Legacy-Weg
					# bleibt der H1 ohne Trenner.
					self._log(t("Hardtunes: Artist passt nicht ({credit})").format(credit=credit[0].strip()))
					continue
				# Leerer Basistitel ist nie ein Titel-Match (utils.base_title_ratio).
				if (base_title_ratio(cand_base, spotify_track_norm) < 92
						or not numeric_tokens_match(cand_base, spotify_track_norm)):
					# Zweite Bedingung: '2k26' != '2k20' (utils.numeric_tokens_match).
					self._log(t("Hardtunes: Titel passt nicht"))
					continue

				# Teilstring-Sperre nur, wenn der Credit links vom Trenner NICHT
				# schon per artist_credit_matches belegt ist: sie verwarf sonst
				# gerade die Schreibweisen, die der Kern als denselben Act annimmt
				# ('Dr. Donk'/'Dr Donk', 'Straikerz'/'The Straikerz', 'OBI'/
				# 'O.B.I.', 'D-Block and S-Te-Fan'; Audit 04.12.2026, HT-03/KA-02).
				# Ohne Trenner bleibt sie die einzige Artist-Sperre: 'Fireman
				# (Extended Mix)' ohne Artist bestand den Titelvergleich
				# (KA-02).
				if not credit_ok and normalize_artist_name(spotify_artist) not in normalize_artist_name(title):
					self._log(t("Hardtunes: Artist nicht im Titel"))
					continue

				if not remix_status_matches(spotify_title, title, "hardtunes"):
					self._log(t("Hardtunes: Remix-Identitaet passt nicht"))
					continue

				# Andere Fassung (Sped Up, Nightcore, Slowed, ...): clean_base_title
				# streicht sie, remix_status_matches prueft sie nicht; eine
				# Slowed-Fassung ist dazu laenger (Gegenpruefung 01.12.2026).
				if not same_version(spotify_title, _H1_SPLIT_RE.split(title, maxsplit=1)[-1], spotify_first=True):
					self._log(t("Hardtunes: Fassung passt nicht"))
					continue

				self._log(f"Hardtunes candidate OK: {track_url} length={length}")

				# Zu lang fuer eine Fassung desselben Tracks (DJ-Mix, Album als
				# ein Stueck): dieselbe Grenze wie im Spotify-Schritt
				# (utils.exceeds_max_len; Audit 04.12.2026, QU-05).
				# Kein errored und nicht 'gesehen': die Folgeseite darf die
				# richtige Fassung noch liefern.
				if exceeds_max_len(spotify_len, length):
					self._log(t("Hardtunes: Kandidat zu lang: {title} ({sec}s)").format(title=repr(title), sec=length))
					continue
				track_seen = True

				if not length:
					# Richtiger Track, aber keine mm:ss auf der Seite: Parser-
					# fehler, nicht "nicht laenger" — sonst ging der Extended
					# Mix still in die Skip-Liste (Audit 30.11.2026). 0:00 ist
					# nie eine Tracklaenge, sondern der Player vor der Dauer
					# (Gegenpruefung 01.12.2026).
					self._log(t("Hardtunes: Länge nicht lesbar"))
					self.errored = True
					continue

				if length and length > spotify_len + MIN_EXTRA_SECONDS:
					self._log(f"Hardtunes Upgrade: {track_url}")
					return (track_url, length), True
				else:
					self._log(t("Hardtunes: nicht länger"))
					if length and (self.not_longer_len is None or length > self.not_longer_len):
						self.not_longer_len = length

			except Exception as e:
				if is_gone(e):
					# Tunes-Seite geloescht, nur noch im Suchindex: endgueltig,
					# die Suche bleibt vollstaendig (kein errored, 13.10.2026).
					self._log(t("  -> Seite existiert nicht mehr (HTTP {status})").format(status=e.response.status_code))
					continue
				# 429/403, Zeitueberschreitung, Bot-Abfrage: nicht weiterhaemmern —
				# vorher liefen alle restlichen Kandidaten und Folgeseiten in
				# dieselbe Sperre (Attrappe 21 Abrufe, mit Timeout bis 740 s je
				# Track; Audit 04.12.2026, QU-03).
				if self._note_block(e, unchecked=len(ht_urls) - pos - 1):
					break
				self._log(f"Hardtunes Error: {e}")
				traceback.print_exc()
				self.errored = True
				continue

		return None, track_seen

	# ==============================
	# PRIVATE
	# ==============================

	@staticmethod
	def _candidate_title(h1: str, src_artists: list[str], spotify_artist: str) -> str:
		"""Bereinigter Kandidaten-Titel aus der Hardtunes-H1.

		Strukturiert: "Credit - Titel (Mix)" am ERSTEN Trenner zerlegen; passt
		der Credit zu den Quell-Artists (utils.artist_credit_matches), ist der
		rechte Teil der Titel. Sonst (kein Trenner / fremder Credit) Legacy:
		Tokens des Erst-Artists aus der ganzen H1 streichen — ein fremder
		Zweit-Artist bleibt dann drin und drueckt den Score (anderer Track).
		"""
		parts = _H1_SPLIT_RE.split(h1, maxsplit=1)
		if len(parts) == 2 and artist_credit_matches(parts[0], src_artists):
			cand = clean_base_title(_amp(parts[1]))
			if cand:
				return cand
		cand_tokens = clean_base_title(_amp(h1)).split()
		artist_tokens = set(normalize_artist_name(spotify_artist).split())
		stripped_tokens = [t for t in cand_tokens if t not in artist_tokens]
		# Guard: Artist == Titel ("Fire" von "Fire") darf den Titel nicht
		# leeren — dann unbereinigt vergleichen.
		return " ".join(stripped_tokens or cand_tokens)

	def _search(self, query: str) -> list[str]:
		q = query.strip().replace(" ", "+")
		url = f"https://www.hardtunes.com/search?search={q}"
		return self._search_page(url, query)

	def _search_page(self, url: str, query: str, follow_up: bool = False) -> list[str]:
		"""Tunes-Links einer Ergebnisseite; setzt self._next_search_url.

		query: die gesendete Anfrage (search_base_title) — fuer _looks_blocked,
		das einen Marker nur dann nicht als Sperre wertet, wenn er in der
		Anfrage steht und damit im Seitentitel stehen darf.

		follow_up: Folgeseite (/page/<n>/). Sie wird OHNE Weiterleitung geladen —
		das Ziel einer Weiterleitung (z. B. eine Seite mit Top-10-Links) wuerde
		sonst als Trefferliste gelesen. Die Folge-URL stammt nur aus einem
		nummerierten Link auf eine existierende Seite (auch die letzte Seite
		antwortet 200, nachgestellt 01.12.2026) — ein 3xx ist deshalb eine
		Anomalie (Sitzung, Sperre, Abfrage) und wirft; der Aufrufer setzt errored.
		"""
		self._next_search_url = None
		self._log(f"HARDTUNES SEARCH: {url}")

		if follow_up:
			r = requests.get(url, headers=HEADERS, timeout=20, allow_redirects=False)
			if 300 <= r.status_code < 400:
				raise RuntimeError(t("Hardtunes: Folgeseite leitet unerwartet um (HTTP {status})").format(status=r.status_code))
		else:
			r = requests.get(url, headers=HEADERS, timeout=20)
		# 429/503/403 (Rate-Limit, Wartungsseite) darf NICHT als "keine
		# Treffer" durchgehen — Exception fliegt zum Aufrufer, der errored
		# setzt, statt den Track in die Skip-Liste zu schreiben.
		r.raise_for_status()
		soup = BeautifulSoup(r.text, "html.parser")

		links = set()
		for a in soup.find_all("a", href=True):
			href = a["href"]
			if "/tunes/" in href:
				full = "https://www.hardtunes.com" + href if href.startswith("/") else href
				links.add(full)

		# 200-Bot-Abfrage ('Just a moment...') hat keine /tunes/-Links und galt
		# als "keine Treffer" — der Track kam still in die Skip-Liste. Die
		# Exception setzt beim Aufrufer errored (Audit 30.11.2026).
		page_title = soup.title.get_text(" ").strip() if soup.title else ""
		if not links and _looks_blocked(page_title, query):
			raise _HardtunesBlocked(t("Hardtunes: Suchseite ist eine Bot-Abfrage ({title})").format(title=repr(page_title)))
		# Eine echte Suchseite ohne Treffer zeigt die Top-10-Leiste (Echtlauf
		# 04.12.2026: vier solche Suchen lieferten nur deren zehn Links) bzw. das
		# Trefferfeld. Ohne beides und ohne /tunes/-Link (leere Seite, fremde
		# Fehlerseite) ist "keine Treffer" nicht belegt: der Fehler setzt beim
		# Aufrufer errored, ohne Hardtunes ruhen zu lassen (Audit
		# 04.12.2026).
		if not links and soup.select_one(_SEARCH_FRAME_SELECTOR) is None:
			raise RuntimeError(t("Hardtunes: Suchseite ohne Treffer und ohne Seitenrahmen ({title})").format(title=repr(page_title)))

		self._next_search_url = self._next_page_url(soup)

		self._log("HARDTUNES FOUND:")
		for l in links:
			self._log(f"  {l}")
		return list(links)

	@staticmethod
	def _next_page_url(soup) -> str | None:
		"""URL der naechsten Ergebnisseite oder None.

		Echte Paginierung (01.12.2026): <ul class="pagination"> mit First/
		Previous/Seitenzahlen/Next/Last, die aktuelle Seite als <li class=
		"active">. Auf der LETZTEN Seite zeigt 'Next' trotzdem eine Seite
		weiter — deshalb gilt nur ein NUMMERIERTER Link auf aktuelle Seite + 1
		(sprachunabhaengig). Unklare Struktur = keine weitere Seite (wie bisher).
		"""
		pag = soup.select_one("ul.pagination")
		if not pag:
			return None
		active = pag.select_one("li.active a[href]")
		m = _PAGE_NO_RE.search(active["href"]) if active else None
		if not m:
			return None
		wanted = int(m.group(1)) + 1
		for a in pag.find_all("a", href=True):
			label = a.get_text(" ", strip=True)
			m = _PAGE_NO_RE.search(a["href"])
			if label.isdigit() and int(label) == wanted and m and int(m.group(1)) == wanted:
				href = a["href"]
				return "https://www.hardtunes.com" + href if href.startswith("/") else href
		return None

	def _parse_page(self, track_url: str, query: str = "") -> tuple:
		r = requests.get(track_url, headers=HEADERS, timeout=20)
		# s. _search: Fehlerseite != "passt nicht"; 404/410 stuft der
		# Aufrufer per utils.is_gone als "Seite weg" ein (kein errored).
		r.raise_for_status()
		soup = BeautifulSoup(r.text, "html.parser")
		# 200-Bot-Abfrage statt Tunes-Seite lief als "Titel passt nicht" ohne
		# errored; die Exception setzt beim Aufrufer errored (Gegenpruefung
		# 01.12.2026). query = Spotify-Titel (s. _looks_blocked).
		page_title = soup.title.get_text(" ").strip() if soup.title else ""
		if self._tunes_page_blocked(soup, page_title, query):
			raise _HardtunesBlocked(t("Hardtunes: Tunes-Seite ist eine Bot-Abfrage ({title})").format(title=repr(page_title)))
		# H1 bevorzugen — ist sauberer als der HTML <title> der mit
		# " - MP3 and WAV downloads at Hardtunes" suffixed ist. Dieser
		# Suffix bricht die Remix-Extraktion, weil die Regex "remix" am
		# Stringende fordert.
		h1 = soup.find("h1")
		if h1:
			title = h1.get_text(" ").strip()
		else:
			raw_title = soup.title.get_text(" ") if soup.title else ""
			# Fallback: Site-Suffix abschneiden
			for suffix in _PAGE_TITLE_SUFFIXES:
				if raw_title.endswith(suffix):
					raw_title = raw_title[: -len(suffix)]
					break
			title = raw_title.strip()
		text = soup.get_text(" ")
		length = self._page_length(soup)
		if length is None:
			# Rueckfall (Seite ohne die belegten Felder): erste mm:ss im Text.
			m = re.search(r"\b(\d{1,2}:\d{2})\b", text)
			length = self._mmss_to_sec(m.group(1)) if m else None
		return title, text, length

	@staticmethod
	def _tunes_page_blocked(soup, page_title: str, query: str) -> bool:
		"""Ist diese Tunes-Antwort eine Bot-Abfrage/Sperrseite?

		Eine Seite mit H1 und Hardtunes-Titel ist eine Produktseite, auch wenn
		ihr Tracktitel ein Marker-Wort traegt ('Radical Redemption - Access
		Denied'): seit eine Bot-Abfrage Hardtunes fuer den Lauf ruhen laesst
		(QU-03), legte so eine Seite jeden Lauf ab diesem Track still und der
		richtige Kandidat ging verloren (Gegenpruefung 04.12.2026). Sperre
		bleibt, was mit dem Marker BEGINNT ('Too Many Requests - ...') oder
		keine Produktseite ist und einen Marker traegt (_looks_blocked)."""
		lowered = page_title.lower()
		if any(lowered.startswith(marker) for marker in _BLOCKED_TITLE_MARKERS):
			return True
		h1 = soup.find("h1")
		product = (h1 is not None and h1.get_text(" ", strip=True) != ""
				and page_title.endswith(_PAGE_TITLE_SUFFIXES))
		return not product and _looks_blocked(page_title, query)

	def _page_length(self, soup) -> int | None:
		"""Laenge aus den Feldern der Tunes-Seite (Audit 30.11.2026, :228 —
		bisher die erste mm:ss irgendwo im Seitentext).

		Echte Seiten 01.12.2026: <meta property="music:duration" content="194"/>
		(Sekunden), sonst das Feld 'Length' -> <p class="form-control-static">
		03:14</p>. 0 ist nie eine Tracklaenge. None = keins der Felder lesbar.
		"""
		meta = soup.find("meta", attrs={"property": "music:duration"})
		content = (meta.get("content") or "").strip() if meta else ""
		if content.isdigit() and int(content) > 0:
			return int(content)
		for label in soup.find_all("label"):
			if label.get_text(" ", strip=True).lower() != "length":
				continue
			group = label.find_parent(class_="form-group")
			value = group.select_one(".form-control-static") if group else None
			if value:
				m = re.fullmatch(r"(\d{1,3}):(\d{2})", value.get_text(" ", strip=True))
				if m and (int(m.group(1)) or int(m.group(2))):
					return int(m.group(1)) * 60 + int(m.group(2))
		return None

	@staticmethod
	def _mmss_to_sec(t: str) -> int | None:
		try:
			m, s = t.strip().split(":")
			return int(m) * 60 + int(s)
		except:
			return None
