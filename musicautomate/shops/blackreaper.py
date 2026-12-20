"""
Blackreaper Search - Sucht Extended-Versionen auf Blackreaper.nl.

Usage:
    from musicautomate.shops.blackreaper import BlackreaperSearch

    br = BlackreaperSearch(log=print)
    url = br.find_upgrade(artist, title, spotify_len_seconds)
    # -> Blackreaper-URL oder None
"""

import json
import re
import time
import traceback
import requests
from urllib.parse import parse_qs, unquote, urlparse
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By
from rapidfuzz import fuzz
from musicautomate.shops import utils as _shop_utils
from musicautomate.shops.utils import (
	HEADERS,
	artist_credit_matches,
	normalize,
	clean_base_title, search_remix_author, remix_status_matches, make_firefox_driver,
	safe_quit_driver, numeric_tokens_match, is_gone, base_title_ratio,
	extract_mix_type, _LONG_MIX_TYPES, _SHORT_MIX_TYPES, same_version,
	_nameless_spec_set,
)
from musicautomate.shops.bandcamp import _NAV_STATUS_JS
from musicautomate.core.i18n import t


def _product_handle(url: str) -> str:
	"""Produkt-Handle einer Shop-URL (".../products/<handle>?_pos=..."),
	entkodiert und kleingeschrieben; "" wenn die URL keins hat."""
	path = unquote(urlparse(url).path)
	if "/products/" not in path:
		return ""
	return path.rsplit("/products/", 1)[-1].strip("/").lower()


def _squash(text: str) -> str:
	"""Nur Buchstaben/Ziffern: "don-t-stop" und "dont stop" werden gleich."""
	return re.sub(r"[^a-z0-9]", "", text.lower())


# Woerter, die nichts ueber den Titel sagen: Mix-/Versions-Woerter und
# Allerweltswoerter. Ein Titel nur aus solchen ("Original Mix", "The One")
# wird nicht vorgefiltert.
_LINK_STOPWORDS = frozenset((
	"the and for with from feat featuring original extended mix remix edit radio version club vip "
	"bootleg rework flip instrumental acapella live part one all you not out but now get can let new "
	"day way who how why are was its his her our your this that"
).split())


# Festes Vokabular der Shop-Handles (Shopname, Merch-Arten). Regel (b) in
# _handle_may_match vergleicht diese Woerter nicht unscharf: 'Reapers' gegen
# 'reaper' (92.3), 'Blacks'/'Hoodies'/'Flags' liessen sonst das ganze Merch
# durch (Gegenpruefung 01.12.2026).
_SHOP_WORDS = frozenset((
	"black reaper blackreaper hoodie shirt longsleeve snapback jersey jacket bomber pants socks "
	"vinyl bundle poster beanie patch sticker lanyard shield flag"
).split())


def _link_words(text: str) -> list[str]:
	"""Die aussagekraeftigen Woerter eines Titels/Namens fuer den Vergleich
	mit dem Produkt-Link: normalisiert, mindestens drei Zeichen, kein
	Fuellwort."""
	return [w for w in re.findall(r"[a-z0-9]+", normalize(text or ""))
			if len(w) >= 3 and w not in _LINK_STOPWORDS]


def _title_words(spotify_title: str) -> list[str]:
	"""Was vom Spotify-Titel im Produkt-Handle stehen kann — oder [], wenn der
	Vorfilter nicht urteilen kann: Titel mit Nicht-ASCII-Zeichen (wie der Shop
	Umlaute im Link schreibt, ist unbekannt) oder ohne aussagekraeftiges Wort.

	Aus dem ROHEN Titel, nicht aus clean_base_title: das schneidet Mix-Woerter
	auch mitten aus Woertern ("Meditation" -> 'm ation', "Executioner" ->
	'exe ioner') — am Produkt-Titel faellt das nicht auf, weil beide Seiten
	gleich verstuemmelt werden, am Handle schon (Review 30.11.2026).

	Namenlose Fassungs-Angaben ('Album Version', 'Video Edit', 'Official
	Version', 'Main Mix'), die clean_base_title streicht, zaehlen nicht: bei
	kurzen Titeln aus schwachen Woertern ('Let You Go - Album Version') waren
	sie das einzige Titelwort, und das Produkt wurde ohne errored nicht einmal
	abgerufen (Audit 04.12.2026, [quer] zu BR-03)."""
	if not spotify_title or not spotify_title.isascii():
		return []
	nameless = _nameless_spec_set(spotify_title)
	return [w for w in _link_words(spotify_title) if w not in nameless]


# Verbindungswoerter zwischen zwei Artists im Handle ('deadly-guns-x-satirized').
_HANDLE_ARTIST_JOINERS = frozenset(("x", "and", "feat", "ft", "vs"))


def _artist_key(name: str) -> str:
	"""Ein Artistname zusammengezogen wie im Handle ('sin:port' -> 'sinport')."""
	return _squash(normalize(name or ""))


def _strip_artist_prefix(words: list[str], artist_keys) -> list[str]:
	"""Die Handle-Woerter ohne die Woerter AM ANFANG, die einen Quell-Artist
	bilden — je Artist hoechstens einmal, nur ganze Woerter ('sin-port' und
	'sinport' fuer 'sin:port'; 'Dead' streicht nichts aus 'deadly'). Bleibt
	nichts uebrig (der Titel ist der Artistname), die Woerter unveraendert.

	Shop-Woerter werden NICHT gestrichen: 'Black Out' muss
	'deadly-guns-black-out' behalten (BR-03, 04.12.2026)."""
	rest = list(words)
	left = [key for key in artist_keys if key]
	stripped = True
	while stripped and rest:
		stripped = False
		start = 1 if rest[0] in _HANDLE_ARTIST_JOINERS and len(rest) > 1 else 0
		for key in left:
			joined = ""
			for end in range(start, len(rest)):
				joined += rest[end]
				if len(joined) >= len(key):
					break
			if joined == key:
				rest = rest[end + 1:]
				left.remove(key)
				stripped = True
				break
	return rest or list(words)


def _handle_may_match(handle: str, title_words, artist_words=(), artist_keys=()) -> bool:
	"""Kann das Produkt mit diesem Handle der gesuchte Titel sein? Grosszuegig
	— ein zu Unrecht aussortierter Treffer setzt kein errored, der Track kaeme
	still in die Skip-Liste: es genuegt EIN aussagekraeftiges Titelwort im
	Handle (der Produkt-Titel wird mit Schwelle 92 verglichen; dort ist
	"&"/"and" gleich, "Pt."/"Part" und Tippfehler fallen inzwischen meist
	durch — der Vorfilter soll nicht strenger sein als der Vergleich), oder ein Wort des Handles, das einem
	Titelwort ab 5 Zeichen bis auf etwa eine Abweichung gleicht (bei 5-6
	Zeichen nur ein fehlender oder zusaetzlicher Buchstabe, ab 7 auch ein
	ersetzter oder vertauschter, ab etwa 11 Zeichen auch zwei; Woerter des
	Shop-Vokabulars nie). Ein Handle ohne Buchstaben ("123")
	sagt nichts ueber den Titel. Ein kopiertes Produkt ("...-copy",
	"copy-of-...": Shopify behaelt den Handle der Vorlage) wird abgerufen,
	wenn der Handle den Artist nennt — dort steht der neue Titel nur auf der
	Seite.

	artist_keys (_artist_key je Quell-Artist): die Woerter am Anfang des
	Handles, die den Artist bilden, zaehlen fuer die Titelwoerter nicht —
	sonst steckte 'dead' ('Left For Dead') in jedem 'deadly-guns-...' und alle
	24 Suchtreffer wurden abgerufen (Echtlauf 02.12.2026, Audit 04.12.2026
	BR-03)."""
	normalized = normalize(handle)          # Akzente wie im Titel-Vergleich
	squashed = _squash(normalized)
	if not re.search(r"[a-z]", squashed):
		return True
	title_part = "".join(_strip_artist_prefix(re.findall(r"[a-z0-9]+", normalized), artist_keys))
	if any(word in title_part for word in title_words):
		return True
	# Andere Schreibung im Shop ("Hypnotized"/"Hypnotised", "Colour"/"Color"):
	# bei Titeln mit nur EINEM aussagekraeftigen Wort fiel sonst jede
	# Abweichung still durch (Audit 30.11.2026). Verglichen wird Wort fuer
	# Wort mit den Woertern des Handles, erlaubt ist etwa eine Abweichung je
	# Wort (fuzz.ratio >= 85; lange Woerter ab etwa 11 Zeichen vertragen zwei;
	# Titelwoerter ab 5 Zeichen: bei 5-6 Zeichen traegt das nur einen
	# fehlenden oder zusaetzlichen Buchstaben, ab 7 auch einen ersetzten oder
	# vertauschten). Woerter des Shop-Vokabulars (_SHOP_WORDS) zaehlen dabei
	# nicht.
	# Nicht gegen den zusammengezogenen Handle und nicht ab 80: so kamen
	# "Bleak"/"Block" ueber "black" und "Rapier" ueber "reaper" wieder an das
	# Merch des Shops, und das Urteil hing an der Lage des Worts im Handle
	# (Gegenpruefung 30.11.2026).
	handle_words = [part for part in re.findall(r"[a-z0-9]+", normalized) if part not in _SHOP_WORDS]
	if any(len(word) >= 5 and fuzz.ratio(word, part) >= 85 for word in title_words for part in handle_words):
		return True
	if "copy" in normalized.split() and any(word in squashed for word in artist_words):
		return True
	return False


# Hoechstens so viele moegliche EPs je Suche (_maybe_ep_link). Gemessen
# 04.12.2026 (Stichprobe von 6 Suchseiten): hoechstens EIN Treffer je
# Suchseite trug 'variant='. Zwei lassen Platz fuer einen Track, der auf EP
# und Album steht, ohne die Abruf-Flut wieder zu oeffnen (24 Abrufe in 8 s
# loesten am 30.11.2026 22x HTTP 429 aus, siehe _candidates).
_EP_MAX_CANDIDATES = 2

# Der Shop haengt an einen Suchtreffer '&variant=<id>' an, wenn eine VARIANTE
# des Produkts zur Suche passte (Shopify). Gemessen 04.12.2026: die EP
# 'dimitri-k-made-for-war' (Platz 12, variant = 'Push The Limit WAV
# (Extended Version)'), 'yoshiko-atonement' (Platz 8, variant = 'Rush
# (Extended Version)'), 'deadly-guns-hardcore-nation-album' (Platz 2, Suche
# 'save me'); kein anderer Treffer der sechs Suchseiten trug es.
_VARIANT_PARAM_RE = re.compile(r"[0-9]+")


def _search_pos(url: str) -> int | None:
	"""Suchplatz eines Treffers (Shopify haengt '_pos=<n>' an), sonst None."""
	try:
		return int(parse_qs(urlparse(url).query).get("_pos", [""])[0])
	except ValueError:
		return None


def _rank_key(url: str) -> tuple:
	"""Sortierschluessel eines Suchtreffers: Suchplatz aufsteigend, Treffer
	ohne '_pos' danach, bei Gleichstand die Adresse."""
	pos = _search_pos(url)
	return (pos is None, pos if pos is not None else 0, url)


def _has_variant_param(url: str) -> bool:
	"""Traegt der Suchtreffer 'variant=<Ziffern>' (eine Variante passte zur
	Suche)? Die Nummer ist nur das Signal — welche Variante zaehlt,
	entscheidet die Produktseite."""
	values = parse_qs(urlparse(url).query).get("variant", [])
	return any(_VARIANT_PARAM_RE.fullmatch(value.strip()) for value in values)


def _maybe_ep_link(url: str, handle: str) -> bool:
	"""Koennte der Treffer ein EP/Album sein, das den Track nur in den
	Varianten nennt (Audit 04.12.2026, BR-01/BR-01b)? Ja, wenn sein Link
	'variant=<Ziffern>' traegt (_has_variant_param), der Handle Buchstaben
	hat, kein Merch-Wort und keine Kopie ist.

	Frueher entschied der Suchplatz (1-2): im echten Shop stand die richtige
	EP auf Platz 12 bzw. 8, auf Platz 2 ein anderes Produkt des Artists
	(BR-01b, 04.12.2026). Der Handle muss NICHT mit einem
	Quell-Artist beginnen: ein Album ohne Artist im Handle ('insolent-album')
	wuerde sonst nie geprueft; die Seite prueft den Artist ohnehin, und die
	Obergrenze _EP_MAX_CANDIDATES bevorzugt Handles mit Artist."""
	if not _has_variant_param(url):
		return False
	words = re.findall(r"[a-z0-9]+", normalize(handle))
	if not any(re.search(r"[a-z]", word) for word in words):
		return False
	return not any(word in _SHOP_WORDS or word in ("copy", "kopie") for word in words)


# 'Full Version'/'Long Version' als Mix-Angabe — 'full'/'long' allein ist ein
# Titelwort ('Full Power', 'So Long'), Audit 30.11.2026.
_FULL_VERSION_RE = re.compile(r"\b(?:full|long)\s+version\b")


def _is_product_page(soup) -> bool:
	"""Traegt die Seite Shopify-Produkt-Markup (og:type = product)?"""
	meta = soup.find("meta", attrs={"property": "og:type"})
	return bool(meta) and str(meta.get("content", "")).strip().lower() == "product"


def _is_full_version(title: str) -> bool:
	return bool(_FULL_VERSION_RE.search(normalize(title or "")))


# Tonformat in einem Variantennamen ('WAV (Extended Version)', 'Made For War
# WAV (Extended Version)', 'Freestylers - WAV (Radio Edit)'), Verzeichnis
# products.json vom 01.12.2026.
_FORMAT_WORD_RE = re.compile(r"(?i)(?<![a-z0-9])(?:wav|mp3|flac|aiff?|alac|m4a)(?![a-z0-9])")
# Shopify bettet in jede Produktseite `var meta = {"product": {..., "variants":
# [...]}}` ein (ShopifyAnalytics) — unabhaengig vom Theme.
_META_RE = re.compile(r"\bvar\s+meta\s*=\s*")
# Eine geschlossene Klammer-Angabe in einem Variantennamen.
_BRACKET_GROUP_RE = re.compile(r"[(\[][^()\[\]]*[)\]]")


def _variant_names(product) -> list[str] | None:
	"""Variantennamen aus Shopify-Produkt-JSON (`meta.product`, die Antwort
	von /products/<handle>.js oder ein products.json-Eintrag): `public_title`,
	sonst `title`; Shopifys Platzhalter 'Default Title' (Produkt ohne
	Varianten) faellt weg. None, wenn das JSON keine Variantenliste traegt —
	das ist "nicht lesbar", nicht "keine Extended-Variante"."""
	if not isinstance(product, dict):
		return None
	variants = product.get("variants")
	if not isinstance(variants, list):
		return None
	names = []
	for variant in variants:
		if not isinstance(variant, dict):
			return None
		name = variant.get("public_title") or variant.get("title")
		if isinstance(name, str) and name.strip() and name.strip().lower() != "default title":
			names.append(name.strip())
	return names


def _embedded_variant_names(html: str) -> list[str] | None:
	"""Die Varianten aus dem eingebetteten `var meta = {...}` der Produktseite;
	None, wenn es fehlt oder kaputt ist (dann bleibt /products/<handle>.js)."""
	decoder = json.JSONDecoder()
	for match in _META_RE.finditer(html or ""):
		try:
			meta, _ = decoder.raw_decode(html, match.end())
		except ValueError:
			continue
		if isinstance(meta, dict):
			names = _variant_names(meta.get("product"))
			if names is not None:
				return names
	return None


def _split_variant(name: str) -> tuple[str, str]:
	"""(Titelteil, Mix-Angabe) eines Variantennamens, ohne Tonformat.

	'WAV (Extended Version)' -> ('', '(Extended Version)'); bei EPs nennt die
	Variante den Track: 'Made For War WAV (Extended Version)' -> ('Made For
	War', '(Extended Version)'), 'Freestylers - WAV (Radio Edit)' ->
	('Freestylers', '(Radio Edit)'). Ein Titelteil nur aus Mix-Woertern
	('Extended Version WAV') ist die Mix-Angabe selbst."""
	text = re.sub(r"\s+", " ", _FORMAT_WORD_RE.sub(" ", name or "")).strip(" -\u2013|")
	parts = re.split(r"\s+[-\u2013\u2014|]\s+|\s*(?=[(\[])", text, maxsplit=1)
	head = parts[0].strip(" -\u2013|")
	mix = parts[1].strip(" -\u2013|") if len(parts) == 2 else ""
	if not clean_base_title(head):
		head, mix = "", text
	# Fail-closed: ein Trackname HINTER der Mix-Klammer ('WAV (Extended
	# Version) - Rush', '(Extended Version) Rush WAV', 'WAV (Extended
	# Version - Rush') ist ebenfalls ein Titelteil. Sonst blieb der Titelteil
	# leer, die Trackpruefung entfiel und die Extended-Variante eines anderen
	# EP-Tracks galt als Upgrade (01.12.2026).
	groups = _BRACKET_GROUP_RE.findall(mix)
	rest = re.sub(r"[()\[\]]", " ", _BRACKET_GROUP_RE.sub(" ", mix)).strip(" -\u2013\u2014|")
	if clean_base_title(_FULL_VERSION_RE.sub(" ", normalize(rest))):
		head = f"{head} {rest}".strip()
		mix = " ".join(groups) or rest
	return head, mix


def _long_variant(names, spotify_title: str, cand_mix_title: str) -> tuple[str | None, bool]:
	"""Die erste Variante, die eine lange Fassung DIESES Tracks ist.

	Lang wie an der Ueberschrift: eine lange Mix-Art (_LONG_MIX_TYPES) oder
	'Full/Long Version'; 'Radio Edit'/'Original Mix' als Variante ist kein
	Upgrade. Nennt die Variante einen Track (EP), muss er der gesuchte sein
	(Schwelle 92 wie am Produkt-Titel). Die Fassung prueft same_version
	gegen die Ueberschrift samt Variante ('Let You Go (VIP) (Extended
	Version)' ist keine Fassung von 'Let You Go - Radio Edit').

	Returns:
		(Variantenname oder None, ob eine lange Variante nur an der Fassung
		scheiterte)."""
	sp_base = clean_base_title(_amp(spotify_title))
	other_version = False
	for name in names:
		head, mix = _split_variant(name)
		if not (extract_mix_type(mix) in _LONG_MIX_TYPES or _is_full_version(mix)):
			continue
		if head:
			head_base = clean_base_title(_amp(head))
			if base_title_ratio(sp_base, head_base) < 92 or not numeric_tokens_match(sp_base, head_base):
				continue
		bracketed = mix if mix.startswith(("(", "[")) else f"({mix})"
		if same_version(spotify_title, f"{cand_mix_title} {bracketed}", spotify_first=True):
			return name, False
		other_version = True
	return None, other_version


# Mehrzahl einer Fassungs-Angabe im EP-Namen ('Atonement (Remixes)',
# 'Bootlegs'): same_version kennt nur die Einzahl als ganzes Wort.
# 'VIPs' wie 'VIP' (Gegenpruefung 04.12.2026: 'Made For War VIPs' galt als
# Original-EP).
# Ebenso das Partizip derselben Woerter ('Insolent Reworked', 'Refixed',
# 'Flipped', 'Edited', 'Bootlegged', 'Covered', 'Dubbed'): es blieb blosser
# Namensteil, die Extended-Variante eines Rework-EPs ersetzte das Original
# (04.12.2026). Gruppe 1 bzw. 2 ist die
# Grundform.
# 'Re-Work'/'Re-Fix' mit Bindestrich wie ohne, auch in der Einzahl ('Made
# For War Re-Fixed', 'Re-Works', 'Re-Fix' galten als Original-EP;
# 04.12.2026); der Bindestrich faellt in der Grundform weg.
# Ebenso mit Leerraum oder typografischem Strich (U+2010 bis U+2015) zwischen
# 're' und 'work'/'fix' - dieselben Trenner wie in _EP_OTHER_VERSION_RE unten
# (_RE_JOIN): 'Made For War Re Worked', 'Re Fixed', 'Re Works', 'Re Fix' und
# 'Re\u2013Worked' lieferten weiter den EP-Fund (Audit 04.12.2026, Nachtrag
# zur siebten Welle; Paket w7kl, nachgestellt). Die Einzahl braucht weiter einen Trenner ('Rework'/'Refix'
# sperrt schon same_version).
# Leerraum gilt nicht als Trenner, wenn das 're' das Ende einer
# Zusammenziehung ist (mindestens ZWEI Buchstaben + Apostroph + 're':
# "We're Made For War", auch mit typografischem Apostroph, Akut, Gravis oder oeffnendem
# Anfuehrungszeichen an seiner Stelle;
# "You're Wired", "They're Touched"): seit der siebten Welle sperrten solche
# EP-Namen den EP-Zweig (04.12.2026; vorher
# normale EP-Namen mit Fund). Ein Fassungswort in Anfuehrungszeichen
# ("'Re Wired'") bleibt gesperrt: dort steht vor dem Apostroph kein Buchstabe.
# Ohne Leerraum ("Rock'n'Reworked") gilt alles wie vor der siebten Welle.
# Das einzelne 'n' von "Rock'n'" ist keine Zusammenziehung: "Rock'n'Re
# Wired", "Rock'n'Re Made", "Rock'n'Re.Made" gaben bis zur neunten Welle den
# EP-Zweig frei (Audit 04.12.2026);
# darum verlangt der Rueckblick zwei Buchstaben ([^\W\d_]{2}, feste Breite).
# Ebenso Mehrzahl und Partizip der uebrigen Fassungswoerter, die same_version
# in der Einzahl kennt: 'Made For War Remasters', 'Reedits', 'Reedited',
# 'Demos', 'Megamixes', 'Megamixed', 'Reprises', 'Reprised', 'Remodes',
# 'Remoded', 'Intros', 'Outros' und 'Mash Ups' lieferten den EP-Fund, waehrend
# 'Remaster', 'Reedit', 'Demo' ... gesperrt waren (Audit 04.12.2026, Nachtrag
# zur siebten Welle: Mehrzahl/Partizip aller
# Fassungswoerter des Kerns, 74 Woerter, durchprobiert). Bewusst nicht: 'Lives', 'Cuts',
# 'Singles', 'Originals', 'Acoustics', 'Pianos', 'Masters' - normale EP-Namen.
# Als Trenner zaehlt ausser dem Strich jede Folge von Zeichen, die weder
# Buchstabe noch Ziffer sind ('Re.Made', 'Re_Made', 'Re\u2212Made' mit
# Minuszeichen, 'Re:Made', '(Re)Wired', unsichtbare Zeichen wie U+200B):
# 'Re_Made', 'Re.Made', 'Re\u2212Made' und
# 'Re\u200bMade' galten sonst weiter als EP-Fund; eine Liste einzelner Zeichen haette die
# naechste Schreibweise wieder durchgelassen (fail-closed, nur Recall - kein
# echter Produktname der Aufzeichnungen traegt eines dieser Woerter).
# Derselbe Trenner gilt fuer JEDEN Stamm der Liste in Einzahl, Mehrzahl und
# Partizip (Nachtrag,
# 05.12.2026): 'remix', 'remode' und 'reprise' standen ohne
# Trenner da, das Partizip kannte 'master' nicht, die Einzahl mit Trenner
# nur 'work' und 'fix' - 'Made For War Re-Prise', 'Re Mode', 'Re-Modes',
# 'Re_Mixes', 'Re.Edit', 'Re.Master', 'Re.Mastered' und 'Re.Rub' lieferten
# den EP-Fund (47 von 216 Formen aus neun Staemmen mal acht Trennern;
# tests/test_audit_nachtrag_blackreaper_trenner.py). Die Einzahl OHNE
# Trenner ('Remix', 'Reedit', 'Remaster', 'Remode', 'Reprise', 'Rerub')
# sperrt weiter same_version.
# U+02BC (MODIFIER LETTER APOSTROPHE) ist nach Unicode ein Buchstabe: vor
# und hinter ihm liegt keine Wortgrenze, und im Rueckblick zaehlte er zu den
# zwei Buchstaben - 'Rock' + U+02BC + 'n' + U+02BC + 'Re Wired' lieferte den
# EP-Fund, mit jedem anderen Apostroph nicht (Rest der neunten Welle).
# Beide Muster lesen den Namen deshalb ueber
# _plain_apostrophe (Nachtrag, 05.12.2026).
_RE_JOIN = r"(?:[-\u2010-\u2015]|(?<![^\W\d_]{2}['\u2019\u02bc\u00b4\u2018\u0060]re)[\W_]+)?"
_EP_PLURAL_RE = re.compile(
	(r"(?i)\b(?:(re-?mix|megamix|bootleg|re-?work|re-?fix|re-?edit|re-?master|re-?mode|re-?prise|flip|edit|dub"
	 r"|mash[\W_]*up|cover|version|mix|vip|demo|intro|outro)e?s"
	 r"|(re-?mix|megamix|re-?work|re-?fix|re-?edit|re-?master|edit|cover|mix)ed|(re-?mode|re-?prise)d"
	 r"|(flip)ped|(dub)bed|(bootleg)ged|(re-(?:work|fix|edit|master|mix|mode|prise|rub)))\b")
	.replace("re-?", "re" + _RE_JOIN).replace("re-(?:", "re" + _RE_JOIN[:-1] + "(?:"))


def _plain_apostrophe(text: str) -> str:
	"""U+02BC (MODIFIER LETTER APOSTROPHE) als U+2019 lesen: fuer die
	Fassungswort-Muster des EP-Namens ist er ein Apostroph wie jeder
	andere, kein Buchstabe (s. Kommentar ueber _RE_JOIN)."""
	return (text or "").replace("\u02bc", "\u2019")


def _ep_version_base(match) -> str:
	"""Grundform eines Fassungsworts aus _EP_PLURAL_RE ('Remixes'/'Reworked'/
	'Re-Fixed'/'Re Fixed' -> 'Remix'/'Rework'/'Refix')."""
	return re.sub(r"[\W_]", "", next(group for group in match.groups() if group))


# Fassungs-Angaben im EP-Namen, die utils nicht als Mix-Wort kennt: 'Insolent
# Rewired'/'Reimagined'/'Revisited', 'Toxic Machinery Edition', 'Deluxe
# Edition'. Unbelegt (keine der 18 echten Ueberschriften der Belege schreibt
# so), fail-closed, 04.12.2026: der EP-Zweig gilt dann als 'Titel passt
# nicht'. Bewusst nur diese ganzen Woerter, keine Regel 'Re...'/'...ed':
# 'Reloaded', 'Reborn', 'Wasted', 'Twisted' sind normale EP-Namen.
# Ebenso mit Bindestrich und 'Editions' ('Re-Wired', 'Re-Imagined',
# 'Re-Visited' galten als Original-EP; 04.12.2026).
# Ebenso weitere eindeutige Fassungswoerter, die utils nicht kennt (Audit
# 04.12.2026, an der echten Seite 'Dimitri K - Made For War'
# nachgestellt: 'Made For War Rerubbed', 'Reconstructed', 'Revamped',
# 'Remade', 'Redux', 'Retouched', 'Reinterpreted', 'Remodelled' und die
# deutsche Mehrzahl 'Remixe' lieferten den EP-Fund): Re-Rubs/Rerubbed,
# Redux, Remade/Re-Make/Remakes, Reconstructed/Reconstruction(s),
# Reinterpreted/Reinterpretation(s), Retouched, Remodel(l)ed, Revamped,
# Remixe. 'Rerub', 'Re-Rub' und 'Remake' (Einzahl) sperrt schon
# same_version ('Fassung passt nicht') und stehen deshalb nicht hier.
# 'Remixe' auch als 'Re-Mixe'. Bewusst: 'Redux'
# traegt auch echte Originaltitel ('Terminal Redux' von Vektor, ein Album
# von 2016, in den Spotify-Aufzeichnungen); ein Blackreaper-EP mit so einem
# Namen gilt als andere Fassung — fail-closed, nur Recall, kein echtes
# Blackreaper-Produkt traegt das Wort. Auch 'Re-Dux'/'Re Dux':
# jedes Wort der Liste, das mit 're' beginnt, gilt mit Trenner gleich
# (Nachtrag, 05.12.2026).
# Zwischen 're' und dem Stamm auch Leerraum oder ein typografischer Strich
# (U+2010 bis U+2015): 'Made For War Re Rubbed', 'Re\u2013Made', 'Re Mixe',
# 'Re Imagined' lieferten weiter den EP-Fund (Audit 04.12.2026, siebte Welle,
# Paket w7kl). Nur fuer die
# Woerter dieser Liste; 're' muss ein Wortanfang sein ('We Are Made', 'Fire
# Made' bleiben Namen).
# ('Re-Make' nur MIT Trenner: 'Remake' sperrt schon same_version, s.o.)
# Das 're' einer Zusammenziehung ist kein Fassungswort ("We're Made For
# War", "You\u2019re Touched" bleiben Namen):
# das erkennt _RE_JOIN oben bei _EP_PLURAL_RE - nur mindestens zwei
# Buchstaben + Apostroph + 're' + Leerraum ("Rock'n'Re Wired" bleibt
# gesperrt, neunte Welle). Ein Fassungswort in Anfuehrungszeichen ("'Rewired'",
# "'Re Wired'", "Rock'n'Rewired") bleibt gesperrt wie vor der siebten Welle;
# eine Sperre fuer jedes 're' hinter einem Apostroph (erster Stand der
# Regel) haette diese Namen freigegeben (Nachtrag,
# 04.12.2026).
_EP_OTHER_VERSION_RE = re.compile(
	(r"(?i)\b(?:re-?wired|re-?imagined|re-?visited|editions?"
	 r"|re-?rubs|re-?rubbed|re-?dux|re-?made|re-make|re-?makes"
	 r"|re-?construct(?:ed|ions?)|re-?interpret(?:ed|ations?)|re-?touched|re-?modell?ed|re-?vamped|re-?mixe)\b")
	.replace("re-?", "re" + _RE_JOIN).replace("re-make", "re" + _RE_JOIN[:-1] + "make"))


def _same_track_title(sp_base: str, other_base: str) -> bool:
	"""Derselbe Titel wie an der Ueberschrift einer Single: Schwelle 92 und
	gleiche Zahlen. EIN Vergleich fuer die Varianten eines EPs und fuer die
	Sperre 'Ueberschrift nennt den Track schon' (_heading_names_track)."""
	return base_title_ratio(sp_base, other_base) >= 92 and numeric_tokens_match(sp_base, other_base)


def _heading_names_track(sp_base: str, cand_base: str) -> bool:
	"""Nennt die Ueberschrift (ohne Artist) den Track schon selbst — jedes
	Wort des Spotify-Titels steht dort, auch verlaengert ('hurt' in 'hurts')?
	Dann ist das Produkt eine andere Fassung des Tracks ('Hurt (Toxic
	Machinery)', 'Let You Go 2.0'), kein EP: der EP-Zweig wuerde den Zusatz
	sonst als EP-Namen lesen und die Titelsperre umgehen (Gegenpruefung
	04.12.2026). Im Zweifel True — dann bleibt es beim 'Titel passt nicht'.

	Mindestens so unscharf wie der Variantenvergleich (_same_track_title):
	auch eine Wortfolge der Ueberschrift, die wie eine Variante als derselbe
	Titel gilt ('Color Of Night' fuer 'Colour Of Night', 'Hypnotised' fuer
	'Hypnotized'), nennt den Track. Sonst lief die Remix-Single 'Color Of
	Night (Toxic Machinery)' in den EP-Zweig, die Remixer-Klammer galt als
	EP-Name und das Original fand das Remix-Produkt
	(04.12.2026, BR-offen-1)."""
	cand_words = cand_base.split()
	sp_words = sp_base.split()
	if all(any(word.startswith(sp) for word in cand_words) for sp in sp_words):
		return True
	for size in {len(sp_words) - 1, len(sp_words), len(sp_words) + 1}:
		if size < 1:
			continue
		for start in range(0, len(cand_words) - size + 1):
			if _same_track_title(sp_base, " ".join(cand_words[start:start + size])):
				return True
	return False


# Klammer im EP-Namen, die den EP-Zweig nicht sperrt: Gast-Credit oder eine
# Original-Angabe (_ep_name_has_foreign_bracket).
_EP_BRACKET_OK_RE = re.compile(r"(?:feat\.?|ft\.?|featuring|with)\s+\S|original(?:\s+(?:mix|version))?$")
# Zeichen im EP-Namen ausserhalb gueltiger ()/[]-Gruppen, die den EP-Zweig
# sperren: Klammerreste und Satzzeichen-Trenner (_ep_name_has_foreign_bracket).
_EP_NAME_STRAY_RE = re.compile(r"[()\[\]{}/:\\]")


def _ep_name_has_foreign_bracket(ep_name: str) -> bool:
	"""Traegt der EP-Name eine Klammer, die weder Gast/Feat noch eine
	Original-Angabe ist? Dann ist es kein Original-EP: die Shop-Schreibweise
	'Titel (Remixer)' (BR-02) nennt einen Remix ohne das Wort 'Remix', und
	same_version/remix_status_matches erkennen sie gegen ein Original nicht
	— 'Yoshiko - Insolent (Toxic Machinery)' lieferte die Extended-Variante
	von 'Hurt' als Fund fuer das Spotify-Original
	(04.12.2026, BR-offen-2). Fail-closed: jede andere Klammer sperrt, ebenso
	ein Klammerzeichen ausserhalb einer geschlossenen ()/[]-Gruppe ('{..}',
	offene Klammer) und ein Satzzeichen-Trenner ('/', ':', '\\') — dahinter
	kann der Remixer stehen (vorsorglich, ohne Beleg)."""
	for group in _BRACKET_GROUP_RE.findall(ep_name or ""):
		inner = normalize(group[1:-1]).strip()
		if inner and not _EP_BRACKET_OK_RE.match(inner):
			return True
	return bool(_EP_NAME_STRAY_RE.search(_BRACKET_GROUP_RE.sub(" ", ep_name or "")))


def _variant_has_foreign_bracket(name: str) -> bool:
	"""Traegt der Variantenname eines EPs ausser der Mix-Angabe ('(Extended
	Version)', '(Radio Edit)') eine Klammer, die weder Gast/Feat noch eine
	Original-Angabe ist? Die Shop-Schreibweise 'Titel (Remixer)' (BR-02) im
	Variantennamen ('Hurt (Toxic Machinery) WAV (Extended Version)') ist ein
	Remix; same_version sieht in '(Toxic Machinery)' keine andere Fassung und
	remix_status_matches prueft nur den Vergleichstitel — das Spotify-
	Original fand die Remix-Variante (04.12.2026). Fail-closed
	wie _ep_name_has_foreign_bracket: jede andere Klammer sperrt."""
	for group in _BRACKET_GROUP_RE.findall(_FORMAT_WORD_RE.sub(" ", name or "")):
		inner = normalize(group[1:-1]).strip()
		if not inner or _EP_BRACKET_OK_RE.match(inner):
			continue
		if extract_mix_type(inner) is None and not _is_full_version(inner):
			return True
	return False


def _ep_track_variants(names, spotify_title: str, ep_name: str):
	"""Die Varianten eines EP-Produkts, die DIESEN Track nennen (Audit
	04.12.2026, BR-01): 'Push The Limit WAV (Extended Version)' im Produkt
	'Dimitri K - Made For War'. None, wenn keine Variante den Track nennt
	(Titel wie an der Ueberschrift: Schwelle 92 und gleiche Zahlen).

	Der EP-Name geht als Klammer in den Fassungsvergleich ein ('Push The
	Limit (Made For War) (Extended Version)'), sonst waere 'Rush (Extended
	Version)' aus 'Atonement (Remixes)' ein Fund fuer das Original 'Rush'
	(BR-01).

	Eine Variante mit fremder Klammer (_variant_has_foreign_bracket) nennt
	nicht DIESEN Track, sondern eine andere Fassung von ihm.

	Returns:
		(Vergleichstitel, lange Variante oder None, ob eine lange Variante
		nur an der Fassung scheiterte, ob das Produkt vom Track auch eine
		Kurzfassung fuehrt) oder None."""
	sp_base = clean_base_title(_amp(spotify_title))
	track = []
	for name in names:
		head, mix = _split_variant(name)
		if not head:
			continue
		head_base = clean_base_title(_amp(head))
		if _same_track_title(sp_base, head_base) and not _variant_has_foreign_bracket(name):
			track.append((name, head, mix))
	if not track:
		return None
	ep = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", _EP_PLURAL_RE.sub(_ep_version_base, _plain_apostrophe(ep_name)))).strip()
	compare_title = f"{track[0][1]} ({ep})" if ep else track[0][1]
	has_short = any(extract_mix_type(mix) in _SHORT_MIX_TYPES for _name, _head, mix in track)
	variant, other_version = _long_variant([name for name, _head, _mix in track], spotify_title, compare_title)
	return compare_title, variant, other_version, has_short


# Blackreaper nennt keine Laengen. Ein Spotify-'Original Mix'/'Main Mix'
# unter dieser Laenge gilt gegen die Extended-Variante als kurze Fassung
# (Audit 04.12.2026, QU-02); die Blackreaper-Tracks auf Spotify sind 124 bis
# 196 s lang, alle 12 'Original Mix' des Korpus 314 bis 444 s.
_ORIGINAL_MIX_MAX_LEN = 240


def _remixer_bracket_as_remix(title: str, remixer) -> str:
	"""'Hurt (Toxic Machinery)' -> 'Hurt (Toxic Machinery Remix)', wenn der
	Spotify-Titel genau diesen Remixer nennt (extract_remix_author) und die
	Klammer nur aus seinem Namen besteht. So schreibt der Shop Remixe
	(Echtlauf 02.12.2026, Audit 04.12.2026 BR-02). Ohne Remix auf Spotify
	bleibt alles, wie es ist: eine Gast- oder Credit-Klammer gegen das
	Original waere sonst ein Remix."""
	if not remixer:
		return title
	want = normalize(remixer).split()

	def _as_remix(match):
		group = match.group(0)
		if normalize(group[1:-1]).split() != want:
			return group
		return f"{group[0]}{group[1:-1].strip()} Remix{group[-1]}"

	return _BRACKET_GROUP_RE.sub(_as_remix, title or "")


# <title> einer Bot-Abfrage/Drosselseite statt Suchergebnis oder Produkt
# (Shopify, Cloudflare). So eine Seite hat keine Links und kein h1 — sie
# galt als "keine Treffer" bzw. "passt nicht", errored blieb False und der
# Track kam still in die Skip-Liste (Audit 30.11.2026).
_BLOCKED_TITLE_MARKERS = (
	"just a moment", "attention required", "too many requests", "access denied",
	"needs to be verified", "verify your connection", "verifying your connection",
	"verifying you are human", "are you a robot", "captcha",
)


def _looks_blocked(page_title, query: str = "") -> bool:
	"""Ist der Seitentitel der einer Bot-Abfrage/Drosselseite?

	query: was gesucht wurde (Suchanfrage bzw. Spotify-Titel). Ein Marker,
	der auch darin steht, zaehlt nur am Anfang des Seitentitels — eine Bot-
	Seite beginnt mit ihm ('Just a moment...'), die Suchseite schreibt die
	Anfrage hinein ('Search: 0 results found for "... Access Denied"'). Sonst
	galten echte Null-Treffer fuer 'Access Denied'/'Captcha' in jedem Lauf als
	Fehler und der Track kam nie in die Skip-Liste (Gegenpruefung 01.12.2026)."""
	title = (page_title or "").lower().strip() if isinstance(page_title, str) else ""
	asked = query.lower() if isinstance(query, str) else ""
	return any(title.startswith(marker) or (marker in title and marker not in asked)
				for marker in _BLOCKED_TITLE_MARKERS)


# Shopify-Suchseite ohne Treffer: '<title>Search: 0 results found for "..."'.
_ZERO_RESULTS_RE = re.compile(r"(?<![0-9])0\s+results?\b")
# Eine Zahl im Seitentitel ausserhalb der Anfrage: die Trefferzahl.
_TITLE_NUMBER_RE = re.compile(r"(?<![0-9a-z])[0-9]+(?![0-9a-z])")


def _search_page_recognized(page_title, query: str) -> bool:
	"""Zeigt die Suchseite ohne Produkt-Links POSITIV, dass es keine Treffer
	gibt? Der Shopify-Titel nennt die Anfrage ('Search: 0 results found for
	"The Rocketman under my skin"') bzw. '0 results'. Eine leere Seite oder
	eine Seite ohne diesen Titel ('Black Reaper') galt sonst als vollstaendige
	Suche ohne Treffer, auch wenn der Status nicht ermittelbar war, und der
	Track kam still in die Skip-Liste (Audit 04.12.2026).

	Die Anfrage im Titel reicht nur, wenn ausserhalb von ihr keine Zahl
	ueber 0 steht: 'Search: 12 results found for "..."' meldet Treffer, deren
	Links nicht gelesen wurden (halb gerendert, anderes Theme) — das ist
	keine vollstaendige Suche (04.12.2026).

	Belegt an echten Seiten (04.12.2026, kein Codewechsel): die leere Suche
	'Search: 0 results found for "Radical Redemption resurrexion" – Black
	Reaper' (0 Produkt-Links, 12:13) gilt als vollstaendig; die sechs
	Suchseiten mit Treffern ('Search: 16 results found for "Dimitri K push
	the limit" – Black Reaper' u. a., 11:57-12:00) gelten ohne gelesene Links
	als unvollstaendig (tests/test_audit_welle3_blackreaper.py)."""
	title = " ".join(page_title.lower().split()) if isinstance(page_title, str) else ""
	asked = " ".join((query or "").lower().split())
	if not title:
		return False
	if _ZERO_RESULTS_RE.search(title):
		return True
	if not (asked and asked in title):
		return False
	rest = title.replace(asked, " ")
	return all(int(number) == 0 for number in _TITLE_NUMBER_RE.findall(rest))


def _amp(text: str) -> str:
	"""'&' als 'and' — fuer den Titelvergleich ('Raise & Revolt' gegen
	'Raise And Revolt' lag mit 85,7 unter der Schwelle 92, Gegenpruefung
	01.12.2026). Nur fuer Titel, nie fuer Artist-Credits ('A & B')."""
	return re.sub(r"\s*&\s*", " and ", text or "")


def _mix_part(title: str) -> str:
	"""Was hinter dem Haupttitel steht (Klammern, ' - '-Segmente), ohne
	Klammerzeichen; "" ohne solchen Zusatz. 'Pirate Radio' hat keinen —
	sein 'Radio' ist ein Titelwort, keine Mix-Angabe."""
	parts = re.split(r"\s+[-\u2013\u2014|]\s+|\s*[(\[]", title or "", maxsplit=1)
	return re.sub(r"[()\[\]]", " ", parts[1]) if len(parts) == 2 else ""


# Shop-Sperren, bei denen jeder weitere Abruf dieselbe Antwort bekaeme:
# Drosselung (429), Shopify-Bot-Sperre (430 'Security Rejection'), 403.
# 503 bleibt ein Fehler nur dieses Kandidaten (Audit 30.11.2026).
_BLOCK_STATUSES = (403, 429, 430)


# Cloudflare-Pruefseite (gemessen 12.12.2026, am 04.12.2026 noch nicht da):
# blackreaper.nl beantwortet jeden Abruf OHNE Browser - Produktseite und
# /products/<handle>.js - mit HTTP 403, Kopfzeile 'cf-mitigated: challenge'
# und der Seite 'Verifying your connection...'. Der erste Abruf einer
# Produktseite loeste so die Rast aus, und jeder weitere Track des Laufs
# endete "Unvollstaendig" (Log eines Laufs vom 12.12.2026: 3 von 6 Tracks).
# Der Browser der Suche bekommt dieselben Seiten mit HTTP 200: nach einer
# Pruefseite laufen Produktseiten und Varianten fuer den Rest des Laufs
# ueber ihn (BlackreaperSearch._page_html). Eine Antwort OHNE diese
# Kopfzeile bleibt, was sie war (403/429/430 = Sperre).
def _is_challenge(response) -> bool:
	"""Ist die Antwort Cloudflares Pruefseite fuer Abrufe ohne Browser?"""
	headers = getattr(response, "headers", None)
	try:
		value = headers.get("cf-mitigated", "") if headers is not None else ""
	except Exception:
		return False
	return isinstance(value, str) and value.strip().lower() == "challenge"


class _BrowserResponse:
	"""HTTP-Status einer im Browser geladenen Seite in der Form, die
	utils.is_gone und _http_status an einer requests-Antwort lesen."""

	def __init__(self, status_code: int):
		self.status_code = status_code


def _browser_http_error(status: int, url: str) -> requests.HTTPError:
	"""Derselbe Fehler, den raise_for_status fuer diesen Status wuerfe - der
	per-Link-try behandelt Browser und requests gleich."""
	return requests.HTTPError(f"{status} Error for url: {url}", response=_BrowserResponse(status))


# Text einer Adresse derselben Herkunft aus der geladenen Seite heraus
# (execute_async_script): so liest auch das Theme des Shops seine .js.
_FETCH_TEXT_JS = (
	"const done = arguments[arguments.length - 1];"
	"fetch(arguments[0], {credentials: 'same-origin'})"
	".then(r => r.text().then(t => done({status: r.status, text: t})))"
	".catch(e => done({error: String(e)}));"
)


def _page_status(driver):
	"""HTTP-Status der Selenium-Seite (Navigation Timing wie
	bandcamp._page_status) oder None, wenn nicht ermittelbar. None ist hier
	KEIN Fehler: die Suche lief frueher ganz ohne Status."""
	try:
		status = driver.execute_script(_NAV_STATUS_JS)
	except Exception:
		return None
	if isinstance(status, bool) or not isinstance(status, int) or status <= 0:
		return None
	return status


def _http_status(exc: BaseException):
	"""HTTP-Status einer requests-Exception oder None (ConnectionError u.ae.
	haben keine Response; `is None` statt Truthiness wie in utils.is_gone)."""
	response = getattr(exc, "response", None)
	return getattr(response, "status_code", None) if response is not None else None


class BlackreaperSearch:
	"""
	Sucht auf Blackreaper.nl nach einer Extended-Version eines Spotify-Tracks.

	Args:
		log: Logging-Callback. Wenn None, kein Output.
	"""

	# Nach einer Sperre (Bot-Abfrage auf Such- oder Produktseite, HTTP
	# 403/429/430 auf Suchseite, Produktseite oder .js) ruht Blackreaper fuer
	# den Rest des Finder-Laufs: frueher endete nur der eine Track, der
	# naechste startete wieder einen Browser (rund 14 s je Track, gemessen
	# 04.12.2026) — hunderte Abrufe gegen einen Shop, der gerade abweist.
	# Muster und Bindung wie HardtunesSearch: erkannt am Slot-Pool, den der
	# Finder zu jedem Laufstart frisch anlegt (utils.reset_selenium_slots);
	# ein neuer Lauf sucht wieder. Zeitueberschreitung, 5xx, 404/410 und
	# kaputte Seiten loesen keine Rast aus (nur errored fuer den Track).
	_rest_pool = None

	# Abrufe ohne Browser bekamen in diesem Lauf die Cloudflare-Pruefseite
	# (_is_challenge): Produktseiten und Varianten laufen fuer den Rest des
	# Laufs ueber den Browser. Bindung an den Slot-Pool wie _rest_pool - ein
	# neuer Lauf versucht es wieder ohne (ein Abruf).
	_browser_pool = None
	# So viele Sekunden hat die Pruefseite im Browser, sich aufzuloesen (ein
	# Blick je Sekunde). Gemessen 12.12.2026: die Produktseite stand sofort.
	CHALLENGE_WAIT_S = 15

	def __init__(self, log=None):
		self._log = log or (lambda _: None)
		# True wenn die Suche transient fehlschlug (Selenium/Netz). Der Finder
		# schreibt einen so fehlgeschlagenen Track NICHT in die Skip-Liste.
		self.errored: bool = False
		# Handles, die _candidates nur als moegliche EP abrufen laesst (BR-01).
		self._ep_handles: set[str] = set()
		# Diese Suche hat eine Sperre gesehen (selbst oder in einem parallelen
		# Track): keine weiteren Abrufe.
		self._blocked: bool = False
		# Browser dieser Suche; im Browser-Betrieb bleibt er nach der
		# Suchseite fuer die Produktseiten offen (find_upgrade schliesst ihn).
		self._driver = None

	@classmethod
	def _needs_browser(cls) -> bool:
		"""Laufen Produktseiten in diesem Lauf ueber den Browser?"""
		return cls._browser_pool is not None and cls._browser_pool is _shop_utils._DRIVER_SEMAPHORE

	def _note_challenge(self) -> None:
		"""Ein Abruf ohne Browser bekam die Pruefseite: ab jetzt Browser.
		Abrufe ohne Browser gibt es nur, solange der Browser-Betrieb nicht gilt
		- der Hinweis steht also einmal je Lauf im Log (bei parallelen Tracks
		im selben Augenblick hoechstens je Track einmal)."""
		self._log(t("Blackreaper: Abruf ohne Browser abgewiesen (Cloudflare-Prüfseite) – Produktseiten laufen für den Rest des Laufs über den Browser"))
		BlackreaperSearch._browser_pool = _shop_utils._DRIVER_SEMAPHORE

	def _open_browser(self):
		"""Der Browser dieser Suche (ein Selenium-Slot), bei Bedarf gestartet."""
		if self._driver is None:
			self._driver = make_firefox_driver()
			self._driver.set_page_load_timeout(20)
		return self._driver

	def _close_browser(self) -> None:
		driver, self._driver = self._driver, None
		if driver is not None:
			safe_quit_driver(driver)

	@classmethod
	def _is_resting(cls) -> bool:
		"""Ruht Blackreaper nach einer Sperre? Nur im Finder-Lauf, in dem sie
		kam (neuer Slot-Pool = neuer Lauf)."""
		return cls._rest_pool is not None and cls._rest_pool is _shop_utils._DRIVER_SEMAPHORE

	@classmethod
	def _rest(cls) -> None:
		cls._rest_pool = _shop_utils._DRIVER_SEMAPHORE

	def _note_block(self, reason: str) -> None:
		"""Sperre: errored, Schluss fuer diesen Track, Blackreaper ruht fuer
		den Lauf."""
		self._log(t("Blackreaper: Sperre ({reason}) – Blackreaper ruht für den Rest des Laufs").format(reason=reason))
		self.errored = True
		self._blocked = True
		BlackreaperSearch._rest()

	def _stop_if_resting(self) -> bool:
		"""Ruht Blackreaper (Sperre in diesem oder einem parallelen Track): die
		Suche ist unvollstaendig (errored, nicht in die Skip-Liste)."""
		if self._blocked:
			return True
		if not BlackreaperSearch._is_resting():
			return False
		self._log(t("Blackreaper ruht nach einer Sperre für den Rest des Laufs – Suche unvollständig"))
		self.errored = True
		self._blocked = True
		return True

	# ==============================
	# PUBLIC
	# ==============================

	def find_upgrade(self, spotify_artist: str, spotify_title: str, spotify_len: int, *, all_artists: list[str] | None = None) -> str | None:
		"""
		Sucht auf Blackreaper nach einer Extended-Version.

		Args:
			all_artists: komplette Artist-Liste des Quell-Tracks. Das Artist-
				Segment des Produkt-Titels ("A & B - Titel") wird gegen die
				ganze Liste korroboriert (utils.artist_credit_matches). Fehlt
				die Liste, zaehlt nur spotify_artist (Legacy-Aufruf).

		Returns:
			Blackreaper-URL wenn Extended-Version gefunden, sonst None.
		"""
		try:
			return self._find_upgrade(spotify_artist, spotify_title, spotify_len, all_artists=all_artists)
		finally:
			# Im Browser-Betrieb blieb der Browser der Suche fuer die
			# Produktseiten offen: auf jedem Weg hinaus schliessen (Slot frei).
			self._close_browser()

	def _find_upgrade(self, spotify_artist: str, spotify_title: str, spotify_len: int, *, all_artists: list[str] | None = None) -> str | None:
		self.errored = False
		self._blocked = False
		if self._stop_if_resting():
			return None
		src_artists = [a for a in (all_artists or [spotify_artist]) if a and str(a).strip()]
		if spotify_artist and spotify_artist not in src_artists:
			src_artists.insert(0, spotify_artist)
		base_title = clean_base_title(spotify_title)
		# Suchanfrage mit dem Remixer OHNE Laenderkuerzel-Klammer (utils.search_remix_author, Paket rk).
		# Auch _remixer_bracket_as_remix nimmt ihn so ('(Rein)' fuer Spotify 'Rein (NL) Remix').
		remix_author = search_remix_author(spotify_title)
		if remix_author:
			search_title = f"{base_title} {remix_author} remix"
		else:
			search_title = base_title

		found_links = self._search(spotify_artist, search_title)
		# Sperre in DIESER Suche: Schluss (errored steht schon).
		if self._blocked:
			return None
		# Ruht Blackreaper inzwischen wegen eines PARALLELEN Tracks, entscheidet
		# die Schleife vor dem ersten Abruf. Ohne Kandidaten gibt es nichts
		# mehr abzurufen - die Suche ist vollstaendig (Log eines Laufs vom
		# 12.12.2026: "FOUND LINKS: 0", drei Sekunden spaeter "ruht nach einer
		# Sperre ... Suche unvollständig"; vorher stand hier _stop_if_resting).
		br_links = self._candidates(found_links, spotify_title, src_artists)

		# Per-Link-try: ein einzelner fehlschlagender requests.get/Parse darf
		# NICHT die restlichen Links abbrechen (frueher umschloss ein try die
		# ganze Schleife). Bei Fehler errored setzen + naechsten Link pruefen.
		# Ausnahme HTTP 429: der Shop drosselt, jeder weitere Abruf bekaeme
		# dieselbe Antwort — dann ist fuer diesen Track Schluss (30.11.2026).
		for pos, url in enumerate(br_links):
			if self._stop_if_resting():
				break
			try:
				self._log(t("Prüfe Blackreaper: {url}").format(url=url))

				# Fehlerseite (429/503) != "passt nicht" — Exception fliegt in
				# den per-Link-try, der errored setzt (Skip-Listen-Schutz).
				# Ausnahme 404/410 (utils.is_gone): Produkt geloescht, kein errored.
				html = self._page_html(url, spotify_title)
				soup = BeautifulSoup(html, "html.parser")

				# Bot-Abfrage MIT h1 ('Just a moment...' + <h1>blackreaper.nl</h1>)
				# lief sonst als "Artist passt nicht" ohne errored durch
				# (Gegenpruefung 01.12.2026). Eine Produktseite ist nie eine.
				page_title = soup.title.get_text(" ") if soup.title else ""
				if not _is_product_page(soup) and _looks_blocked(page_title, spotify_title):
					self._log(t("Blackreaper: kein Produkt-Titel auf der Seite"))
					self._note_block(t("Bot-Abfrage"))
					break

				# Titel/Artist STRUKTURIERT aus dem Produkt-Titel (h1) matchen.
				# Frueher lief token_set_ratio gegen den KOMPLETTEN Seitentext
				# (inkl. Navigation und "Related products") — sobald die Tokens
				# irgendwo auf der Seite vorkamen, war der Score 100 und die
				# Produktseite eines ANDEREN Tracks galt als Fund (Audit
				# 2026-08-30).
				# Ohne h1 nur auf einer erkennbaren Produktseite den <title>
				# nehmen: eine Bot-Abfrage ('Your connection needs to be
				# verified') lief sonst als "Artist passt nicht" durch. Keine
				# Produktseite = Parserfehler, errored (Audit 30.11.2026).
				title_el = soup.find("h1")
				if title_el is None and _is_product_page(soup):
					title_el = soup.title
				product_title = title_el.get_text(" ") if title_el else ""
				if not product_title.strip():
					self._log(t("Blackreaper: kein Produkt-Titel auf der Seite"))
					self.errored = True
					continue

				# "Artist - Titel (Mix)" zerlegen: Artist-Segment(e) muessen
				# Subset-sicher passen, der Rest ist der Kandidaten-Titel.
				# '(Remixer)' ohne das Wort Remix gilt als '(Remixer Remix)',
				# wenn Spotify genau diesen Remixer nennt (BR-02).
				match_title = _remixer_bracket_as_remix(product_title, remix_author)
				segments = re.split(r"\s+[-–|]\s+", match_title.replace("—", "-"))
				# Collab-Segmente ("A & B") gegen ALLE Quell-Artists
				# korroborieren — nur gegen den Erst-Artist war das nie ein
				# Match (2026-09-13).
				artist_seg_idx = [
					i for i, seg in enumerate(segments)
					if artist_credit_matches(seg, src_artists)
				]
				if not artist_seg_idx:
					self._log(
						t("Blackreaper: Artist passt nicht (Produkt-Titel: {title})").format(title=repr(product_title))
					)
					continue

				cand_title = " ".join(
					seg for i, seg in enumerate(segments) if i not in artist_seg_idx
				)
				cand_mix_title = " - ".join(
					seg for i, seg in enumerate(segments) if i not in artist_seg_idx
				)
				sp_mix = extract_mix_type(spotify_title)
				# Kurz nur, wenn die Kurz-Angabe HINTER dem Haupttitel steht:
				# 'Pirate Radio'/'The Final Cut'/'Single' sind die normale
				# Fassung, ihr Original Mix ist kein Upgrade (Gegenpruefung
				# 01.12.2026). 'Pirate Radio - Radio Edit' bleibt kurz.
				sp_short = (sp_mix in _SHORT_MIX_TYPES
							and extract_mix_type(_mix_part(spotify_title)) in _SHORT_MIX_TYPES)
				# '&' = 'and' auf beiden Seiten (Gegenpruefung 01.12.2026).
				sp_base = clean_base_title(_amp(spotify_title))
				cand_base = clean_base_title(_amp(cand_title))
				# Zahlen-Tokens muessen identisch sein ('2k26' != '2k20').
				# Leerer Basistitel ist nie ein Titel-Match (utils.base_title_ratio).
				# Schwelle 92 wie Hardtunes: mit 80 ging bei kurzen Titeln ein
				# ANDERER Song desselben Artists durch ('Dead' -> 'Deadly',
				# 'Cut The Crap' -> 'The Crap'; Audit 30.11.2026).
				if (base_title_ratio(sp_base, cand_base) < 92
						or not numeric_tokens_match(sp_base, cand_base)):
					# EP: die Ueberschrift nennt das EP, die Variante den Track
					# ('Push The Limit WAV (Extended Version)', BR-01).
					# Nennt die Ueberschrift den Track schon (mit Zusatz), ist sie
					# eine andere Fassung, kein EP.
					# Ebenso ein EP-Name mit Remixer-Klammer (BR-offen-2) oder aus
					# mehr als einem Segment ausser dem Artist ('Insolent - Toxic
					# Machinery': der Remixer als eigenes Segment, fail-closed;
					# echte Ueberschriften sind 'Artist - Titel').
					# Ebenso ein EP-Name mit einer Fassungs-Angabe, die utils nicht
					# kennt ('Rewired', 'Edition'; _EP_OTHER_VERSION_RE).
					if (_heading_names_track(sp_base, cand_base) or _ep_name_has_foreign_bracket(cand_title)
							or _EP_OTHER_VERSION_RE.search(_plain_apostrophe(cand_title))
							or len(segments) - len(artist_seg_idx) > 1):
						self._log(t("Blackreaper: Titel passt nicht ({title})").format(title=repr(cand_title)))
						continue
					names = _embedded_variant_names(html)
					if names is None and _product_handle(url) in self._ep_handles:
						names = self._fetch_variant_names(url)
						if names is None:
							self._log(t("Blackreaper: Varianten nicht lesbar"))
							self.errored = True
							continue
					ep = _ep_track_variants(names or [], spotify_title, cand_title)
					if ep is None:
						self._log(t("Blackreaper: Titel passt nicht ({title})").format(title=repr(cand_title)))
						continue
					found = self._judge_ep(ep, url, spotify_title, sp_mix, sp_short, spotify_len)
					if found:
						return found
					continue

				# Blackreaper nennt die Fassung nie in der Ueberschrift (0 von
				# 140 Produkten): ein 'Original Mix'/'Main Mix' scheiterte am
				# Vergleich gegen die h1 (Mix-Typ None), bevor die Varianten
				# gelesen wurden (Audit 04.12.2026, QU-02). Ohne Laengenangabe
				# des Shops gilt nur ein KURZER Original Mix als Original
				# dieser Seite; ein langer ist meist schon die Langfassung.
				status_title = match_title
				if sp_mix == "original" and extract_mix_type(cand_mix_title) is None:
					if not (isinstance(spotify_len, (int, float)) and 0 < spotify_len < _ORIGINAL_MIX_MAX_LEN):
						self._log(t("Blackreaper: Original Mix ({n} s) ist vermutlich schon die Langfassung").format(
							n=spotify_len if spotify_len else "?"))
						continue
					status_title = f"{match_title} (Original Mix)"

				if not remix_status_matches(spotify_title, status_title, "blackreaper"):
					self._log(t("Blackreaper: Remix-Identitaet passt nicht"))
					continue

				# Extended-Marker NUR in der Mix-Angabe des Kandidaten-Titels
				# (ohne Artist-Segmente) und des Spotify-Titels (utils.
				# extract_mix_type). Frueher lief eine Wortsuche (extended|full|
				# original|long) ueber den GANZEN Produkt-Titel: 'Long Ears -
				# Hardcore (Radio Edit)' galt als Extended, 'Original Mix' gegen
				# ein nacktes Spotify-Original als Upgrade, und ein Spotify-Titel
				# 'Recalibrate - Original Mix'/'So Long' als "bereits Extended"
				# (Audit 30.11.2026). Upgrade ist eine lange Mix-Art (Extended/
				# Club/...) oder der Original Mix gegen einen Radio Edit.
				# Hinweis: Eine echte Laengen-Verifikation (new_len > spotify_len)
				# wie bei beatport/hardtunes/bandcamp fehlt hier weiterhin; dafuer
				# muesste die Track-Laenge der Produktseite geparst werden.
				cand_mix = extract_mix_type(cand_mix_title)
				has_extended = (cand_mix in _LONG_MIX_TYPES or _is_full_version(cand_mix_title)
								or (sp_short and cand_mix == "original"))
				# Dieselbe lange Mix-Art mit zusaetzlichem 'Extended' ist laenger:
				# 'Club Mix' -> 'Extended Club Mix' (utils.same_version), sonst
				# galt der Spotify-Club-Mix als "bereits Extended".
				cand_longer = (cand_mix == sp_mix
								and "extended" in normalize(_mix_part(cand_mix_title)).split()
								and "extended" not in normalize(_mix_part(spotify_title)).split())
				spotify_is_extended = ((sp_mix in _LONG_MIX_TYPES and not cand_longer)
										or _is_full_version(spotify_title))

				if has_extended and not spotify_is_extended:
					# Andere Fassung (Sped Up, Nightcore, Slowed, ...): clean_base_title
					# streicht sie, remix_status_matches prueft sie nicht — sie
					# ersetzte sonst den Playlist-Eintrag (Gegenpruefung 01.12.2026).
					if not same_version(spotify_title, cand_mix_title, spotify_first=True):
						self._log(t("Blackreaper: Fassung passt nicht ({title})").format(title=repr(cand_mix_title)))
						continue
					self._log(t("Blackreaper Upgrade (Extended gefunden): {url}").format(url=url))
					return url

				if spotify_is_extended:
					self._log(t("Blackreaper: Spotify ist bereits Extended"))
					continue

				# Die Fassung steht bei Blackreaper in den Varianten ('WAV
				# (Extended Version)', 'WAV (Radio Edit)'), die Ueberschrift ist
				# nur 'Deadly Guns - Let You Go' — so fand der Shop praktisch nie
				# etwas (Echtlauf-Vergleich 01.12.2026). Zuerst das in die Seite
				# eingebettete JSON, sonst EIN Abruf von /products/<handle>.js —
				# erst hier, nach allen anderen Pruefungen. Nicht lesbar heisst
				# unvollstaendig (errored), nicht "keine Extended-Version".
				names = _embedded_variant_names(html)
				if names is None:
					names = self._fetch_variant_names(url)
				if names is None:
					self._log(t("Blackreaper: Varianten nicht lesbar"))
					self.errored = True
					continue
				variant, other_version = _long_variant(names, spotify_title, cand_mix_title)
				if variant:
					self._log(t("Blackreaper Upgrade (Variante {variant}): {url}").format(variant=variant, url=url))
					return url
				if other_version:
					self._log(t("Blackreaper: Fassung passt nicht ({title})").format(title=repr(cand_mix_title)))
					continue

				self._log(t("Blackreaper: Keine Extended-Version gefunden"))

			except Exception as e:
				if is_gone(e):
					# Produktseite geloescht, nur noch im Suchindex: endgueltig,
					# die Suche bleibt vollstaendig (kein errored, 13.10.2026).
					self._log(t("  -> Seite existiert nicht mehr (HTTP {status})").format(status=e.response.status_code))
					continue
				status = _http_status(e)
				if status in _BLOCK_STATUSES:
					# Zu viele Anfragen bzw. Sperre: nicht weiterhaemmern.
					# errored bleibt gesetzt — die Suche ist unvollstaendig, der
					# Track kommt nicht in die Skip-Liste und wird beim naechsten
					# Lauf erneut geprueft.
					if status == 429:
						self._log(
							t("Blackreaper: zu viele Anfragen (HTTP 429) – nicht mehr geprüfte Kandidaten: {n}").format(
								n=len(br_links) - pos - 1)
						)
					else:
						self._log(
							t("Blackreaper: Shop sperrt Anfragen (HTTP {status}) – nicht mehr geprüfte Kandidaten: {n}").format(
								status=status, n=len(br_links) - pos - 1)
						)
					self._note_block(f"HTTP {status}")
					break
				self._log(f"Blackreaper Error: {e}")
				traceback.print_exc()
				self.errored = True
				continue

		return None

	# ==============================
	# PRIVATE
	# ==============================

	def _fetch_variant_names(self, url: str) -> list[str] | None:
		"""Die Varianten ueber /products/<handle>.js (Shopify-Produkt-JSON);
		None, wenn nicht lesbar (kaputtes JSON, Bot-Seite, 404/410 — die
		Produktseite selbst gab es ja). Andere HTTP-Fehler und Netzfehler
		fliegen in den per-Link-try (429/403/430: Schluss fuer den Track)."""
		handle = _product_handle(url)
		if not handle:
			return None
		parsed = urlparse(url)
		js_url = f"{parsed.scheme}://{parsed.netloc}/products/{handle}.js"
		text = None
		if not BlackreaperSearch._needs_browser():
			r = requests.get(js_url, headers=HEADERS, timeout=20)
			if _is_challenge(r):
				self._note_challenge()
			else:
				try:
					r.raise_for_status()
				except requests.HTTPError as e:
					if is_gone(e):
						return None
					raise
				text = r.text
		if BlackreaperSearch._needs_browser():
			text = self._browser_fetch_text(js_url, url)
		if text is None:
			return None
		try:
			return _variant_names(json.loads(text))
		except ValueError:
			return None

	def _page_html(self, url: str, query: str = "") -> str:
		"""HTML einer Produktseite: ohne Browser, solange der Shop das
		zulaesst; nach einer Cloudflare-Pruefseite (_is_challenge) fuer den
		Rest des Laufs im Browser. HTTP-Fehler fliegen auf beiden Wegen als
		requests.HTTPError in den per-Link-try."""
		if not BlackreaperSearch._needs_browser():
			r = requests.get(url, headers=HEADERS, timeout=20)
			if not _is_challenge(r):
				r.raise_for_status()
				return r.text
			self._note_challenge()
		return self._browser_html(url, query)

	def _browser_html(self, url: str, query: str = "") -> str:
		"""Die Seite im Browser dieser Suche laden. Zeigt er zuerst die
		Pruefseite, loest sie sich in einem echten Browser von selbst auf und
		laedt die Seite nach - hoechstens CHALLENGE_WAIT_S Sekunden warten.
		Bleibt sie stehen, ist das die Sperre (HTTP 403 der Pruefseite)."""
		driver = self._open_browser()
		driver.get(url)
		for _ in range(self.CHALLENGE_WAIT_S):
			if not _looks_blocked(getattr(driver, "title", ""), query):
				break
			time.sleep(1)
		status = _page_status(driver)
		if status is not None and status >= 400:
			raise _browser_http_error(status, url)
		html = getattr(driver, "page_source", "")
		return html if isinstance(html, str) else ""

	def _browser_fetch_text(self, js_url: str, page_url: str) -> str | None:
		"""Text von js_url per fetch aus der im Browser geladenen Seite
		(gleiche Herkunft); None bei 404/410. Andere HTTP-Fehler als
		requests.HTTPError, ein gescheiterter Abruf als ConnectionError."""
		driver = self._open_browser()
		# fetch braucht eine Seite derselben Herkunft. Im Browser-Betrieb ist
		# die Produktseite schon geladen; kam die Pruefseite erst bei der .js
		# (Produktseite noch ohne Browser), wird sie jetzt geladen.
		current = getattr(driver, "current_url", "")
		if urlparse(current if isinstance(current, str) else "").netloc != urlparse(js_url).netloc:
			self._browser_html(page_url)
		driver.set_script_timeout(20)
		answer = driver.execute_async_script(_FETCH_TEXT_JS, js_url)
		if not isinstance(answer, dict) or answer.get("error"):
			reason = answer.get("error") if isinstance(answer, dict) else answer
			raise requests.ConnectionError(f"fetch {js_url}: {reason}")
		status = answer.get("status")
		if status in (404, 410):
			return None
		if isinstance(status, int) and not isinstance(status, bool) and status >= 400:
			raise _browser_http_error(status, js_url)
		text = answer.get("text")
		return text if isinstance(text, str) else None

	def _judge_ep(self, ep, url: str, spotify_title: str, sp_mix, sp_short: bool,
				  spotify_len=None) -> str | None:
		"""Urteil ueber ein EP-Produkt, dessen Varianten den Track nennen
		(_ep_track_variants, BR-01): die URL bei einem gesicherten Fund, sonst
		None (mit Grund im Log).

		Gesichert heisst erkennbar laenger: das Produkt fuehrt vom Track auch
		eine Kurzfassung (Radio Edit), oder der Spotify-Titel ist selbst eine.
		'Yoshiko - Atonement' hat nur Extended-Varianten — ob Spotify 'Rush'
		(209 s) nicht schon die lange Fassung ist, laesst sich ohne Laenge
		nicht sagen (Gegenpruefung 04.12.2026).

		Ein kurzer 'Original Mix'/'Main Mix' gilt wie auf dem Titelpfad als
		Original des Tracks (QU-02, _ORIGINAL_MIX_MAX_LEN); die Absicherung
		ueber die Kurzfassung im Produkt bleibt."""
		compare_title, variant, other_version, has_short = ep
		if sp_mix in _LONG_MIX_TYPES or _is_full_version(spotify_title):
			self._log(t("Blackreaper: Spotify ist bereits Extended"))
			return None
		# Eine Zahl im EP-Namen ('Made For War 2026') sperrt wie an der
		# Ueberschrift einer Single (04.12.2026).
		if not numeric_tokens_match(clean_base_title(_amp(spotify_title)), clean_base_title(_amp(compare_title))):
			self._log(t("Blackreaper: Titel passt nicht ({title})").format(title=repr(compare_title)))
			return None
		status_title = compare_title
		if sp_mix == "original":
			if not (isinstance(spotify_len, (int, float)) and 0 < spotify_len < _ORIGINAL_MIX_MAX_LEN):
				self._log(t("Blackreaper: Original Mix ({n} s) ist vermutlich schon die Langfassung").format(
					n=spotify_len if spotify_len else "?"))
				return None
			status_title = f"{compare_title} (Original Mix)"
		if not remix_status_matches(spotify_title, status_title, "blackreaper"):
			self._log(t("Blackreaper: Remix-Identitaet passt nicht"))
			return None
		if variant and (has_short or sp_short):
			self._log(t("Blackreaper Upgrade (EP, Variante {variant}): {url}").format(variant=variant, url=url))
			return url
		if variant:
			self._log(t("Blackreaper: EP ohne Kurzfassung des Tracks – Extended-Variante nicht gesichert ({variant})").format(
				variant=variant))
			return None
		if other_version:
			self._log(t("Blackreaper: Fassung passt nicht ({title})").format(title=repr(compare_title)))
			return None
		self._log(t("Blackreaper: Keine Extended-Version gefunden"))
		return None

	def _candidates(self, links, spotify_title: str, src_artists=()) -> list[str]:
		"""Die Suchtreffer, deren Produktseite abgerufen wird.

		Die Shop-Suche liefert zu jeder Anfrage Dutzende Produkte, auch Hosen,
		Shirts und fremde Tracks (Lauf-Log 30.11.2026: 24 Links fuer
		"sin:port recalibrate", keiner passte). Frueher wurde JEDE dieser
		Seiten abgerufen — 24 Abrufe in 8 Sekunden, 22x HTTP 429, die Suche
		galt als unvollstaendig und der Track kam nie in die Skip-Liste.
		Jetzt wird nur abgerufen, wessen Handle ein aussagekraeftiges Wort des
		Titels enthaelt (oder bei Titelwoertern ab 5 Zeichen eine Schreibung
		davon, die um etwa einen Buchstaben abweicht; bei 5-6 Zeichen nur ein
		fehlender oder zusaetzlicher Buchstabe); im Zweifel wird abgerufen (_title_words,
		_handle_may_match). Der Vorfilter sortiert nur aus — gematcht wird
		weiterhin am Produkt-Titel der Seite. Dasselbe Produkt (gleicher
		Handle, andere _pos/_sid-Parameter) nur einmal.

		Dazu, NACH den Titeltreffern, moegliche EPs (_maybe_ep_link): ein EP
		heisst nach dem EP, nicht nach dem Track ('dimitri-k-made-for-war'
		fuer 'Push The Limit'), der Track steht nur in den Varianten (Audit
		04.12.2026, BR-01). Erkannt am 'variant=' im Link (BR-01b);
		hoechstens _EP_MAX_CANDIDATES, zuerst Handles, die mit einem
		Quell-Artist beginnen, dann nach Suchplatz. Der Rest wird mit Logzeile
		uebersprungen, ohne errored: eine feste Grenze ist kein Netzfehler.
		Ihre Handles merkt sich self._ep_handles."""
		need = _title_words(spotify_title)
		artist_words = [w for artist in src_artists for w in _link_words(artist)]
		artist_keys = [_artist_key(artist) for artist in src_artists]
		seen: set[str] = set()
		out: list[str] = []
		eps: list[tuple[int, int, str, str]] = []
		self._ep_handles = set()
		skipped = 0
		for url in links:
			handle = _product_handle(url)
			key = handle or url
			if key in seen:
				continue
			seen.add(key)
			if need and not _handle_may_match(handle, need, artist_words, artist_keys):
				if _maybe_ep_link(url, handle):
					words = re.findall(r"[a-z0-9]+", normalize(handle))
					no_artist = int(_strip_artist_prefix(words, artist_keys) == words)
					pos = _search_pos(url)
					eps.append((no_artist, pos if pos is not None else 10 ** 9, url, handle))
					continue
				skipped += 1
				continue
			out.append(url)
		eps.sort(key=lambda item: item[:3])
		over = eps[_EP_MAX_CANDIDATES:]
		eps = eps[:_EP_MAX_CANDIDATES]
		self._ep_handles = {handle for _a, _p, _url, handle in eps}
		if skipped:
			self._log(t("Blackreaper: {n} Suchtreffer ohne den Titel im Link übersprungen").format(n=skipped))
		if eps:
			self._log(t("Blackreaper: {n} Suchtreffer mit passender Variante ohne den Titel im Link als mögliche EP geprüft").format(
				n=len(eps)))
		if over:
			self._log(t("Blackreaper: {n} mögliche EPs über der Obergrenze ({max}) nicht geprüft").format(
				n=len(over), max=_EP_MAX_CANDIDATES))
		return out + [url for _a, _p, url, _handle in eps]

	def _search(self, spotify_artist: str, base_title: str) -> list[str]:
		query = f"{spotify_artist} {base_title}"
		url = f"https://blackreaper.nl/search?q={requests.utils.quote(query)}"
		self._log(f"BLACKREAPER SEARCH: {url}")

		try:
			driver = self._open_browser()
			driver.get(url)
			time.sleep(3)

			# Drossel-/Fehlerseite der Suche (Selenium kennt keinen Status):
			# sie hat keine /products/-Links und galt als "keine Treffer" — der
			# Track kam still in die Skip-Liste (Audit 30.11.2026). 404/410
			# heisst "gibt es nicht", kein Fehler.
			status = _page_status(driver)
			if status is not None and status >= 400 and status not in (404, 410):
				self._log(t("Blackreaper: Suchseite meldet HTTP {status}").format(status=status))
				self.errored = True
				if status in _BLOCK_STATUSES:
					self._note_block(f"HTTP {status}")
				return []

			links = set()
			for a in driver.find_elements(By.TAG_NAME, "a"):
				href = a.get_attribute("href")
				if href and "/products/" in href:
					links.add(href)

			page_title = getattr(driver, "title", "")
			if not links and _looks_blocked(page_title, query):
				self._log(t("Blackreaper: Suchseite ist eine Bot-Abfrage ({title})").format(title=repr(page_title)))
				self._note_block(t("Bot-Abfrage"))
				return []
			if not links and not _search_page_recognized(page_title, query):
				self._log(t("Blackreaper: Suchseite ohne Treffer und ohne Leer-Hinweis ({title}), Suche unvollständig").format(
					title=repr(page_title if isinstance(page_title, str) else "")))
				self.errored = True
				return []

			# In der Rang-Reihenfolge des Shops ('_pos'), ohne Platz danach, bei
			# Gleichstand nach Adresse: frueher die zufaellige Reihenfolge der
			# Menge — welches Produkt zuerst abgerufen wurde, war Zufall
			# (Mitschnitt 04.12.2026: 'yoshiko-hurt' mit _pos=1 an 14. Stelle).
			ranked = sorted(links, key=_rank_key)
			self._log(f"BLACKREAPER FOUND LINKS: {len(ranked)}")
			for l in ranked:
				self._log(f"   {l}")

			return ranked

		except Exception as e:
			self._log(f"Blackreaper Selenium Error: {e}")
			self.errored = True
			return []
		finally:
			# Braucht der Lauf den Browser auch fuer die Produktseiten
			# (Cloudflare-Pruefseite), bleibt er fuer sie offen - find_upgrade
			# schliesst ihn. Sonst wie bisher sofort zu (Slot frei).
			if not BlackreaperSearch._needs_browser():
				self._close_browser()
