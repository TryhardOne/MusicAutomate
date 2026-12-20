"""
Gemeinsame Hilfsfunktionen und Konstanten für alle Such-Module.
"""

import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from collections import Counter
from threading import Thread
from urllib.parse import urlparse
import requests
from rapidfuzz import fuzz
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service

from musicautomate.core.config import Config, resolve_executable_path
from musicautomate.core.i18n import t


def is_gone(exc: BaseException) -> bool:
	"""True bei HTTP 404/410: die Seite existiert nicht (mehr).

	Das ist ein endgueltiges "kein Treffer" — Suchindizes (DuckDuckGo,
	Shop-Suchen) listen geloeschte Seiten noch wochenlang — und KEIN
	transienter Netz-/Server-Fehler (Timeout, 403, 429, 5xx). Nur Letzterer
	darf errored setzen: der ExtendedFinder schreibt einen errored-Track
	nicht in die Skip-Liste und schickt ihn jeden Lauf erneut als
	"Unvollstaendig" durch alle Shops (SMAC-U - Cloud 9 / hypeddit.com/cczjz9,
	13.10.2026).

	Achtung: response per `is None` pruefen, nicht per Truthiness — eine
	requests.Response mit 4xx-Status ist falsy.
	"""
	resp = getattr(exc, "response", None)
	if not isinstance(exc, requests.HTTPError) or resp is None:
		return False
	return getattr(resp, "status_code", None) in (404, 410)


# ==============================
# Websuche (Bibliothek ddgs) — gemeinsam fuer Hypeddit und Bandcamp
# ==============================
# Bekannte Grenze: Die Websuche steht in diesem Netz auf EINER Suchmaschine
# (Messung 04.12.2026: DuckDuckGo 202-Pruefseite, Brave 429, Mojeek/Startpage
# Captcha, Lexika leer; Treffer nur von Yahoo). Sperrt auch sie, endet jede
# Suche unvollstaendig (Log + Kachel, kein falscher Fund, keine vergiftete
# Skip-Liste) — daran aendern die Versuche nichts.

# Versuche je Anfrage, jeder mit frischem DDGS(): ddgs waehlt je Client eine
# ZUFAELLIGE Browser-Kennung; mit Handy-/Safari-Kennung liefert Yahoo eine
# Seitenform, die der Auswerter der Bibliothek nicht liest ("No results
# found." trotz Treffern). Messung 04.12.2026: Ausfall je Versuch 45 % (15 von
# 33) -> nach 2 Versuchen 20 %, nach 3 rund 9 %, nach 4 rund 4 %, nach 5 rund
# 2 %; jeder weitere Versuch kostet eine Pause und eine Anfrage an jede
# Suchmaschine (Audit 04.12.2026, WS-01).
WEB_SEARCH_TRIES = 4
# Ruhe, wenn die Websuche ganz ausfaellt (morgens am 04.12.2026 meldete JEDE
# Suche "No results found."): Im Normalbetrieb schoepft eine Suche mit rund
# 4 % alle Versuche aus, drei in Folge mit rund 0,006 % (auch bei 60 % Ausfall
# je Versuch erst 0,2 %). Danach ruht die Websuche so lange, wie Beatport nach
# 429/5xx ruht (beatport_auth.AUTH_RETRY_PAUSE), statt jeden Track vier Mal
# anzufragen; danach prueft EIN Versuch.
WEB_SEARCH_REST_AFTER = 3
WEB_SEARCH_REST_S = 300

# Lexikon-Engines in ddgs (Wikipedia, Grokipedia) laufen immer zuerst und
# liefern fast immer einen Artikel — auch wenn alle Web-Suchmaschinen
# gedrosselt sind. Nur Lexikon-Treffer sind darum keine Antwort (Audit
# 30.11.2026, hypeddit.py:194; seit WS-01 auch fuer Bandcamp).
_LEXIKON_HOSTS = ("wikipedia.org", "grokipedia.com")


def _is_lexikon_url(url: str) -> bool:
	host = urlparse(url or "").netloc.lower()
	return any(host == h or host.endswith("." + h) for h in _LEXIKON_HOSTS)


class WebSearchUnanswered(Exception):
	"""Die Websuche hat nicht geantwortet (alle Versuche leer/fehlerhaft, Ruhe
	oder Stop). Nie gleichbedeutend mit "keine Treffer": der Aufrufer setzt
	errored."""


# Prozessweiter Zustand (der Finder sucht in mehreren Threads; Hypeddit und
# Bandcamp teilen ihn, es ist dieselbe Websuche).
_WEB_SEARCH_LOCK = threading.Lock()
_web_search_misses = 0            # ausgeschoepfte Suchen in Folge
_web_search_rest_until = None     # Ende der Ruhe; None = keine Ruhe seit der letzten Antwort
_web_search_probing = False       # Pruefversuch nach der Ruhe laeuft


def _web_search_now() -> float:
	"""Zeitquelle der Ruhe (in Tests ersetzbar)."""
	return time.monotonic()


def reset_web_search_state() -> None:
	"""Zaehler und Ruhe zuruecksetzen (tests/conftest.py vor jedem Test)."""
	global _web_search_misses, _web_search_rest_until, _web_search_probing
	with _WEB_SEARCH_LOCK:
		_web_search_misses = 0
		_web_search_rest_until = None
		_web_search_probing = False


def _web_search_resting_msg() -> str | None:
	"""Text, wenn die Websuche gerade ruht (Aufrufer haelt die Sperre)."""
	if _web_search_rest_until is None:
		return None
	left = _web_search_rest_until - _web_search_now()
	if left > 0:
		return t("Websuche ruht noch {sec} s, Suche unvollständig").format(sec=int(left + 0.999))
	if _web_search_probing:
		return t("Websuche ruht, Prüfsuche läuft, Suche unvollständig")
	return None


def _web_search_admit() -> tuple[int, bool]:
	"""(erlaubte Versuche, Pruefversuch?); wirft WebSearchUnanswered waehrend der Ruhe."""
	global _web_search_probing
	with _WEB_SEARCH_LOCK:
		msg = _web_search_resting_msg()
		if msg:
			raise WebSearchUnanswered(msg)
		if _web_search_rest_until is not None:
			_web_search_probing = True
			return 1, True
		return WEB_SEARCH_TRIES, False


def _web_search_finish(delivered: bool, probe: bool) -> str | None:
	"""Zaehler/Ruhe nach einer vollstaendig durchgelaufenen Suche nachfuehren;
	gibt die Logzeile fuer Beginn/Ende einer Ruhe zurueck (geloggt wird
	ausserhalb der Sperre)."""
	global _web_search_misses, _web_search_rest_until, _web_search_probing
	with _WEB_SEARCH_LOCK:
		if probe:
			_web_search_probing = False
		if delivered:
			ended = _web_search_rest_until is not None
			_web_search_misses = 0
			_web_search_rest_until = None
			return t("Websuche antwortet wieder, Ruhe beendet") if ended else None
		_web_search_misses += 1
		now = _web_search_now()
		resting = _web_search_rest_until is not None and (now < _web_search_rest_until or _web_search_probing)
		if probe or (_web_search_misses >= WEB_SEARCH_REST_AFTER and not resting):
			_web_search_rest_until = now + WEB_SEARCH_REST_S
			return t("Websuche: {n} Suchen in Folge ohne Antwort, Websuche ruht {sec} s").format(
				n=_web_search_misses, sec=WEB_SEARCH_REST_S)
		return None


def web_search(query: str, ddgs_cls, *, max_results: int = 30, log=None, sleep=None) -> list[dict]:
	"""Websuche ueber ddgs mit bis zu WEB_SEARCH_TRIES Versuchen (WS-01).

	Jeder Versuch: die bisherige Pause (random.uniform(1.0, 2.0)), dann ein
	FRISCHES ddgs_cls() (neue Zufallskennung) und ddgs.text(query,
	max_results=...). Er liefert, wenn mindestens ein Treffer keine
	Lexikon-Adresse ist — dann sofort zurueck mit allen Treffern. Ausnahme,
	leere Liste oder nur Lexikon-Treffer: naechster Versuch. Nach dem letzten,
	waehrend der Ruhe (WEB_SEARCH_REST_AFTER ausgeschoepfte Suchen in Folge ->
	WEB_SEARCH_REST_S Sekunden ohne Anfrage, danach ein Pruefversuch) und nach
	einem Stop des Laufs (_STOP_WAITING) wirft sie WebSearchUnanswered — nie
	eine leere Liste.

	ddgs_cls und sleep reicht der Aufrufer herein, damit die Testnaehte
	(hypeddit.DDGS, bandcamp.DDGS, time.sleep) weiter greifen.
	Bekannte Grenze: siehe Kopf dieses Abschnitts (eine Suchmaschine).
	"""
	global _web_search_probing
	log = log or (lambda _: None)
	sleep = sleep or time.sleep
	tries, probe = _web_search_admit()
	reason = ""
	delivered = None
	finished = False
	try:
		for attempt in range(1, tries + 1):
			if attempt > 1:
				# Stop des Laufs oder inzwischen begonnene Ruhe: keine weiteren
				# Versuche (keine ausgeschoepfte Suche, zaehlt nicht).
				if _STOP_WAITING.is_set():
					raise WebSearchUnanswered(t("Abgebrochen."))
				with _WEB_SEARCH_LOCK:
					msg = None if probe else _web_search_resting_msg()
				if msg:
					raise WebSearchUnanswered(msg)
			sleep(random.uniform(1.0, 2.0))
			try:
				with ddgs_cls() as ddgs:
					results = ddgs.text(query, max_results=max_results)
			except Exception as e:
				reason = str(e) or type(e).__name__
			else:
				results = list(results or [])
				if not results:
					reason = t("keine Treffer")
				elif all(_is_lexikon_url(r.get("href") or r.get("url") or "") for r in results):
					reason = t("nur Lexikon-Treffer (Web-Suchmaschinen gedrosselt?)")
				else:
					delivered = results
					break
			log(t("Websuche: Versuch {i} von {n} ohne Ergebnis ({reason})").format(
				i=attempt, n=tries, reason=reason))
		finished = True
	finally:
		if finished:
			line = _web_search_finish(delivered is not None, probe)
			if line:
				log(line)
		elif probe:
			# Pruefversuch ohne Ergebnis abgebrochen: die naechste Suche prueft.
			with _WEB_SEARCH_LOCK:
				_web_search_probing = False
	if delivered is None:
		raise WebSearchUnanswered(reason)
	return delivered

# Typische Firefox-Installationsorte unter Windows. Werden nur fuer die
# Praeflug-Pruefung in make_firefox_driver verwendet — der eigentliche
# Browser-Start macht weiter Selenium.
_FIREFOX_CANDIDATES = (
	r"C:\Program Files\Mozilla Firefox\firefox.exe",
	r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
)


def _get_geckodriver_path() -> str | None:
	"""Loest den geckodriver-Pfad ueber Config + Auto-Detection auf.

	Returns None wenn nichts gefunden wurde — der Aufrufer entscheidet dann,
	ob er Selenium Manager (Selenium 4.6+) den Treiber selber ziehen laesst.
	Bei jedem Driver-Start neu aufgerufen, damit Settings-Aenderungen
	sofort wirken (kein Restart noetig).
	"""
	path = resolve_executable_path("geckodriver_path")
	if path and os.path.isfile(path):
		return path
	return None


def _firefox_is_installed() -> bool:
	"""Prueft ob Firefox unter Windows verfuegbar ist (PATH oder typische
	Installationsorte). Selenium Manager kann geckodriver selber ziehen,
	aber Firefox muss vom User installiert sein."""
	if shutil.which("firefox"):
		return True
	return any(os.path.isfile(p) for p in _FIREFOX_CANDIDATES)

# Windows: subprocess ohne sichtbares CMD-Fenster starten.
# Unter pythonw.exe wuerden sonst alle Subprocess-Aufrufe (geckodriver,
# taskkill etc.) kurz ein cmd-Fenster aufflackern lassen.
_SUBPROCESS_KWARGS: dict = {}
if sys.platform == "win32":
	_si = subprocess.STARTUPINFO()
	_si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
	_SUBPROCESS_KWARGS["startupinfo"] = _si
	_SUBPROCESS_KWARGS["creationflags"] = subprocess.CREATE_NO_WINDOW

# ==============================
# KONSTANTEN
# ==============================

HEADERS = {"User-Agent": "Mozilla/5.0"}

MIN_EXTRA_SECONDS = 10

# Obergrenze fuer einen laengeren Kandidaten: hoechstens das 2,5-fache der
# Quelle oder 10 Minuten mehr (das Groessere). Ein gleichnamiger
# 60-Minuten-Track (Compilation, Continuous Mix, DJ-Set) ist kein Extended
# Mix (Audit 30.11.2026, damals nur im Spotify-Schritt; seit dem Audit
# 04.12.2026, QU-05, als EINE Regel fuer alle Shops hier).
MAX_LEN_FACTOR = 2.5
MAX_EXTRA_SECONDS = 600


def exceeds_max_len(spotify_len, cand_len):
	"""True, wenn ein laengerer Kandidat ZU lang ist, um noch eine Fassung
	desselben Tracks zu sein (DJ-Mix, Album-Stream, Compilation).

	Kandidat ohne bekannte Laenge: False — dazu gibt es keine Aussage; ob ein
	Fund ohne Laenge zaehlt, entscheidet der Aufrufer. Eine fehlende
	Quelllaenge zaehlt als 0 (dann gilt der Zuschlag allein).
	"""
	if not cand_len:
		return False
	src = spotify_len or 0
	return cand_len > max(MAX_LEN_FACTOR * src, src + MAX_EXTRA_SECONDS)

REMIX_KEYS = ["remix", "bootleg", "rework", "vip", "flip"]

BAD_PARTS = [
	"radio edit", "edit", "short", "cut", "radio", "single",
	"sped up", "speed up", "speedup",
	"slowed", "slowed down",
	"nightcore", "8d",
	"bass boosted", "bassboost",
	"reverb", "reverbed",
	"pitched", "pitch",
	"tiktok", "tik tok",
	"ultraslowed", "ultra slowed",
	"chipmunk",
	"free download", "free dl",
	# Upload-Kuerzel ohne Aussage ueber Titel oder Fassung ('Fire (HQ)'):
	# seit dem Wort-fuer-Wort-Titelvergleich (kern3 C3) waere es sonst ein
	# zusaetzliches Titelwort — 72 von 75 SoundCloud-Faellen in der
	# Vergleichstabelle (01.12.2026). Wie alle BAD_PARTS nur in Klammern und
	# Zusatz-Segmenten gestrichen, nie im Haupttitel. Das gilt nur fuer den
	# Basistitel: steht 'HQ' neben einem Fassungswort ('(HQ Edit)'), bleibt das
	# fuer same_version eine eigene Fassung und ersetzt weder das Original
	# noch '(Edit)' (fail-closed).
	"hq", "high quality",
]

MIX_WORDS = [
	"original mix", "extended mix", "club mix", "original", "extended",
	"radio edit", "short", "cut", "single",
	"version", "floorfiller mix",
	"dj friendly", "dj edit",
	# 'Spotify Edit' ist die Streaming-Kurzfassung wie ein Radio Edit, nur als
	# GANZE Angabe: 'Spotify Singles'/'Live at Spotify' bleiben eigene
	# Fassungen (Audit 04.12.2026, KT-04/BP-01/BC-03).
	"spotify edit",
	# 'dj mix' bewusst NICHT: die gemixte Compilation-Fassung ist eine andere
	# Fassung, kein Mix-Wort (Audit 30.11.2026, utils.py:847).
]

VERSION_KEYWORDS = [
	"sped up", "speed up", "speedup",
	"slowed", "slowed down",
	"nightcore", "8d",
	"bass boosted", "bassboost",
	"reverb", "reverbed",
	"pitched", "pitch",
	"tiktok", "tik tok",
	"ultraslowed", "ultra slowed",
	"chipmunk",
]

TRANSLIT_MAP = {
	"ø": "o", "Ø": "o",
	"æ": "ae", "Æ": "ae",
	"œ": "oe", "Œ": "oe",
	"ß": "ss",
	"ł": "l", "Ł": "l",
	"đ": "d", "Đ": "d",
	"ð": "d", "Ð": "d",
	"þ": "th", "Þ": "th",
	# Tuerkisches 'ı' (ohne Punkt): 'Sıla' = 'Sila' (Audit 30.11.2026, kern2 B9).
	"ı": "i",
	# Russisches 'ё' wird oft 'е' geschrieben: 'Ёлка' = 'Елка'.
	"ё": "е",
}


# ==============================
# SELENIUM OPTIONS (geteilt)
# ==============================

def make_selenium_options() -> Options:
	"""Erstellt headless Firefox-Optionen für alle Selenium-basierten Module.

	WICHTIG: Das ist Firefox, NICHT Chrome. Das Headless-Flag heisst
	`--headless` — Chromes `--headless=new` versteht Firefox nicht, der
	Browser startet dann SICHTBAR. Oeffnet sich parallel ein zweites
	Firefox-Fenster (z.B. der Zotify-OAuth-Erstlogin der Download-Page), kann
	das den von geckodriver gesteuerten Prozess reissen ->
	"Process unexpectedly closed with status 0". Die frueheren Chrome-Flags
	(--no-sandbox / --disable-gpu / --disable-dev-shm-usage / --window-size /
	--log-level) ignoriert Firefox und sind daher entfernt.
	"""
	opts = Options()
	opts.add_argument("--headless")
	return opts


def _configured_max_drivers(default: int = 4) -> int:
    """Liest die konfigurierte Obergrenze gleichzeitiger Browser (Settings-Key
    finder_max_browsers). Faellt bei jedem Fehler auf default zurueck und
    begrenzt hart auf 1..16 — robust genug fuer den Aufruf zur Import-Zeit."""
    try:
        return max(1, min(16, int(Config().get("finder_max_browsers", default) or default)))
    except Exception:
        return default


# Beim Import mit dem Config-Wert initialisiert und bei jedem Finder-Lauf ueber
# reset_selenium_slots() frisch nachgezogen.
_DRIVER_MAX_CONCURRENT = _configured_max_drivers()
# BoundedSemaphore statt Semaphore: ein versehentliches Ueber-Release (Bug)
# wirft dann ValueError, statt das Limit still hochzuzaehlen und mehr Firefox-
# Instanzen als konfiguriert zuzulassen. Die except-ValueError-Guards in
# safe_quit_driver/kill_all_active_drivers fangen das ab.
_DRIVER_SEMAPHORE = threading.BoundedSemaphore(_DRIVER_MAX_CONCURRENT)  # max. gleichzeitige Firefox-Instanzen

# Registry aller aktiven Driver -- fuer Not-Kill bei Stop/Timeout.
# Inhalt: {driver: pid_or_None}
_ACTIVE_DRIVERS: dict = {}
_ACTIVE_DRIVERS_LOCK = threading.Lock()

# --- Firefox-Update-Robustheit ----------------------------------------------
# Beim Start einer Selenium-Firefox-Instanz kann Firefox ein anstehendes
# Update anwenden. Dann laeuft Firefox' eigener Updater (updater.exe /
# maintenanceservice.exe) und der vom geckodriver gesteuerte Browser stirbt
# ("Process unexpectedly closed with status 0", "Failed to decode response
# from marionette" u.ae.). Statt den Track als Fehler abzubrechen, warten wir
# das Update ab und versuchen den Driver-Start erneut -- aber NUR, wenn ein
# Update einwandfrei erkannt wird (Firefox' Updater-Prozess laeuft).
_FF_UPDATE_PROC_NAMES = ("updater.exe", "maintenanceservice.exe")
_FF_UPDATE_MAX_WAIT = 180   # max. Sekunden auf ein laufendes Update warten
_FF_UPDATE_POLL = 3         # Poll-Intervall in Sekunden
_FF_UPDATE_RETRIES = 5      # Driver-Start-Versuche nach erkanntem Update

# Gesetzt, wenn der laufende Finder gestoppt wird -> bricht ein Warten auf
# ein Firefox-Update sofort ab (sonst haengt Stop bis Update-Ende/Timeout).
_STOP_WAITING = threading.Event()


class DriverStartCancelled(RuntimeError):
	"""make_firefox_driver nach Stop (cancel_pending_waits): kein Driver."""


def cancel_pending_waits() -> None:
	"""Bricht ein laufendes Warten auf ein Firefox-Update ab (Stop-Pfad)."""
	_STOP_WAITING.set()


def _firefox_dirs() -> list[str]:
	"""Installationsverzeichnis(se) von Firefox -- fuer die Pfad-Verifikation des
	Updater-Prozesses (kein fremder 'updater.exe' soll als Firefox-Update gelten)."""
	dirs = []
	exe = shutil.which("firefox")
	if exe:
		dirs.append(os.path.dirname(exe))
	for p in _FIREFOX_CANDIDATES:
		if os.path.isfile(p):
			dirs.append(os.path.dirname(p))
	seen, out = set(), []
	for d in dirs:
		key = os.path.normcase(os.path.normpath(d))
		if key not in seen:
			seen.add(key)
			out.append(d)
	return out


def _firefox_update_in_progress() -> bool:
	"""True, wenn GERADE ein Firefox-Update angewendet wird.

	"Einwandfreie" Erkennung ueber Firefox' eigenen Updater-Prozess:
	- maintenanceservice.exe: eindeutig Mozilla -> Name genuegt (laeuft als
	  SYSTEM, ExecutablePath teils nicht lesbar).
	- updater.exe: generischer Name -> nur werten, wenn die Executable
	  nachweislich zu Mozilla/Firefox gehoert (Pfad im Firefox-Verzeichnis oder
	  "mozilla" im Pfad). So gilt kein fremder Updater als Firefox-Update.

	Nur Windows; sonst immer False (der Mechanismus ist Windows-spezifisch).
	"""
	if sys.platform != "win32":
		return False
	ff_dirs = [os.path.normcase(os.path.normpath(d)) for d in _firefox_dirs()]
	ps_cmd = (
		"Get-CimInstance Win32_Process | Where-Object "
		"{ $_.Name -eq 'updater.exe' -or $_.Name -eq 'maintenanceservice.exe' } | "
		"ForEach-Object { $_.Name + '|' + $_.ExecutablePath }"
	)
	try:
		res = subprocess.run(
			["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
			capture_output=True, text=True, timeout=10, **_SUBPROCESS_KWARGS,
		)
	except Exception:
		return False
	for line in (res.stdout or "").splitlines():
		line = line.strip()
		if not line or "|" not in line:
			continue
		name, _, path = line.partition("|")
		name = name.strip().lower()
		path = path.strip()
		if name == "maintenanceservice.exe":
			return True
		if name == "updater.exe" and path:
			parent = os.path.normcase(os.path.normpath(os.path.dirname(path)))
			if "mozilla" in path.lower() or any(
				parent == d or parent.startswith(d + os.sep) for d in ff_dirs
			):
				return True
	return False


def _wait_out_firefox_update(log) -> bool:
	"""Wartet, solange ein Firefox-Update laeuft (max _FF_UPDATE_MAX_WAIT s).

	Returns True, wenn anfangs ein Update lief (der Aufrufer sollte den
	Driver-Start dann erneut versuchen). False, wenn gar kein Update erkennbar
	war -- dann ist die urspruengliche Exception KEIN Update-Problem und muss
	durchgereicht werden.
	"""
	if not _firefox_update_in_progress():
		return False
	log(t("Firefox-Update erkannt - warte auf Abschluss statt abzubrechen ..."))
	waited = 0
	while waited < _FF_UPDATE_MAX_WAIT:
		# Abbrechbar durch Stop: wait() liefert True, sobald das Flag gesetzt ist.
		if _STOP_WAITING.wait(timeout=_FF_UPDATE_POLL):
			log(t("Warten auf Firefox-Update abgebrochen (Stop)."))
			return True
		waited += _FF_UPDATE_POLL
		if not _firefox_update_in_progress():
			log(t("Firefox-Update abgeschlossen (~{s}s) - starte Browser erneut.").format(s=waited))
			# Kurzer Nachlauf: nach dem Updater-Exit braucht die neue Binary einen
			# Moment, bis sie sauber startbar ist.
			_STOP_WAITING.wait(timeout=2)
			return True
	log(t("Firefox-Update laeuft nach {s}s noch - letzter Versuch.").format(s=_FF_UPDATE_MAX_WAIT))
	return True


def _default_driver_log():
	"""Fallback-Log-Callback, wenn der Aufrufer keinen uebergibt: schreibt ueber
	den zentralen AppLogger als 'Finder' (der aktuelle Nutzungs-Kontext der
	Selenium-Shops). No-Op, falls der Logger nicht verfuegbar ist (z.B. Tests)."""
	try:
		from musicautomate.core.logger import AppLogger
		return AppLogger().make_callback("Finder")
	except Exception:
		return lambda _msg: None


def _build_firefox_driver(options: Options) -> webdriver.Firefox:
	"""Baut Service + Firefox-WebDriver (ohne Semaphore-/Registry-Handling).
	Wird pro Startversuch frisch aufgerufen -- ein toter Service aus einem
	fehlgeschlagenen Versuch darf nicht wiederverwendet werden."""
	geckodriver_path = _get_geckodriver_path()
	service_kwargs: dict = {"log_output": subprocess.DEVNULL}
	if sys.platform == "win32":
		service_kwargs["creation_flags"] = subprocess.CREATE_NO_WINDOW
	try:
		# executable_path=None ist seit Selenium 4.10 erlaubt -> Selenium Manager
		# zieht geckodriver passend zur Firefox-Version.
		if geckodriver_path:
			service = Service(geckodriver_path, **service_kwargs)
		else:
			service = Service(**service_kwargs)
	except TypeError:
		# Fallback fuer aeltere Selenium-Versionen ohne creation_flags/log_output
		service = Service(geckodriver_path) if geckodriver_path else Service()
		if sys.platform == "win32":
			try:
				service.creation_flags = subprocess.CREATE_NO_WINDOW
			except Exception:
				pass
	return webdriver.Firefox(service=service, options=options)


def make_firefox_driver(options: Options = None, timeout: int = 120, log=None) -> webdriver.Firefox:
	"""Erstellt Firefox-WebDriver. Blockiert bis ein Slot frei ist
	(max _DRIVER_MAX_CONCURRENT gleichzeitig).

	Hinweis: Der Acquire-Timeout ist bewusst grosszuegig (120s), weil bei mehr
	Findern als Browser-Slots (Default 8 Worker vs. 4 Slots) sonst ein Worker
	beim Warten auf einen Slot mit TimeoutError abbrechen koennte — der Track
	wuerde als (transienter) Fehler gewertet. Auf Stop werden Slots ohnehin
	sofort freigegeben (kill_all_active_drivers), das Warten endet also fix.

	Geckodriver-Pfad-Aufloesung:
	  1. Konfigurierter/auto-detektierter Pfad aus _get_geckodriver_path().
	  2. Wenn None: Service() ohne Pfad -> Selenium Manager (Selenium 4.6+)
		 zieht geckodriver passend zur installierten Firefox-Version.

	Firefox-Update-Robustheit: Stirbt der Browserstart, weil Firefox gerade ein
	Update anwendet, wird NICHT abgebrochen. make_firefox_driver erkennt das
	laufende Update (Firefox-Updater-Prozess), wartet es ab und startet danach
	erneut. Ist KEIN Update erkennbar, wird die urspruengliche Exception wie
	bisher durchgereicht (echter Fehler). Bei Stop bricht das Warten sofort ab.

	Praeflug-Check: Wenn Firefox nicht gefunden wird UND kein Update laeuft, fail
	fast mit klarer Meldung statt Selenium ins Leere laufen zu lassen.
	"""
	_log = log or _default_driver_log()
	# Semaphore-Objekt LOKAL binden: reset_selenium_slots() tauscht das
	# Global aus — Release muss auf genau dem Objekt landen, auf dem
	# acquired wurde, sonst gibt ein Alt-Worker den Slot eines neuen
	# Laufs frei (mehr Firefox-Instanzen als konfiguriert,
	# Audit 2026-08-31). Der Semaphore wandert dazu mit in die Registry.
	sem = _DRIVER_SEMAPHORE
	if not sem.acquire(timeout=timeout):
		raise TimeoutError(t("Kein Selenium-Slot verfügbar (max {n} gleichzeitig)").format(n=_DRIVER_MAX_CONCURRENT))
	# Stop waehrend des Wartens auf den Slot: keinen Browser mehr bauen, Slot
	# sofort zurueck (Audit 30.11.2026, kern2 B1).
	if _STOP_WAITING.is_set():
		sem.release()
		raise DriverStartCancelled(t("Abgebrochen."))
	if options is None:
		options = make_selenium_options()

	try:
		attempt = 0
		while True:
			# Firefox vorhanden? Waehrend eines Updates kann die Binary kurz "weg"
			# sein -- das ist KEIN harter Fehler, sondern ein Update-Symptom.
			if not _firefox_is_installed():
				can_retry = attempt < _FF_UPDATE_RETRIES and not _STOP_WAITING.is_set()
				if can_retry and _wait_out_firefox_update(_log):
					attempt += 1
					continue
				raise RuntimeError(
					t("Firefox ist nicht installiert. Bitte von "
					  "https://www.mozilla.org/firefox/ herunterladen und installieren — "
					  "die Shop-Suche basiert auf Selenium + Firefox.")
				)

			try:
				driver = _build_firefox_driver(options)
				break
			except Exception:
				# Stop -> kein weiterer Versuch, urspruenglichen Fehler durchreichen.
				if _STOP_WAITING.is_set():
					raise
				# Nur weiterversuchen, wenn ein Firefox-Update einwandfrei erkannt
				# wird; sonst echter Fehler -> durchreichen wie bisher.
				if attempt < _FF_UPDATE_RETRIES and _wait_out_firefox_update(_log):
					attempt += 1
					continue
				raise
	except Exception:
		sem.release()
		raise

	# In der Registry eintragen, damit kill_all_active_drivers() zugreifen kann
	try:
		pid = driver.service.process.pid
	except Exception:
		pid = None
	with _ACTIVE_DRIVERS_LOCK:
		_ACTIVE_DRIVERS[driver] = (pid, sem)
	return driver


def safe_quit_driver(driver, timeout: int = 10):
	"""Beendet einen Selenium-Driver mit Timeout. Killt den Prozess-Baum falls quit() hängt.
	Gibt den Semaphore-Slot zurück."""
	if driver is None:
		return

	# Aus Registry entfernen. Sentinel statt pop(...,None), weil None nicht
	# zwischen "war nicht registriert" und "registriert mit pid=None"
	# unterscheidet — der Slot darf NUR freigegeben werden, wenn der Driver
	# wirklich registriert war. Sonst gibt es auf dem Stop-Pfad ein Doppel-
	# Release (kill_all_active_drivers hat den Slot bereits zurueckgegeben).
	_missing = object()
	with _ACTIVE_DRIVERS_LOCK:
		entry = _ACTIVE_DRIVERS.pop(driver, _missing)
	was_registered = entry is not _missing
	pid, sem = (None, None) if not was_registered else entry

	# PID sichern bevor quit() den Service-Zustand verändert
	if pid is None:
		try:
			pid = driver.service.process.pid
		except Exception:
			pid = None

	def _quit():
		try:
			driver.quit()
		except Exception:
			pass

	t = Thread(target=_quit, daemon=True)
	t.start()
	t.join(timeout=timeout)

	# Immer aufräumen — auch wenn quit() "zurückkehrte" können Kindprozesse überleben
	if pid:
		_force_kill_pid(pid)

	# Slot NUR freigeben wenn der Driver registriert war (sonst Doppel-
	# Release) — und zwar auf dem Semaphore, auf dem acquired wurde.
	if was_registered and sem is not None:
		try:
			sem.release()
		except ValueError:
			pass


def kill_all_active_drivers() -> int:
	"""Killt alle aktuell aktiven Selenium-Driver zwangsweise.

	Wird bei Stop/Timeout aufgerufen, um stuck Selenium-Calls sofort zu
	unterbrechen. Threads die einen Driver halten bekommen dann eine
	WebDriverException und beenden sich. Gibt Anzahl gekillter Driver zurück.
	"""
	with _ACTIVE_DRIVERS_LOCK:
		victims = list(_ACTIVE_DRIVERS.items())
		_ACTIVE_DRIVERS.clear()

	killed = 0
	for driver, (pid, sem) in victims:
		# PID nachziehen falls vorher None
		if pid is None:
			try:
				pid = driver.service.process.pid
			except Exception:
				pid = None
		if pid:
			_force_kill_pid(pid)
			killed += 1
		# Semaphore zurueckgeben — genau der, auf dem acquired wurde.
		try:
			sem.release()
		except ValueError:
			pass
	return killed


def reset_selenium_slots(log=None) -> None:
	"""Setzt den Driver-Slot-Pool hart zurueck. Nur sicher aufrufbar wenn
	keine aktiven Worker mehr in make_firefox_driver()/safe_quit_driver()
	sind — typisch beim Start eines neuen Laufs (NICHT mittendrin).

	Hintergrund:
		Wird der Hauptlauf abgebrochen (Stop), waehrend Worker-Threads im
		Driver-Aufbau zwischen acquire() und Registry-Eintrag stehen,
		bleibt der Slot "verbraucht" — kill_all_active_drivers findet den
		Driver nicht in der Registry und releaset ihn nicht.
		Erst ein Programm-Neustart half. Diese Funktion ersetzt den
		Semaphore durch eine frische Instanz, killt verwaiste Firefox-
		Prozesse aus der Registry und ist damit ein sauberer Recovery-
		Pfad fuer den naechsten Lauf.
	"""
	global _DRIVER_SEMAPHORE, _DRIVER_MAX_CONCURRENT
	# Frischer Lauf -> ein evtl. vom letzten Stop gesetztes Warte-Abbruch-Flag
	# zuruecksetzen, sonst broeche das naechste Update-Warten sofort ab.
	_STOP_WAITING.clear()
	# Konfigurierte Obergrenze (Settings) frisch lesen — gilt ab diesem Lauf.
	_DRIVER_MAX_CONCURRENT = _configured_max_drivers()
	# Erst alle noch tracked Driver killen — verhindert Phantom-Firefox-Reste.
	with _ACTIVE_DRIVERS_LOCK:
		for driver, (pid, _sem) in list(_ACTIVE_DRIVERS.items()):
			if pid is None:
				try:
					pid = driver.service.process.pid
				except Exception:
					pid = None
			if pid:
				_force_kill_pid(pid)
		_ACTIVE_DRIVERS.clear()
	# Frischer Semaphore — Threads die noch den alten halten haben
	# entweder schon Slot oder werfen WebDriverException; neue Threads
	# nutzen den neuen direkt. BoundedSemaphore: siehe Kommentar oben.
	_DRIVER_SEMAPHORE = threading.BoundedSemaphore(_DRIVER_MAX_CONCURRENT)
	if log:
		log(t("Selenium-Slots zurueckgesetzt (max {n})").format(n=_DRIVER_MAX_CONCURRENT))


def _force_kill_pid(pid: int):
	"""Killt einen Prozess und alle Kind-Prozesse."""
	if sys.platform == "win32":
		try:
			subprocess.run(
				["taskkill", "/F", "/T", "/PID", str(pid)],
				capture_output=True, timeout=5, **_SUBPROCESS_KWARGS,
			)
		except Exception:
			pass
	else:
		try:
			os.kill(pid, signal.SIGKILL)
		except ProcessLookupError:
			pass
		except Exception:
			pass


# ==============================
# NORMALISIERUNG
# ==============================

def normalize(s: str) -> str:
	if not s:
		return ""
	# Buchstaben vor lower() kompatibel zerlegen: Mathe-Schrift ('𝐅') hat
	# keine Kleinform, NFKD machte erst danach ein 'F' daraus, das dann
	# wegfiel — '𝐅𝐢𝐫𝐞 🔥' und '𝐇𝐢𝐫𝐞 🔥' wurden beide 'ire' (Audit 30.11.2026).
	# Symbole ('™', '№') bleiben hier unberuehrt (A7).
	if not s.isascii():
		s = "".join(unicodedata.normalize("NFKC", c) if unicodedata.category(c).startswith("L") else c for c in s)
	s = s.lower()
	for k, v in TRANSLIT_MAP.items():
		s = s.replace(k, v)
	s = unicodedata.normalize("NFKD", s)
	s = unicodedata.normalize("NFC", _strip_latin_marks(s))
	if s.isascii():
		s = re.sub(r"[^a-z0-9\s.]", " ", s)
	else:
		# Nicht-lateinische Schrift (Kyrillisch, Japanisch ...) bleibt stehen:
		# gestrichen wurden 'Tokyo 夜に駆ける' und 'Tokyo アイドル' beide zu
		# 'tokyo' und galten als derselbe Titel (Audit 30.11.2026).
		# Lateinische Sonderbuchstaben ohne Zerlegung fallen weiter weg.
		# Verbliebene Kombinationszeichen stehen hinter einem Buchstaben
		# anderer Schrift und gehoeren zu ihm (kern2 B13).
		s = "".join(c if _normalize_keeps(c) or unicodedata.combining(c) else " " for c in s)

	s = re.sub(r"\s+", " ", s).strip()
	return s


def _strip_latin_marks(s: str) -> str:
	"""Kombinationszeichen nur hinter einem lateinischen Grundzeichen (bzw.
	Ziffer, Zeichen) entfernen ('é' -> 'e'); hinter einem Buchstaben
	anderer Schrift bleiben sie (Dakuten, kyrillisches 'й'): sonst galten
	'バンド'/'ハンド' und 'Мой'/'Мои' als gleich (Audit 30.11.2026, kern2 B13).
	Griechisch wird wie Latein gefaltet (Tonos)."""
	out = []
	keep_marks = False
	for c in s:
		if unicodedata.combining(c):
			if keep_marks:
				out.append(c)
			continue
		# Griechisch wie Latein: Grossschrift traegt keinen Tonos,
		# 'Ελληνικά' = 'ΕΛΛΗΝΙΚΑ' (Audit 30.11.2026).
		keep_marks = not c.isascii() and c.isalpha() and not unicodedata.name(c, "LATIN").startswith(("LATIN", "GREEK"))
		out.append(c)
	return "".join(out)


def _normalize_keeps(c: str) -> bool:
	if c.isascii():
		# Wie der ASCII-Zweig: nur Kleinbuchstaben. NFKD macht nach lower()
		# aus '™' 'TM', aus '№' 'No' — 'Fire™ 🔥' wurde 'fireTM' statt
		# 'fire' (Audit 30.11.2026, kern2 A7).
		return ("a" <= c <= "z") or c.isdigit() or c == "." or c.isspace()
	return c.isalpha() and not unicodedata.name(c, "LATIN").startswith(("LATIN", "MODIFIER"))


def normalize_artist_name(name: str) -> str:
	if not name:
		return ""
	s = normalize(name)
	# Ein vorangestelltes 'DJ'/'MC' faellt weg. Das Audit vom 30.11.2026
	# (utils.py:593) wollte den Strip streichen ('DJ Shadow' ist nicht
	# 'Shadow'); er bleibt — Entscheidung 01.12.2026: in Hardcore/Hardstyle
	# fuehren Spotify und die Shops denselben Artist mal mit, mal ohne
	# ('DJ Mad Dog'/'Mad Dog', 'DJ Paul Elstak'/'Paul Elstak', 'MC Tha
	# Watcher'/'Tha Watcher'), ohne den Strip verloeren diese Tracks still
	# ihre Funde. Der Titel muss fuer einen Treffer ohnehin passen.
	s = re.sub(r"^(dj|mc)\s+", "", s)
	# Country-Code-Suffix-Strip ("Eminem UK" -> "Eminem") wurde entfernt:
	# zerstoerte Kurz-Artist-Namen wie "E-Teb" -> "e", die dann fuzzy 100%
	# zu "Lab-E", "Drop-E" etc. matchten. Den Country-Suffix-Fall behandelt
	# artist_names_match ueber die Harmlos-Subset-Regel.
	return s.strip()


# Harmlose Zusatz-Tokens im Artist-Namen: der Artikel und Laenderkuerzel
# ('The YellowHeads', 'Eminem UK', 'DubVibe (HU)'). Eine feste Liste statt
# "jedes Token bis 2 Zeichen": damit galten 'Benefice & KS', 'Jay Z'/'Jay'
# und 'B-Front'/'Front' als derselbe Act (Audit 30.11.2026, utils.py:593).
_HARMLESS_ARTIST_TOKENS = frozenset({
	"the",
	"uk", "us", "usa", "nl", "de", "hu", "fr", "be", "it", "es", "pt", "at",
	"ch", "se", "no", "dk", "fi", "ie", "pl", "cz", "ru", "gr", "tr", "ro",
	"au", "nz", "ca", "br", "mx", "ar", "jp", "za",
	# 'Miss K8 (UA)' = 'Miss K8' (Audit 30.11.2026, kern2 A8).
	"ua",
})

# Laenderkuerzel zaehlen nur als LETZTES Token ('Eminem UK', 'DubVibe (HU)'):
# am Anfang sind es Namenswoerter — 'No Mercy', 'De Kraken', 'At Dawn' galten
# sonst als 'Mercy', 'Kraken', 'Dawn' (Audit 30.11.2026).
_COUNTRY_CODE_TOKENS = _HARMLESS_ARTIST_TOKENS - {"the"}

# Buchstaben, die Shops und Uploader in Artist-Namen verwechseln
# ('Blastoyz'/'Blastoys', tests/test_artist_match.py).
_SOUNDALIKE_LETTERS = (frozenset("sz"), frozenset("ck"), frozenset("iy"))

# Deutsche Umschrift ('Özcan' = 'Oezcan', 'Kölsch' = 'Koelsch'); normalize
# macht aus 'ö' ein 'o', die Umschrift-Variante wird zusaetzlich verglichen.
_UMLAUT_TRANSCRIPTION = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}


def _artist_tokens(name) -> list[str]:
	"""Tokens fuer den Artist-Vergleich: normalisiert, Punkte trennen
	('Dr. Peacock' = 'Dr Peacock'), 'and' faellt weg ('&', '+' und 'and'
	sind derselbe Verbinder — 'Florence + The Machine'), '$' ist 's'
	('A$AP Rocky' = 'ASAP Rocky', Audit 30.11.2026).

	'DJ'/'MC' faellt vor JEDEM Namen eines Credits weg, wenn dahinter ein
	Namenswort folgt ('Kai & DJ Isaac' = 'Isaac & Kai'); ohne Namenswort
	dahinter ist es selbst ein Name ('DJ & Kai' ist nicht 'Kai'), mitten in
	einem Namen ein Wort ('Kai DJ'). Vorher strich normalize_artist_name nur
	am Anfang des ganzen Strings: 'DJ Isaac & Kai' war nicht 'Kai & DJ
	Isaac', 'DJ & Kai' dagegen 'Kai' (Audit 04.12.2026, achte Welle, Paket
	w8, Teil 4). Namensgrenzen: _NAME_JOIN und die Gast-Klammer;
	normalize_artist_name bleibt (Schluessel vieler Aufrufer).

	Ein Wort-Verbinder direkt hinter einem Teil, der nur 'DJ'/'MC' ist, ist
	dessen erstes Namenswort ('DJ E (UK)' = 'E (UK)', 'DJ X & Kai' = 'X &
	Kai'), ausser 'and' (faellt als Token weg); ein Laenderkuerzel allein ist
	kein Namenswort ('Kai & MC UK' ist nicht 'Kai (UK)'). Vorher zerfiel 'DJ E
	(UK)' an ' E ' in 'DJ' + '(UK)', und 'MC UK' wurde zum Kuerzel des vorigen
	Namens."""
	name = str(name or "").replace("$", "s")
	plain = normalize(name)
	toks = plain.replace(".", " ").split()
	if "dj" in toks or "mc" in toks:
		parts = _split_credit_keep_prefix(_ARTIST_CREDIT_GUEST_RE.sub(r" \1 ", name), _NAME_PREFIX_SPLIT_RE)
		plain = " ".join(filter(None, (normalize(p) if i % 2 else _name_part_plain(p)
									   for i, p in enumerate(parts))))
		toks = plain.replace(".", " ").split()
	return [tok for tok in toks if tok != "and"]


def _split_credit_keep_prefix(text: str, rx) -> list[str]:
	"""Wie rx.split mit Gruppe ([Name, Verbinder, Name, ...]), aber ein
	Wort-Verbinder direkt hinter einem Teil, der nur 'DJ'/'MC' ist, ist dessen
	erstes Namenswort und trennt nicht ('DJ E (UK)', 'DJ Y vs. No Mercy');
	gesucht wird dann direkt hinter dem Wort weiter, der Leerraum davor gehoert
	dem naechsten Verbinder."""
	out, start, pos = [], 0, 0
	while True:
		m = rx.search(text, pos)
		if not m:
			break
		joiner = m.group()
		if (normalize(text[start:m.start()]).strip() in ("dj", "mc")
				and _PREFIX_NAME_WORD_RE.fullmatch(joiner.strip())):
			pos = m.start() + len(joiner.rstrip())
			continue
		out += [text[start:m.start()], joiner]
		start = pos = m.end()
	out.append(text[start:])
	return out


def _name_part_plain(part: str) -> str:
	"""normalize_artist_name eines Namensteils. Steht hinter 'DJ'/'MC' nur ein
	Laenderkuerzel ('MC UK'), ist das kein Namenswort: der Teil bleibt ein
	eigener Name und wird EIN Wort ('mcuk'). Allein gestrichen galt 'uk' als
	Kuerzel des vorigen Namens ('Kai & MC UK' = 'Kai (UK)'), mit 'mc' als
	eigenem Wort 'DJ IT' als 'IT DJ' und 'DJ NL' als 'DJ' mit Kuerzel."""
	s = normalize_artist_name(part)
	rest = s.replace(".", " ").split()
	if len(rest) == 1 and rest[0] in _COUNTRY_CODE_TOKENS:
		return "".join(normalize(part).replace(".", " ").split())
	return s


def _artist_token_variants(name, plain=None) -> list[list[str]]:
	"""_artist_tokens und — nur bei echtem Umlaut im Namen — dieselben Tokens
	in deutscher Umschrift ('Ummet Özcan' passt zu 'Ummet Ozcan' UND zu
	'Ummet Oezcan', Audit 30.11.2026). Ein Name ohne Umlaut wird
	nie gefaltet: 'Joel' bleibt verschieden von 'Jol'. plain: schon
	berechnetes _artist_tokens(name)."""
	if plain is None:
		plain = _artist_tokens(name)
	raw = str(name or "")
	if not any(ch in raw for ch in _UMLAUT_TRANSCRIPTION):
		return [plain]
	for k, v in _UMLAUT_TRANSCRIPTION.items():
		raw = raw.replace(k, v)
	german = _artist_tokens(raw)
	return [plain] if german == plain else [plain, german]


def _core_artist_tokens(toks: list[str]):
	"""(Kern-Tokens, Laenderkuerzel): ohne 'the' und ohne ein Laenderkuerzel
	als letztes Token. Bleibt nichts uebrig ('The The'), gelten die Tokens
	selbst."""
	code = None
	if len(toks) > 1 and toks[-1] in _COUNTRY_CODE_TOKENS:
		code, toks = toks[-1], toks[:-1]
	core = [tok for tok in toks if tok != "the"]
	return (core or toks), code


def _soundalike_variant(a: str, b: str) -> bool:
	"""Zwei Woerter gleicher Laenge ab 5 Zeichen, die sich NUR im letzten
	Buchstaben unterscheiden, und das ist eine Klang-Variante (s/z, c/k, i/y).
	Nur am Wortende ('Blastoyz'/'Blastoys'): an jeder Stelle galten auch
	'Krisis'/'Crisis' und 'Sintax'/'Syntax' als derselbe Act (Audit
	30.11.2026)."""
	if len(a) != len(b) or len(a) < 5 or a[:-1] != b[:-1]:
		return False
	return frozenset((a[-1], b[-1])) in _SOUNDALIKE_LETTERS


# Feste Vor-/Nachsilben in Uploader-Handles ('itsrestricted' fuer
# 'Restricted', tests/test_soundcloud_artist_match.py).
_HANDLE_PREFIXES = ("its", "official", "real", "the")
_HANDLE_SUFFIXES = ("official", "music")


def _handle_variant(handle: str, name: str) -> bool:
	"""handle ist name mit fester Vor-/Nachsilbe (zusammengeschrieben), name
	hat mindestens 4 Zeichen."""
	if len(name) < 4:
		return False
	return (any(handle == p + name for p in _HANDLE_PREFIXES)
			or any(handle == name + s for s in _HANDLE_SUFFIXES))


def artist_names_match(a: str, b: str, *, strict_country: bool = False, spotify_first: bool = False) -> bool:
	"""Subset-sicherer Vergleich zweier einzelner Artist-Namen (roh).

	BEWUSST kein token_set_ratio: das liefert bei Token-Teilmengen immer
	100, wodurch 'MBK' jeden Artist matchte, der 'mbk' als Token enthaelt
	('Mbk Heem' -> falscher Song als "Upgrade", Vorfall 2026-08-30).

	Gleich sind (im Zweifel streng, Audit 30.11.2026, utils.py:593):
	- dieselben Tokens, auch in anderer Reihenfolge oder zusammengeschrieben
	  ('Noise Controllers'/'Noisecontrollers', 'Re-Style'/'Restyle'),
	- dieselben Tokens bis auf den Artikel 'the' (an jeder Stelle) und ein
	  Laenderkuerzel als LETZTES Token ('The YellowHeads', 'Eminem UK',
	  'DubVibe (HU)'); 'No Mercy' ist nicht 'Mercy', 'DubVibe (HU)' nicht
	  'DubVibe (NL)',
	- ein Wort ab 5 Zeichen mit verwechseltem LETZTEM Buchstaben s/z, c/k,
	  i/y ('Blastoyz'/'Blastoys'; 'Krisis'/'Crisis' nicht),
	- ein Uploader-Handle mit fester Vor-/Nachsilbe ('itsrestricted'),
	- Umlaut und deutsche Umschrift ('Kölsch'/'Koelsch'), '$' als 's'
	  ('A$AP Rocky').
	KEINE Fuzzy-Schwelle mehr: mit token_sort_ratio >= 85 galten
	'Rebelion'/'Rebellion', 'Dimitri K'/'Dimitri V', 'Coone'/'Cone' und
	'Warface'/'Warfare' als derselbe Act. Ein vorangestelltes 'DJ'/'MC'
	bleibt harmlos (normalize_artist_name: 'DJ Mad Dog' = 'Mad Dog'), vor
	jedem Namen eines Credits ('Kai & DJ Isaac' = 'Isaac & Kai'; ohne Name
	dahinter ist es selbst einer: 'DJ & Kai' ist nicht 'Kai'; _artist_tokens).
	Werden BEIDE Namen beim Normalisieren leer (nur Satzzeichen: '!!!'),
	zaehlt der rohe Name (casefold, ohne Leerraum am Rand) — sonst fand
	die Band '!!!' nie etwas (Audit 30.11.2026, kern2 B11).

	strict_country=True (nur der Spotify-Schritt): ein Laenderkuerzel zaehlt
	nur, wenn es auf BEIDEN Seiten gleich ist. Dort stehen Spotify-Namen
	gegen Spotify-Namen, und 'dBL (UK)' ist ein anderes Profil als 'DBL'
	('DBL - Faith' wurde gegen 'Faith' von 'dBL (UK)' getauscht, Audit
	04.12.2026, SP-01).

	spotify_first=True (SoundCloud, Hypeddit, Bandcamp, Hardtunes,
	Blackreaper; Audit 04.12.2026, vierte Welle, Paket lk): `a` ist der
	Spotify-Name, `b` der frei geschriebene Shop-Name. Ein Laenderkuerzel NUR
	am Shop-Namen ist ein anderer Act ('dBL (UK)' fuer Spotify 'DBL', echt
	zwei Acts mit einem Track 'Faith'); NUR am Spotify-Namen derselbe Act
	('Rein' fuer Spotify 'Rein (NL)', echt auf SoundCloud). Wer das Kuerzel
	im Namen fuehrt, fuehrt es auch bei Spotify. Auf beiden Seiten muss es
	gleich sein. Ohne Schalter (Library, Downloader, Beatport mit eigener
	Anker-Regel) bleibt der Vergleich ungerichtet.

	Mehrere Namen in EINEM String ('dBL (UK) & T78', Remixer-Credits): ein
	Laenderkuerzel gehoert zu dem Namen, hinter dem es steht
	(_codes_stay_with_their_names; Audit 04.12.2026, sechste Welle, kl)."""
	toks_a, toks_b = _artist_tokens(a), _artist_tokens(b)
	return (_single_artist_names_match(a, b, strict_country, spotify_first, toks_a, toks_b)
			and _codes_stay_with_their_names(a, b, strict_country, spotify_first, toks_a + toks_b))


def _single_artist_names_match(a, b, strict_country: bool = False, spotify_first: bool = False,
							   toks_a=None, toks_b=None) -> bool:
	"""Der Token-Vergleich von artist_names_match ueber den ganzen String.
	toks_a/toks_b: schon berechnete _artist_tokens (jedes nur einmal, kl/KL-R4)."""
	toks_a = _artist_tokens(a) if toks_a is None else toks_a
	toks_b = _artist_tokens(b) if toks_b is None else toks_b
	if not toks_a and not toks_b:
		raw_a, raw_b = str(a or "").strip().casefold(), str(b or "").strip().casefold()
		return bool(raw_a) and raw_a == raw_b
	return any(
		_artist_tokens_match(ta, tb, strict_country, spotify_first)
		for ta in _artist_token_variants(a, toks_a) for tb in _artist_token_variants(b, toks_b)
	)


# Verbinder NUR fuer die namensweise Kuerzel-Pruefung (_credit_names): alle
# von _ARTIST_CREDIT_SPLIT_RE, dazu ' / ', 'b2b', 'meets', 'pres.'/'presents'
# (mit Leerzeichen) und '&'/'+' auch ohne Leerzeichen. Sonst blieb 'dBL (UK) /
# T78' EIN Name und das Kuerzel ein loses Token,
# und '+' gegen '&' ergab eine ungleiche Zahl der Namen.
# split_artist_credit bleibt, wie es ist ('Florence + The Machine' ist dort ein
# Name, 'AC/DC' ohne Leerzeichen ueberall).
# Ebenso ';' (mit und ohne Leerzeichen) und ' und ' (Audit 04.12.2026: 'Mio NL
# ; Kai' gegen 'Kai NL ; Mio' war derselbe Credit). Dazu in _credit_names:
# hinter einer Kuerzel-Klammer endet der Name (_mark_code_bracket_ends), ein
# '/' direkt hinter einem nackten Kuerzel trennt (_CODE_SLASH_RE).
# Ebenso ' et ', ' y ', ' e ', ' avec ', '|', '\u00b7', '\u2022', ' \u2013 ', ' \u2014 ',
# Tab, Zeilenumbruch und doppeltes Leerzeichen (nicht vor einer Klammer:
# 'Rein  (NL)'): ein unbekannter Verbinder vor einem Namen mit
# Kuerzel-Klammer zerlegte die Seiten verschieden ('Lu et Rein (NL) et Kai'
# gegen 'Kai et Rein (NL) et Lu' passte nicht mehr) und liess ein Kuerzel am
# falschen Namen durch ('Kai et Mio (NL)' gegen 'Mio et Kai (NL)').
_CODE_JOIN_WORDS = r"and|und|et|y|e|avec|x|vs\.?|versus|feat\.?|ft\.?|featuring|with|w/|/|b2b|meets|pres\.?|presents|[\u2013\u2014]"
# Dieselben Verbinder ohne den reinen Leerraum (Tab, Zeilenumbruch, doppeltes
# Leerzeichen): fuer 'DJ'/'MC' vor einem Namen (_artist_tokens) und fuer das
# Namensende hinter einer Kuerzel-Klammer am Remixer (_remixer_country_codes);
# dort zaehlt Leerraum nicht als Grenze bzw. faellt ohnehin weg.
_NAME_JOIN = r"\s*[,&+;|\u00b7\u2022]\s*|\s+(?:" + _CODE_JOIN_WORDS + r")\s+"
_CODE_JOIN = _NAME_JOIN + r"|\s*[\t\r\n]\s*(?![\s(\[])|\s{2,}(?![\s(\[])"
_CODE_NAME_SPLIT_RE = re.compile(_CODE_JOIN, re.IGNORECASE)
# Leerraum jeder Art und Laenge zwischen einem Namen und SEINEM nackten
# Laenderkuerzel (dahinter Ende, Verbinder, '/' oder Klammer zu) wird ein
# Leerzeichen: 'Velo  NL & Tarn' ist 'Velo NL & Tarn'. Sonst trennte der
# Leerraum-Verbinder das Kuerzel als eigenen "Namen" ab, und 'Velo  NL & Tarn'
# galt als 'Tarn NL & Velo' (Audit 04.12.2026).
# Kuerzel wie _core_artist_tokens, gross und klein.
_CODE_GLUE_RE = re.compile(
	r"(?<=\S)\s+(?=(?:" + "|".join(sorted(_COUNTRY_CODE_TOKENS)) + r")(?![^\W_])(?:\s*(?:$|[/)\]])|"
	+ _CODE_JOIN + r"))", re.IGNORECASE)
# Teile eines Credits fuer 'DJ'/'MC' vor jedem Namen (_artist_tokens).
_NAME_PREFIX_SPLIT_RE = re.compile("(" + _NAME_JOIN + ")", re.IGNORECASE)
# Wort-Verbinder, die direkt hinter 'DJ'/'MC' als erstes Namenswort gelten
# ('DJ E', 'DJ X', 'DJ Et Moi'); nicht 'and', 'b2b', 'w/', '/' und Striche.
_PREFIX_NAME_WORD_RE = re.compile(r"(?!and\b)[^\W\d_]+\.?", re.IGNORECASE)


def _credit_names(credit, slash: bool = False):
	"""(Namen, sauber): die Namen eines Credits fuer die Kuerzel-Pruefung
	(_CODE_NAME_SPLIT_RE, Gast-Klammer wie split_artist_credit). Ein Verbinder
	am Anfang oder Ende ('Rein (NL),') zaehlt nicht; sauber nur ohne leeren
	Teil dazwischen ('dbl uk, , t78'). Ein Name nur aus Satzzeichen ('!!!')
	ist ein Name (kl/KL-R2). Hinter einer Kuerzel-Klammer endet der Name,
	gleich was folgt ('Mio (NL)/Kai', 'Mio (NL) Kai'); ein '/' direkt hinter
	einem nackten Kuerzel trennt ('Mio NL/Kai'; 'AC/DC' bleibt ein Name;
	w7kl). slash=True: jedes '/' trennt (_slash_joins). Ein Wort-Verbinder
	direkt hinter 'DJ'/'MC' ist ein Namenswort ('DJ Y vs. No Mercy [UK]' ist
	EIN Name)."""
	text = _CODE_GLUE_RE.sub(" ", _ARTIST_CREDIT_GUEST_RE.sub(r" \1 ", str(credit or "")).strip())
	text = _mark_code_bracket_ends(text)
	names = [p.strip() for p in _split_credit_keep_prefix(text, _CODE_NAME_SPLIT_RE)[0::2]]
	if "/" in text:
		split = re.compile(r"\s*/\s*") if slash else _CODE_SLASH_RE
		names = [q.strip() for p in names for q in split.split(p)]
	while names and not names[0]:
		names.pop(0)
	while names and not names[-1]:
		names.pop()
	return names, all(names)


def _perfect_matching(n, fits) -> bool:
	"""Laesst sich jedes i aus range(n) genau einem j aus range(n) zuordnen,
	mit fits(i, j)? Bipartites Matching (erweiternde Pfade), polynomiell:
	die fruehere Rueckverfolgung wuchs faktoriell (10 gleiche Namen rund 8 s,
	kl/KL-R3)."""
	edges = [[j for j in range(n) if fits(i, j)] for i in range(n)]
	owner = [None] * n

	def augment(i, seen):
		for j in edges[i]:
			if j not in seen:
				seen.add(j)
				if owner[j] is None or augment(owner[j], seen):
					owner[j] = i
					return True
		return False

	return all(augment(i, set()) for i in range(n))


# Hoechstens so viele verschiedene "gewanderte" Kuerzel pruefen (je eines
# verdoppelt die Zuordnungen); darueber fail-closed kein Treffer.
_MAX_WANDERING_CODES = 4


def _names_match_codes_not_wandering(names_a, names_b, codes_a, codes_b,
									 strict_country: bool = False, spotify_first: bool = False) -> bool:
	"""Gleiche Zahl der Namen: eine Eins-zu-eins-Zuordnung, in der jedes Paar
	als EINZELNER Name passt (mit seinem Kuerzel und denselben Schaltern) und
	kein Kuerzel wandert: traegt ein Paar ein Kuerzel nur auf Seite a und ein
	ANDERES Paar dasselbe Kuerzel nur auf Seite b, steht es an verschiedenen
	Namen ('dBL UK & T78' gegen 'T78 UK & dBL'). Je Paar fuer sich durfte das
	Kuerzel ungerichtet auf einer Seite fehlen ('dbl uk' = 'dbl', 't78' = 't78
	uk'), Beatport ohne Kuerzel-Klammer fand den Remix am falschen Namen
	(Audit 04.12.2026, siebte Welle, Paket w7kl; Grenze der sechsten Welle).
	Gerichtet (strict_country, spotify_first) passt ein Paar mit Kuerzel nur
	auf der Shop-Seite ohnehin nie, dort aendert sich nichts. Gesucht wird je
	gewandertem Kuerzel eine Zuordnung ohne Paare "nur a" bzw. ohne Paare
	"nur b"."""
	n = len(names_a)
	fits = [[_single_artist_names_match(names_a[i], names_b[j], strict_country, spotify_first) for j in range(n)]
			for i in range(n)]

	def alone(i, j):
		xa, xb = codes_a[i], codes_b[j]
		if xa and not xb:
			return xa, "a"
		if xb and not xa:
			return xb, "b"
		return None

	sides = {}
	for i in range(n):
		for j in range(n):
			hit = fits[i][j] and alone(i, j)
			if hit:
				sides.setdefault(hit[0], set()).add(hit[1])
	wandering = sorted(code for code, seen in sides.items() if len(seen) == 2)
	if len(wandering) > _MAX_WANDERING_CODES:
		return False
	for mask in range(1 << len(wandering)):
		banned = {code: "ab"[(mask >> k) & 1] for k, code in enumerate(wandering)}

		def ok(i, j):
			hit = fits[i][j] and alone(i, j)
			return fits[i][j] and not (hit and banned.get(hit[0]) == hit[1])

		if _perfect_matching(n, ok):
			return True
	return False


def _code_anchors(names):
	"""(Kern-Tokens, Kuerzel) jedes Namens mit Laenderkuerzel am Ende."""
	anchors = []
	for name in names:
		core, code = _core_artist_tokens(_artist_tokens(name))
		if code:
			anchors.append((core, code))
	return anchors


def _inner_code_anchors(names):
	"""(Woerter davor, Kuerzel) fuer jedes Kuerzel-Wort, das NICHT das erste
	Wort seines Namens ist ('T78 UK dBL' -> (['t78'], 'uk')); fuer die Seite
	ohne Kuerzel am Namensende (w7kl, Teil 2.3)."""
	anchors = []
	for name in names:
		toks = _artist_tokens(name)
		for i in range(1, len(toks)):
			if toks[i] in _COUNTRY_CODE_TOKENS:
				anchors.append(([tok for tok in toks[:i] if tok != "the"] or toks[:i], toks[i]))
	return anchors


def _codes_stay_with_their_names(a, b, strict_country: bool = False, spotify_first: bool = False,
								 all_tokens=None) -> bool:
	"""Zusatzbedingung von artist_names_match: Steht in einem Vergleich ein
	Laenderkuerzel UND auf einer Seite mehr als ein Name (_credit_names),
	gilt das Kuerzel nur fuer den Namen, hinter dem es steht.
	- Gleiche Zahl der Namen: die Namen muessen sich eins zu eins zuordnen
	  lassen, jedes Paar passt als EINZELNER Name — mit seinem eigenen
	  Kuerzel und denselben Schaltern.
	- Ungleiche Zahl (ein Name traegt selbst einen Verbinder: 'Above &
	  Beyond (UK)' gegen 'Above Beyond (UK)', 'Earth, Wind & Fire (US)'
	  gegen 'Earth Wind and Fire (US)'): jedes Kuerzel einer Seite muss eins
	  zu eins einem gleichen Kuerzel der anderen Seite entsprechen, hinter
	  demselben Namen oder einem Namen, der mit ihm endet; den Rest hat der
	  Vergleich ueber den ganzen String schon geprueft. Ein Kuerzel, das nur
	  auf einer Seite steht, oder ein Name nur aus Satzzeichen passt hier nie
	  (fail-closed).
	Ein Credit mit leerem Teil dazwischen passt dann nicht.

	Anlass (Audit 04.12.2026):
	der Token-Vergleich ueber den ganzen String nahm das Kuerzel als loses
	Token — 'dbl uk & t78' galt als 't78 uk & dbl', auch im strengen
	Spotify-Schritt ('Faith - dBL (UK) & T78 Remix' wurde gegen 'Faith - T78
	(UK) & dBL Remix' getauscht). Ohne Kuerzel-Token im Vergleich oder bei
	einem einzelnen Namen auf beiden Seiten aendert sich nichts; ohne
	Kuerzel-Token wird gar nicht erst zerlegt (kl/KL-R4; all_tokens: die
	schon berechneten _artist_tokens beider Seiten)."""
	if all_tokens is None:
		all_tokens = _artist_tokens(a) + _artist_tokens(b)
	if not any(tok in _COUNTRY_CODE_TOKENS for tok in all_tokens):
		return True
	slash = _slash_joins(a) or _slash_joins(b)
	names_a, clean_a = _credit_names(a, slash)
	names_b, clean_b = _credit_names(b, slash)
	if len(names_a) < 2 and len(names_b) < 2:
		return True
	return _codes_stay_in_name_lists(names_a, names_b, clean_a and clean_b, strict_country, spotify_first)


def _codes_stay_in_name_lists(names_a, names_b, clean: bool = True, strict_country: bool = False,
							  spotify_first: bool = False) -> bool:
	"""Die Regel von _codes_stay_with_their_names auf schon gebildeten
	Namen (clean: der Credit hatte keinen leeren Teil). Der Library-Abgleich
	ruft sie mit SEINEN Namen auf (core.library_index, fuer ungleich viele
	Namen mit allen Namen beider Seiten; bei gleicher Zahl nimmt er die
	Eins-zu-eins-Zuordnung _names_match_codes_not_wandering direkt): zu
	einem Credit gefuegt zerfiele ein Name hier an den Verbinder-Woertern
	dieses Kerns anders als dort
	('Generation Y (UK)' in 'Generation' und '(UK)'), und das Kuerzel staende
	an keinem Namen mehr (Audit 04.12.2026)."""
	codes_a = [_core_artist_tokens(_artist_tokens(n))[1] for n in names_a]
	codes_b = [_core_artist_tokens(_artist_tokens(n))[1] for n in names_b]
	if not any(codes_a + codes_b):
		return True
	if not clean:
		return False
	if len(names_a) == len(names_b):
		return _names_match_codes_not_wandering(names_a, names_b, codes_a, codes_b, strict_country, spotify_first)
	# Ungleiche Zahl, Kuerzel nur auf EINER Seite: auf der anderen kann keines
	# am falschen Namen stehen; ob es fehlen darf, hat der Vergleich ueber den
	# ganzen Credit mit den Schaltern des Aufrufers schon entschieden (Urteil
	# des Stands vor der sechsten Welle). Die sechste Welle lehnte 'Above &
	# Beyond (UK)' gegen 'Above Beyond' hier fail-closed ab (Recall-Verlust;
	# Audit 04.12.2026, siebte Welle, Paket w7kl). "Kein Kuerzel" heisst: auch
	# kein Kuerzel-Wort mitten in einem Namen ('T78 UK dBL': 'dBL UK & T78'
	# passte sonst sogar streng); steht dort eines, gilt es als Anker hinter
	# den Woertern davor ('Kaspar DE Move' gegen 'Kaspar (DE) Move').
	# Als Anker zaehlt jedes Kuerzel-Wort hinter einem Namenswort, auch
	# mitten im Namen: 'Zatox [BE] Miss K8 [NL]' gegen 'Zatox BE Miss K8 NL'
	# (zwei Kuerzel gegen eines am Namensende) passte sonst nie.
	if not (_code_anchors(names_a) and _code_anchors(names_b)):
		if not _inner_code_anchors(names_b if _code_anchors(names_a) else names_a):
			return True
	anchors_a, anchors_b = _inner_code_anchors(names_a), _inner_code_anchors(names_b)
	if not all(_artist_tokens(n) for n in names_a + names_b):
		return False
	if len(anchors_a) != len(anchors_b):
		return False

	def fits(i, j):
		(ca, xa), (cb, xb) = anchors_a[i], anchors_b[j]
		short, long_ = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
		return (_country_codes_compatible(xa, xb, strict_country, spotify_first)
				and long_[len(long_) - len(short):] == short)

	return _perfect_matching(len(anchors_a), fits)


def _country_codes_compatible(xa, xb, strict_country: bool = False, spotify_first: bool = False) -> bool:
	"""Erlauben die Laenderkuerzel (_core_artist_tokens) zweier Namen
	denselben Act? Beidseitig nur gleich; einseitig nur ohne strict_country
	und — mit spotify_first — nur am Spotify-Namen (xa), nie allein am
	Shop-Namen (xb). Die eine Stelle der Richtungsregel (artist_names_match)."""
	if xa == xb:
		return True
	if strict_country or (xa and xb):
		return False
	return not (spotify_first and xb)


def _artist_tokens_match(ta: list[str], tb: list[str], strict_country: bool = False, spotify_first: bool = False) -> bool:
	if not ta or not tb:
		return False
	if ta == tb or "".join(ta) == "".join(tb) or sorted(ta) == sorted(tb):
		return True
	# Handle-Regel nur fuer ein Handle aus EINEM Wort ('itsrestricted'): mit
	# zusammengefuegten Tokens galten 'Real Life'/'Life' und 'Mike Music'/
	# 'Mike' als derselbe Act (Audit 30.11.2026, kern2 A2).
	if (len(ta) == 1 and _handle_variant(ta[0], "".join(tb))) or (len(tb) == 1 and _handle_variant(tb[0], "".join(ta))):
		return True

	(ca, xa), (cb, xb) = _core_artist_tokens(ta), _core_artist_tokens(tb)
	if not _country_codes_compatible(xa, xb, strict_country, spotify_first):
		return False
	if sorted(ca) == sorted(cb) or "".join(ca) == "".join(cb):
		return True
	if len(ta) == len(tb):
		diffs = [(x, y) for x, y in zip(ta, tb) if x != y]
		return len(diffs) == 1 and _soundalike_variant(*diffs[0])
	return False


def artists_corroborate(src_artists, cand_artists, *, strict_country: bool = False) -> bool:
	"""JEDER Quell-Artist muss unter den Kandidaten-Artists einen Match
	haben (artist_names_match). Zusaetzliche Kandidaten-Artists sind ok
	(z.B. Remixer-Credit auf der Extended) — fehlende Quell-Artists nicht.
	Leere Listen korroborieren nie. strict_country wie bei
	artist_names_match (nur der Spotify-Schritt, SP-01)."""
	srcs = [a for a in src_artists if a and str(a).strip()]
	cands = [c for c in cand_artists if c and str(c).strip()]
	if not srcs or not cands:
		return False
	return all(any(artist_names_match(s, c, strict_country=strict_country) for c in cands) for s in srcs)


# Verbinder in Shop-Artist-Credits ("A & B", "A, B and C", "A x B", "A vs B",
# "A feat. B"). Nur MIT umgebenden Leerzeichen bzw. nach Komma — "Mash&Up"
# oder "D-Block" sind Namen, keine Verbinder.
_ARTIST_CREDIT_SPLIT_RE = re.compile(
	r"\s*,\s*|\s+(?:&|and|x|vs\.?|versus|feat\.?|ft\.?|featuring|with|w/)\s+",
	re.IGNORECASE,
)


# Gast in Klammern ('Amazingblaze (feat. Jabul)'): wie 'feat.' ohne Klammer
# (Audit 30.11.2026, kern2 B5).
_ARTIST_CREDIT_GUEST_RE = re.compile(
	r"\s*[\(\[]\s*((?:feat\.?|ft\.?|featuring|with)\s+[^\(\)\[\]]+?)\s*[\)\]]",
	re.IGNORECASE,
)


def split_artist_credit(credit) -> list[str]:
	"""Zerlegt einen Shop-Artist-Credit ("Lil Texas & Gezellige Uptempo") in
	die einzelnen Artist-Namen. Einzelner Name -> einelementige Liste;
	leer/None -> leere Liste. '(feat. X)', '(ft. X)' und '(with X)' in
	Klammern sind ein Gast-Teil wie ohne Klammer."""
	if not credit or not str(credit).strip():
		return []
	parts = _ARTIST_CREDIT_SPLIT_RE.split(_ARTIST_CREDIT_GUEST_RE.sub(r" \1 ", str(credit)))

	return [p.strip() for p in parts if p and p.strip()]


def split_artist_credit_for(credit, src_artists) -> list[str]:
	"""Wie split_artist_credit, aber Quell-Artists, die selbst einen Verbinder
	tragen ("Gizmo & Mac", "Florence and the Machine"), bleiben EIN Teil.

	Spotify fuehrt ein Duo als EINEN Artist; split_artist_credit zerlegt
	"sin:port, Gizmo & Mac" in ['sin:port', 'Gizmo', 'Mac'] — fuer 'Gizmo' und
	'Mac' allein gibt es keinen Quell-Artist, der richtige Track galt als
	fremde Collab (Lauf-Log 30.11.2026: "SoundCloud: Artist passt nicht"
	bzw. "Titel passt nicht" beim richtigen Upload). Hier werden
	aufeinanderfolgende Teile, die EXAKT (normalize_artist_name) und in
	derselben Reihenfolge die Teile eines mehrteiligen Quell-Artists sind,
	wieder zu dessen Namen zusammengefuegt. Der Verbinder dazwischen wird
	nicht verglichen ("Gizmo, Mac" ist dasselbe Duo); 'Gizmo & Max',
	'Mac & Gizmo' oder ein einzelnes 'Gizmo' bleiben getrennt — und damit
	fremd. Ohne mehrteiligen Quell-Artist: genau split_artist_credit."""
	parts = split_artist_credit(credit)
	if len(parts) < 2:
		return parts
	multis = []
	for src in src_artists or []:
		if not src or not str(src).strip():
			continue
		sub = [normalize_artist_name(p) for p in split_artist_credit(src)]
		if len(sub) >= 2 and all(sub):
			multis.append((str(src).strip(), sub))
	if not multis:
		return parts
	# Laengere Quell-Artists zuerst: "A & B & C" vor "A & B".
	multis.sort(key=lambda m: len(m[1]), reverse=True)
	norm = [normalize_artist_name(p) for p in parts]
	out: list[str] = []
	i = 0
	while i < len(parts):
		for name, sub in multis:
			if norm[i:i + len(sub)] == sub:
				out.append(name)
				i += len(sub)
				break
		else:
			out.append(parts[i])
			i += 1
	return out


def artist_credit_variants(credit, src_artists) -> list[list[str]]:
	"""Die Zerlegungen eines Credits, gegen die geprueft wird: zuerst mit
	zusammengefuegten mehrteiligen Quell-Artists (split_artist_credit_for),
	dann — falls sie sich unterscheidet — die schlichte (split_artist_credit,
	die Zerlegung von vor dem 30.11.2026). Ein Credit passt, wenn EINE der
	beiden passt.

	Sind ein Duo UND seine Mitglieder einzeln Quell-Artists (['Mac', 'Gizmo',
	'Gizmo & Mac']), fasst das Zusammenfuegen 'Gizmo, Mac' immer zum Duo; ein
	Credit, der Teil fuer Teil passte, fiele sonst durch (Review 30.11.2026).
	Die schlichte Zerlegung galt schon vorher — sie lockert nichts."""
	merged = split_artist_credit_for(credit, src_artists)
	plain = split_artist_credit(credit)
	return [merged] if merged == plain else [merged, plain]


def _same_core_in_order(ta: list[str], tb: list[str]) -> bool:
	"""Gleiche Tokens in gleicher Reihenfolge, bis auf 'the' und ein
	Laenderkuerzel am Ende. ta ist der Spotify-Name, tb der Shop-Credit: das
	Kuerzel gilt nach der Richtungsregel von artist_names_match
	(spotify_first)."""
	if not ta or not tb:
		return False
	(ca, xa), (cb, xb) = _core_artist_tokens(ta), _core_artist_tokens(tb)
	return ca == cb and _country_codes_compatible(xa, xb, spotify_first=True)


def artist_credit_matches(credit, src_artists) -> bool:
	"""Passt ein Shop-Artist-Credit ("A & B") zum Quell-Track?

	Bandcamp/Blackreaper schreiben Collabs als EINEN String; gegen nur den
	Erst-Artist war das per artist_names_match nie ein Match (die Tokens des
	Zweit-Artists sind keine harmlosen Zusatz-Tokens) — der echte Track
	wurde verworfen ("Lil Texas & Gezellige Uptempo - Self Aware", 2026-09-13).

	Regeln (strikt, Audit-Lehre vom 30.08.2026):
	- der Erst-Artist (src_artists[0]) muss in einem Credit-Teil stehen,
	- JEDER Credit-Teil muss einem Quell-Artist entsprechen (kein fremder
	  Artist im Credit — das waere eine andere Collab),
	- Quell-Artists, die im Credit fehlen, sind ok (Shops listen oft weniger).
	Jeder Einzelvergleich laeuft Subset-sicher ueber artist_names_match.
	Ein Quell-Artist mit eigenem Verbinder ("Gizmo & Mac") zaehlt als EIN
	Credit-Teil (split_artist_credit_for, 30.11.2026).

	src_artists sind die Spotify-Namen, credit ist der Shop-Credit: jeder
	Vergleich laeuft mit spotify_first (Laenderkuerzel nur am Credit = anderer
	Act, Audit 04.12.2026, vierte Welle, Paket lk: 'dBL (UK) - Faith' bei
	Hardtunes fuer Spotify 'DBL - Faith')."""
	srcs = [a for a in (src_artists or []) if a and str(a).strip()]
	if not credit or not str(credit).strip() or not srcs:
		return False
	primary = srcs[0]
	# Ungeteilt zuerst: "and"/"x"/"&" koennen Teil EINES Namens sein
	# ("Florence and the Machine") — passt der ganze Credit zum Erst-Artist,
	# ist er kein Collab-Credit. Ein Credit MIT Verbinder muss dabei exakt
	# der Erst-Artist sein (gleiche Tokens, gleiche Reihenfolge): ungeteilt
	# per artist_names_match galten 'Benefice & KS' fuer 'Benefice' und
	# 'Gizmo & Max' fuer 'Gizmo & Mac' als passend (Audit 30.11.2026,
	# utils.py:716). Echte Collabs laufen Teil fuer Teil durch die Schleife.
	# Harmlos bleiben dabei 'The' und ein Laenderkuerzel am Ende ('The Chase
	# & Status', Audit 30.11.2026) — das Kuerzel nach der
	# Richtungsregel: 'Above & Beyond (NL)' nur, wenn Spotify es auch fuehrt.
	if len(split_artist_credit(credit)) <= 1:
		if artist_names_match(primary, credit, spotify_first=True):
			return True
	elif any(
		_same_core_in_order(tp, tc)
		for tp in _artist_token_variants(primary) for tc in _artist_token_variants(credit)
	):
		return True
	for parts in artist_credit_variants(credit, srcs):
		if len(parts) < 2:
			continue
		if not any(artist_names_match(primary, p, spotify_first=True) for p in parts):
			continue
		if all(any(artist_names_match(s, p, spotify_first=True) for s in srcs) for p in parts):
			return True
	return False


def mmss_to_sec(t):
	try:
		if isinstance(t, int):
			return int(t / 1000)
		if ":" in t:
			m, s = t.strip().split(":")
			return int(m) * 60 + int(s)
	except:
		pass
	return None


# ==============================
# TITEL-BEREINIGUNG
# ==============================

# Qualifier eines Titels: Inhalt runder/eckiger Klammern und die Segmente
# hinter einem Trenner (" - ", " – ", " — ", "|"). Nur dort stehen Mix-Art,
# Remix und Fassung — im Haupttitel sind 'Radio', 'Pitch', 'Single' oder
# 'Original' Titelwoerter ('Radio Silence', 'Pitch Black', Audit 30.11.2026).
_TITLE_BRACKET_RE = re.compile(r"[\(\[]([^\(\)\[\]]*)[\)\]]")
_TITLE_SEGMENT_RE = re.compile(r"\s+[-–—]\s+|\s*\|\s*")

_REMIX_KEY_PATTERN = r"remix|rmx|bootleg|rework|vip|flip"
_REMIX_KEYS_ALL = frozenset(_REMIX_KEY_PATTERN.split("|"))
# Mix-Woerter im Remixer-Namen ('MBK Extended Remix' -> 'mbk'). 'dub',
# 'live' und 'vip' bleiben stehen: 'Mike Dub Remix' ist eine andere Fassung
# als 'Mike Remix' (Audit 30.11.2026, utils.py:994).
_REMIX_AUTHOR_NOISE = frozenset({"extended", "club", "original", "radio", "official", "mix", "edit", "version"})


def _word_re(phrase: str) -> str:
	"""Regex fuer eine Wortfolge als GANZE Woerter im normalisierten Text."""
	return r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])"


def title_pieces(title: str, *, bare: bool = False) -> list[tuple[str, str]]:
	"""Zerlegt einen rohen Titel in Stuecke (art, text) in Lesereihenfolge:
	'body' (vor dem ersten Trenner), 'bracket' (Klammerinhalt) und 'segment'
	(hinter " - " bzw. "|"). Klammern werden zuerst herausgeloest, ein " - "
	IN einer Klammer trennt also nichts. Verschachtelte Klammern werden von
	innen nach aussen gelesen: 'Fire (Ran-D Remix (Extended))' ergibt die
	Klammern 'Ran-D Remix' und 'Extended' (Audit 30.11.2026, kern2 B2).
	Oeffentlich seit kern2 B12; _title_pieces bleibt als Alias.

	Ausnahme: ein Laenderkuerzel in Klammern direkt hinter einem Namen in
	einem Remix-/Edit-Zusatz gehoert zum Namen und bleibt dort stehen
	('Faith - Rein (NL) Remix' -> 'Rein NL Remix', nicht 'Rein Remix' +
	Stueck 'NL'; _remixer_country_codes). bare=True: der ganze Text ist ein
	Mix-Name (Beatport 'Rein (NL) Extended Remix'), auch sein Hauptteil ist
	ein Zusatz."""
	if not title:
		return []
	title = _remixer_country_codes(title, bare=bare)
	return [(kind, " ".join(text.split())) for _, _, kind, text in _title_piece_spans(title)]


def _title_piece_spans(title: str) -> list[tuple[int, int, str, str]]:
	"""Die Zerlegung von title_pieces mit Lage im Titel: (anfang, ende, art,
	roher text) in Lesereihenfolge, leere Stuecke ausgelassen. Ohne die
	Kuerzel-Ausnahme (die braucht diese Lage selbst)."""
	found = []

	def _take(m):
		found.append((m.start(), 0, m.end(), "bracket", m.group(1)))
		return " " * len(m.group(0))

	rest, prev = title, None
	while rest != prev:
		prev, rest = rest, _TITLE_BRACKET_RE.sub(_take, rest)
	pos = 0
	for i, m in enumerate(list(_TITLE_SEGMENT_RE.finditer(rest)) + [None]):
		end = m.start() if m else len(rest)
		found.append((pos, 1, end, "body" if i == 0 else "segment", rest[pos:end]))
		if m:
			pos = m.end()
	found.sort(key=lambda f: (f[0], f[1]))
	return [(start, end, kind, text) for start, _, end, kind, text in found if text.strip()]


_title_pieces = title_pieces



def _plain_token(tok: str) -> str:
	return re.sub(r"[^a-z0-9]", "", tok)


def _strip_trailing_noise(toks: list[str]) -> list[str]:
	"""Mix-Woerter und '-' am ENDE abstreifen ('Mike Extended' -> 'Mike',
	'Ran-D Remix - Extended Mix' -> 'Ran-D Remix'). Nur am Ende: 'Radio
	Killer' und 'Club Dogo' sind Namen (Audit 30.11.2026)."""
	toks = list(toks)
	while toks and (not _plain_token(toks[-1]) or _plain_token(toks[-1]) in _REMIX_AUTHOR_NOISE):
		toks.pop()
	return toks


_REMIX_BY_RE = re.compile(r"^(?:remix(?:ed)?|rmx)\s+by\s+(.+)$")
_REMIX_PROMO_TAIL_RE = re.compile(r"(?:\s+(?:free\s+(?:download|dl)|out\s+now|premiere))+$")


def _strip_promo_tail(low: str) -> str:
	"""Werbe-Anhang am Ende abstreifen ('remix free dl' -> 'remix'), auch
	hinter Mix-Woertern ('tom remix out now extended mix' -> 'tom remix');
	ohne Anhang bleibt der Text unveraendert (kern2 A4)."""
	while True:
		core = " ".join(_strip_trailing_noise(low.split()))
		cut = _REMIX_PROMO_TAIL_RE.sub("", core)
		if cut == core:
			return low
		low = cut



def _qualifier_remix_author(text: str):
	"""Remixer EINES Qualifiers ('Mbk Heem Remix' -> 'mbk heem'), sonst None.
	Ein namenloser Remix ('Remix', 'VIP') ergibt ebenfalls None.

	Mix-Woerter hinter dem Remix-Wort stoeren nicht ('Ran-D Remix - Extended
	Mix', 'Tom Remix Edit'), Mix-Woerter direkt davor auch nicht
	('Mike Extended Remix' -> 'mike'); 'Remix by Tom' / 'Remixed by Tom' ->
	'tom'; ein Possessiv faellt weg ("Tiësto's Remix" -> 'tiësto')."""
	low = " ".join((text or "").lower().split()).strip("()[]- ").strip()
	# Werbe-Anhang am Ende ('Tom Remix FREE DOWNLOAD', 'Out Now', 'Premiere')
	# verdeckte das Remix-Wort, der Remix galt als Original (Audit
	# 30.11.2026, kern2 A4).
	low = _strip_promo_tail(low)
	m = _REMIX_BY_RE.match(low)
	if m:
		toks = _strip_trailing_noise(m.group(1).split())
		return " ".join(toks) or None
	toks = _strip_trailing_noise(low.split())
	if len(toks) < 2 or _plain_token(toks[-1]) not in _REMIX_KEYS_ALL:
		return None
	toks = _strip_trailing_noise(toks[:-1])
	# 'Extended EPICX Remix' wie 'EPICX Extended Remix' (Beatport schreibt
	# beides): ein fuehrendes 'Extended' vor einem Namen ist die Mix-Art,
	# nicht Teil des Remixers (Audit 04.12.2026, BP-E5).
	# Nur 'extended': 'Radio Killer'/'Club Dogo' sind Namen (s.o.).
	if len(toks) > 1 and _plain_token(toks[0]) == "extended":
		toks = toks[1:]
	if toks:
		toks[-1] = re.sub(r"['’]s$", "", toks[-1])
	author = " ".join(toks).strip()
	return author or None


def _is_nameless_remix(text: str) -> bool:
	"""Qualifier nur aus Remix-Wort und Mix-Woertern ('Remix', 'VIP Mix',
	'Extended Remix')."""
	# Ueber _plain_token wie der Remixer-Name: '(V.I.P.)' ist ein namenloses
	# VIP (Audit 30.11.2026, kern2 A1).
	# Werbe-Anhang zaehlt nicht: '- Remix FREE DL' ist ein namenloser Remix
	# (Audit 30.11.2026).
	toks = [_plain_token(tok) for tok in _strip_promo_tail(normalize(text)).split()
			if tok not in _REMIX_AUTHOR_NOISE]
	return len(toks) == 1 and toks[0] in _REMIX_KEYS_ALL


# Ein Remix-Wort irgendwo im Qualifier ('Tom Remix 2024', 'Rework 2024');
# 'V.I.P.' mit Punkten wie 'VIP' (Audit 30.11.2026, kern2 A1).
_ANY_REMIX_WORD_RE = re.compile(r"(?<![a-z0-9])(?:remix(?:ed)?|rmx|bootleg|re\s?work|re\s?mix|v\.?i\.?p\.?|flip)(?![a-z0-9])")

_TRAILING_REMIX_WORD_RE = re.compile(_ANY_REMIX_WORD_RE.pattern + r"(?:\s+\d+)*$")
# Kennung eines Remixes, dessen Remixer sich nicht lesen laesst.
_UNKNOWN_REMIX = "\x00"


def _remixer_name(author: str) -> str:
	"""Remixer roh (kleingeschrieben) fuer artist_names_match — die Umschrift
	'Özcan'/'Oezcan' braucht den Umlaut; '' wenn nichts uebrig
	bleibt."""
	return author.strip() if normalize(author) else ""


def _remix_qualifiers(text: str, bare: bool = False) -> list[str]:
	"""Remixer aller Remix-Qualifier eines Titels, normalisiert und ohne
	Mix-Woerter; '' steht fuer einen namenlosen Remix ('(Remix)', '(VIP)').
	Ein Qualifier mit Remix-Wort, aus dem sich kein Remixer lesen laesst
	('Tom Remix 2024', 'Rework 2024'), zaehlt als UNBEKANNTER Remix
	(_UNKNOWN_REMIX + Text): er passt nur zum wortgleichen Qualifier. Frueher
	zaehlte er gar nicht als Remix, und Bandcamp ersetzte 'Fire' durch den
	fremden Remix (Audit 30.11.2026).
	bare=True: der ganze Text ist ein Mix-Name, auch sein Teil vor einer
	Klammer (Beatport 'Mbk Heem Remix', 'Ran-D Remix (Extended)', Audit
	30.11.2026, Nachtrag 1)."""
	if not text:
		return []
	out = []
	for kind, part in _title_pieces(text, bare=bare):
		if kind == "body" and not bare:
			continue
		author = _qualifier_remix_author(part)
		name = _remixer_name(author) if author is not None else None
		if name:
			out.append(name)
		elif author is not None or _is_nameless_remix(part):
			out.append("")
		elif _is_unknown_remix(part, in_bracket=(kind == "bracket")):
			out.append(_UNKNOWN_REMIX + _split_glued_numbers(normalize(part)))
	return out


def _is_unknown_remix(part: str, in_bracket: bool) -> bool:
	"""Remix-Wort in einer Klammer ('(Tom Remix 2024)') — in einem Segment
	nur am Ende, hoechstens mit Zahl dahinter ('Fire - Rework 2024'): ein
	Segment kann der Titel selbst sein ('Artist - VIP Lounge',
	'Artist - Flip The Switch')."""
	# 'Remix2024' wie 'Remix 2024' (kern3 C1).
	t = _split_glued_numbers(normalize(part))
	if in_bracket:
		return bool(_ANY_REMIX_WORD_RE.search(t))
	return bool(_TRAILING_REMIX_WORD_RE.search(_strip_promo_tail(t)))


def mix_name_is_remix(mix_name: str) -> bool:
	"""Ist ein nackter Mix-Name (Beatport 'Ran-D Extended Rmx') ein Remix?
	Dieselbe Erkennung wie remix_status_matches — frueher per Teilstring aus
	REMIX_KEYS, das 'rmx' nicht kannte (Audit 30.11.2026)."""
	return bool(_remix_qualifiers(mix_name or "", bare=True))


def _remixers_match(src: list[str], cand: list[str], spotify_first: bool = False,
					strict_country: bool = False) -> bool:
	"""Dieselben Remixer auf beiden Seiten, jeder als GANZER Name
	(artist_names_match) — kein Teilstring: 'Ian' ist nicht 'Brian', 'MBK'
	nicht 'Mbk Heem' (Audit 30.11.2026, utils.py:994/1005/1016). Namenlos
	passt nur zu namenlos, ein unbekannter Remix nur zum wortgleichen.
	spotify_first=True: `src` sind die Spotify-Remixer, die Richtungsregel
	fuer Laenderkuerzel gilt wie bei artist_names_match ('dBL UK Remix' ist
	fuer Spotify 'DBL Remix' ein anderer Remixer; Audit 04.12.2026).
	strict_country=True (Spotify-Schritt): ein Kuerzel zaehlt nur, wenn es
	auf BEIDEN Seiten gleich ist, wie dort beim Artist ('dBL UK Remix' ist
	nicht 'DBL Remix' und umgekehrt; Audit 04.12.2026, fuenfte Welle, rk)."""
	if len(src) != len(cand):
		return False
	rest = list(cand)
	for name in src:
		for i, other in enumerate(rest):
			if name.startswith(_UNKNOWN_REMIX) or other.startswith(_UNKNOWN_REMIX):
				same = name == other
			else:
				same = (not name and not other) or bool(
					name and other and artist_names_match(
						name, other, strict_country=strict_country, spotify_first=spotify_first))
			if same:
				del rest[i]
				break
		else:
			return False
	return True


def extract_remix_author(text: str):
	"""Remixer aus dem Titel ('Fire - Mike Remix' -> 'mike'), sonst None.

	Gesucht wird in JEDEM Qualifier (Klammer oder Segment hinter " - "/"|"),
	der letzte gewinnt. Frueher nur ganz am Titelende: hinter '[FREE DL]' oder
	'(Extended Mix)' wurde ein Remix nicht erkannt (Audit 30.11.2026,
	utils.py:1003). Namenlose Remixe ('(Remix)') und ein Titel ohne Trenner
	('Fire Remix') ergeben None."""
	if not text:
		return None
	for kind, part in reversed(_title_pieces(text)):
		if kind == "body":
			continue
		author = _qualifier_remix_author(part)
		if author:
			return author
	return None


def spotify_is_remix(title: str) -> bool:
	return extract_remix_author(title) is not None


_VERSION_FLAG_RES = [(k, re.compile(_word_re(k))) for k in VERSION_KEYWORDS]


def extract_version_flags(title: str) -> set:
	"""Versions-Flags (Nightcore/Sped Up/Slowed ...) als GANZE Woerter —
	'Reverberation' traegt kein 'reverb' (Audit 30.11.2026, beatport.py:648)."""
	if not title:
		return set()
	t = normalize(title)
	return {k for k, rx in _VERSION_FLAG_RES if rx.search(t)}


# ==============================
# CONTENT-VARIANTE (Instrumental / Acapella)
# ==============================
# Instrumental und Acapella sind KEINE Laengen-Upgrades, sondern eigenstaendige
# Versionen (Vocals entfernt bzw. nur Vocals). Diese Achse ist unabhaengig von
# Remix UND Mix-Typ und verlangt EXAKTE Gleichheit: ein Vocal-Track darf nie
# durch ein Instrumental ersetzt werden — und umgekehrt.
CONTENT_VARIANT_KEYWORDS = {
	"instrumental": ("instrumental",),
	"acapella": ("acapella", "acappella", "a cappella", "a capella"),
}
# Ganze Woerter (Mehrzahl erlaubt): 'Instrumentalist' ist kein Instrumental
# (Audit 30.11.2026, Nachtrag 2).
_CONTENT_VARIANT_RES = {
	canonical: re.compile("|".join(
		r"(?<![a-z0-9])" + re.escape(normalize(n)) + r"s?(?![a-z0-9])" for n in needles))
	for canonical, needles in CONTENT_VARIANT_KEYWORDS.items()
}


def extract_content_variants(text: str) -> set:
	"""Liefert die im Text vorkommenden Content-Varianten ({'instrumental'},
	{'acapella'} oder leer). Ganze Woerter auf dem normalisierten Text."""
	if not text:
		return set()
	t = normalize(text)
	return {canonical for canonical, rx in _CONTENT_VARIANT_RES.items() if rx.search(t)}


def content_variant_matches(spotify_title: str, shop_text: str) -> bool:
	"""True, wenn der Instrumental/Acapella-Status zwischen Spotify und Shop
	identisch ist. Vocal (kein Marker) matcht nur Vocal, Instrumental nur
	Instrumental, Acapella nur Acapella."""
	return extract_content_variants(spotify_title) == extract_content_variants(shop_text)


# ==============================
# RECORDING-VARIANTE (Live / Acoustic / Remaster ...)
# ==============================
# Wie die Content-Variante eine eigene Achse: Live/Acoustic/Demo/Remaster sind
# eigenstaendige Aufnahmen, NICHT "derselbe Mix, nur laenger". Wird v.a. von der
# Spotify-eigenen Suche genutzt (Spotify ist voll davon). Wort-Grenzen-Match auf
# dem rohen, kleingeschriebenen Titel — NICHT normalize, damit "live" nicht in
# "alive" matcht und Apostrophe/Bindestriche ("Taylor's Version") erhalten bleiben.
_RECORDING_VARIANT_PATTERNS = {
	"live":       r"\blive\b",
	"acoustic":   r"\bacoustic\b|\bunplugged\b",
	"demo":       r"\bdemo\b",
	"remaster":   r"\bremaster(?:ed)?\b",
	"mono":       r"\bmono\b",
	"rerecord":   r"\bre[-\s]?recorded\b|\btaylor'?s version\b",
	"orchestral": r"\borchestral\b",
}


def extract_recording_variants(text: str) -> set:
	"""Liefert die Recording-Varianten ({'live'}, {'acoustic'} ...) im Titel.
	Wort-Grenzen-Match auf rohem lower-Text (kein normalize)."""
	if not text:
		return set()
	low = text.lower()
	return {k for k, pat in _RECORDING_VARIANT_PATTERNS.items() if re.search(pat, low)}


# Kanonische Mix-Typen für Kompatibilitätsprüfung.
# Reihenfolge: laengste zuerst, damit "extended mix" vor "extended" matched.
_MIX_TYPE_PATTERNS = [
	# Langfassung einer anderen Mix-Art zuerst: 'Extended Club Mix' ist ein
	# Club Mix, 'Floorfiller Extended Mix' ein Floorfiller — sonst scheiterte
	# das Upgrade Club Mix -> Extended Club Mix (Audit 30.11.2026).
	("club",      ["extended club", "club extended"]),
	("floorfiller", ["extended floorfiller", "floorfiller extended"]),
	# Extended-artige (lang)
	("extended",  ["extended mix", "extended version", "extended"]),
	# Club-artige (lang)
	("club",      ["club mix", "club version", "club edit"]),
	# DJ-Friendly (lang, Beatport-spezifisch). 'DJ Mix' gehoert NICHT dazu:
	# das ist die gemixte (gekuerzte) Compilation-Fassung, eine andere Fassung
	# und keine Langfassung (Audit 30.11.2026, utils.py:847; vgl.
	# core/library_index.py).
	("dj",        ["dj friendly", "dj edit"]),
	# Floorfiller (lang)
	("floorfiller", ["floorfiller mix"]),
	# Allgemeine Langfassung ('Long Version', 'Full Version'): ohne eigenen
	# Mix-Typ liess sie jedes Ziel zu, seit 'long'/'full' aus dem Basistitel
	# fallen (B6/B10) — eine Long Version wurde gegen Club Mix, Floorfiller
	# oder Radio Edit getauscht (Audit 30.11.2026).
	("long",      ["long version", "long mix", "long edit", "full version", "full mix", "full length"]),
	# Original (Standard-Länge). 'Main Mix'/'Main Version' ist dieselbe
	# Standardfassung (gewollt, 02.12.2026): vorher Mix-Typ
	# None, '(Main Mix) - Radio Edit' galt als schlichter Radio Edit und nahm
	# einen laengeren Radio Edit, '(Original Mix) - Radio Edit' nicht.
	("original",  ["original mix", "original version", "original", "main mix", "main version"]),
	# Radio/Short (kurz)
	# 'Spotify Edit' = Radio Edit (Audit 04.12.2026, KT-04/BP-01).
	("radio",     ["radio edit", "radio mix", "radio version", "spotify edit", "radio"]),
	("short",     ["short mix", "short edit", "short", "cut", "single"]),
]
# Als GANZE Woerter: 'cut' steckt in 'Haircut', 'radio' in 'Radioactive'
# (Audit 30.11.2026).
_MIX_TYPE_RES = [
	(canonical, [re.compile(_word_re(p)) for p in patterns])
	for canonical, patterns in _MIX_TYPE_PATTERNS
]

# Mix-Typen die als "lang" gelten
_LONG_MIX_TYPES = {"extended", "club", "dj", "floorfiller", "long"}
# Mix-Typen die als "kurz" gelten
_SHORT_MIX_TYPES = {"radio", "short"}


def extract_mix_type(text: str) -> str | None:
	"""Extrahiert den kanonischen Mix-Typ aus Titel oder Mix-Name.
	Returns: 'extended', 'club', 'dj', 'floorfiller', 'long', 'original', 'radio', 'short' oder None.

	Gesucht wird zuerst in den Klammern, dann in Segmenten hinter " - "/"|"
	und im Haupttitel. Ein Segment bzw. der Haupttitel zaehlt ganz, wenn er
	eine Mix-Angabe ist (endet auf Mix/Edit/Version oder traegt ein
	Remix-Wort: 'Radio Edit', 'Extended Club Mix', 'Mike Extended Remix'),
	sonst nur eine Mix-Art ganz am Ende ('Fire - Extended') oder ein Treffer,
	der selbst auf Mix/Edit/Version endet, auch mit Anhang ('Fire - Extended
	Mix 2024', '... FREE DL', kern2 A3). Ein Titelwort
	('Extended Play', 'Radio Silence', 'Club Tropicana' — auch als Segment
	'Artist - Radio Silence') ist keine Mix-Art: 'Extended Play' galt als
	Extended und verlor so das Upgrade auf den Extended Club Mix, seit der
	als Club Mix zaehlt (Audit 30.11.2026).
	"""
	if not text:
		return None
	pieces = _title_pieces(text)
	brackets = " | ".join(normalize(part) for kind, part in pieces if kind == "bracket")
	for canonical, patterns in _MIX_TYPE_RES:
		for rx in patterns:
			if rx.search(brackets):
				return canonical
	others = [normalize(part) for kind, part in pieces if kind != "bracket"]
	for canonical, patterns in _MIX_TYPE_RES:
		for rx in patterns:
			for t in others:
				whole = bool(_MIX_GENERIC_TAIL_RE.search(t) or _ANY_REMIX_WORD_RE.search(t))
				# Ein Treffer, der selbst eine vollstaendige Mix-Angabe ist
				# ('Extended Mix'), zaehlt auch mit Anhang ('Fire - Extended Mix
				# 2024', '... FREE DL'): vorher ergab das None, und die lange
				# Quelle liess Radio Edit und Club Mix zu (Audit 30.11.2026,
				# kern2 A3). Ein Einzelwort ('Extended Play') bleibt Titelwort.
				if any(whole or m.end() == len(t) or m.group(0).split()[-1] in _GENERIC_MIX_TOKENS
						for m in rx.finditer(t)):
					return canonical

	return None


_MIX_GENERIC_TAIL_RE = re.compile(r"(?:\s+(?:mix|edit|version))+$")


def mix_types_compatible(sp_mix: str | None, bp_mix: str | None) -> bool:
	"""Prüft ob der Beatport-Mix ein gueltiges Upgrade für den Spotify-Mix ist.

	Regeln:
	- Gleicher Mix-Typ: OK (z.B. extended == extended)
	- Spotify kurz/original/None + Beatport lang: OK (das ist ja das Upgrade)
	- Spotify lang + Beatport kurz/original: NICHT OK (Downgrade)
	- Spotify extended + Beatport original: NICHT OK (kuerzere Version)
	- Spotify lang + Beatport ANDERE lange Mix-Art: NICHT OK — Extended und
	  Club Mix sind oft musikalisch verschiedene Fassungen, ein vorhandener
	  Extended wurde gegen den Club Mix getauscht und umgekehrt (Audit
	  30.11.2026, Nachtrag 4).
	"""
	# Beide unbekannt oder gleich: OK
	if sp_mix == bp_mix:
		return True

	# Die allgemeine Langfassung ('Long Version') passt zum Extended und zum
	# Original Mix (so schon in stand1 bei Spotify/Beatport), nicht zu einer
	# benannten anderen Mix-Art wie Club Mix.
	if sp_mix == "long" and bp_mix in ("extended", "original"):
		return True

	# Spotify ist schon lang: nur dieselbe Mix-Art (oben) ist OK
	if sp_mix in _LONG_MIX_TYPES:
		return False

	# Beatport ist lang (extended/club/dj/floorfiller): OK als Upgrade
	if bp_mix in _LONG_MIX_TYPES:
		return True

	# Spotify ist kurz, Beatport ist original oder None: OK (laenger als Radio Edit)
	if sp_mix in _SHORT_MIX_TYPES and bp_mix in ("original", None):
		return True

	# Spotify hat keinen Mix-Typ, Beatport hat einen: akzeptieren
	if sp_mix is None:
		return True

	# Alles andere: inkompatibel
	return False


_NUMERIC_TOKEN_RE = re.compile(r"\d[a-z0-9.]*")


def numeric_tokens(text: str) -> frozenset:
	"""Zahlen-Tokens des normalisierten Texts, jeweils ab der ERSTEN Ziffer
	('2k26', '2.0', '2024', '2'; 'no.1' und 'no. 1' ergeben beide '1',
	'mk2' -> '2'). Abschliessende Punkte zaehlen nicht ('2.' -> '2')."""
	return frozenset(
		tok for tok in (m.group(0).rstrip(".") for m in _NUMERIC_TOKEN_RE.finditer(normalize(text)))
		if tok
	)


def numeric_tokens_match(a: str, b: str) -> bool:
	"""Zahlen-Tokens sind identitaetsrelevant: 'Mindcontroller 2k26' und
	'Mindcontroller 2k20' sind ANDERE Tracks, obwohl token_sort_ratio sie mit
	94,7 als gleich wertet (Spotify-Swap 11.10.2026). Beide Seiten muessen
	dieselbe Zahlen-Menge tragen — fehlt eine Zahl auf einer Seite
	('Toxic 2k20' vs 'Toxic'), ist es ebenfalls kein Match (Praezision vor
	Recall). Auf clean_base_title-Ergebnisse anwenden, damit Mix-Woerter und
	feat-Credits vorher weg sind. ACHTUNG: Klammerinhalte entfernt
	clean_base_title NICHT (nur die Mix-Woerter darin) — eine Jahreszahl wie
	'(2024 Remaster)' bleibt also Token und muss auf beiden Seiten stehen;
	SoundCloud behandelt Klammer-Qualifier deshalb gesondert
	(SoundCloudSearch._numbers_ok)."""
	return numeric_tokens(a) == numeric_tokens(b)


# Mix-/BAD-Woerter als GANZE Wortfolgen, laengste zuerst ('radio edit' vor
# 'radio').
_MIX_STRIP_RE = re.compile("|".join(
	_word_re(p) for p in sorted({normalize(w) for w in MIX_WORDS + BAD_PARTS}, key=len, reverse=True)
))
# Mix-Angabe ohne Klammer/Trenner am Titelende ('Fire Extended Mix').
_TRAILING_MIX_RE = re.compile(
	r"(?:^|\s+)(?:(?:original|extended|club|radio|floorfiller|dj)\s+(?:mix|edit|version)|free\s+(?:download|dl))$"
)
_GENERIC_MIX_TOKENS = frozenset({"mix", "edit", "version"})
# Mix-Woerter, die nur in einer Mix-Angabe fallen (kern2 B6/B8/B10).
_MIX_SPEC_WORDS = frozenset({"club", "floorfiller", "full", "long"})
# Namenlose Fassungs-Woerter (02.12.2026): same_version kennt sie ueber
# _EDIT_NAME_NOISE als namenlos ('Album Version', 'Video Edit', 'Main Mix'),
# clean_base_title streicht sie ueber _nameless_spec_words — EINE Liste fuer
# beide. Nicht dabei, fail-closed: 'clean'/'explicit'/'dirty' (zensierte
# Fassung) und 'dj'/'friendly' ('DJ Mix' ist die Compilation-Fassung).
_NAMELESS_SPEC_WORDS = frozenset({"album", "main", "official", "stereo", "video"})
# "Main Mix"/"Main Version" ist die Standardfassung wie "Original Mix": nur
# beim Kandidaten KEINE Sperre (gewollt, 02.12.2026; Beatport
# fand zu "Kick Back"/"Radio Edit" den einzigen Mix "Main Mix" nicht mehr).
_STANDARD_SPEC_WORDS = frozenset({"main"})

# 'FREE DOWNLOAD:' vor dem Titel (SoundCloud), Audit 30.11.2026.
_LEADING_FREE_RE = re.compile(r"^free\s+(?:download|dl)\s+(?=\S)")
# Qualifier, der auf ein Mix-/BAD-Wort endet ('Hardstyle Edit', 'Mix Cut').
_MIX_END_RE = re.compile(r"(?:" + _MIX_STRIP_RE.pattern + r"|" + _word_re("mix") + r")$")
# Remaster-Zusatz in einem Qualifier (KT-02/KT-03, Audit 04.12.2026):
# 'remastered'/'re mastered'/'re master' wird zu 'remaster' vereinheitlicht.
_REMASTERED_RE = re.compile(r"(?<![a-z0-9])re\s?master(?:ed)?(?![a-z0-9])")
_REMASTER_WORD_RE = re.compile(r"(?<![a-z0-9])remaster(?![a-z0-9])")


def _nameless_spec_words(t: str) -> list[str] | None:
	"""Namenlose Fassungs-Woerter (_NAMELESS_SPEC_WORDS) eines normalisierten
	Qualifiers, der auf Mix/Edit/Version endet oder eine lange Mix-Art traegt
	('album extended', 'extended video') und sonst nur aus solchen Woertern,
	Mix-/BAD-Woertern und Zahlen besteht ('album version', 'official video
	edit', 'extended album version' -> ['album'] ...); sonst None. 'Video
	Game Edit', 'Main Stage Mix' (Name) und ein Einzelwort ohne Mix-Wort
	('Video', 'Album') ergeben None (02.12.2026).

	Aendert das Streichen den Mix-Typ, bleibt das Wort (None): 'Long Album
	Version' hat keinen Mix-Typ, 'Long Version' ist eine Long Version —
	gestrichen wurde sie gegen Club Mix/Radio Edit getauscht
	(02.12.2026)."""
	mix = extract_mix_type("x (" + t + ")")
	if not _MIX_GENERIC_TAIL_RE.search(t) and mix not in _LONG_MIX_TYPES:
		return None
	rest = [tok for tok in _MIX_STRIP_RE.sub(" ", t).split() if tok not in _MIX_SPEC_WORDS]
	if not all(tok in _NAMELESS_SPEC_WORDS or tok in _GENERIC_MIX_TOKENS or tok.replace(".", "").isdigit()
			for tok in rest):
		return None
	words = [tok for tok in rest if tok in _NAMELESS_SPEC_WORDS]
	kept = " ".join(tok for tok in t.split() if tok not in _NAMELESS_SPEC_WORDS)
	kept_mix = extract_mix_type("x (" + kept + ")")
	# 'Main Mix' ist Mix-Typ original; ohne 'main' bleibt 'Mix' (None) — das
	# ist dieselbe Standardfassung, kein anderer Mix-Typ.
	if mix == "original" and kept_mix is None and set(words) <= _STANDARD_SPEC_WORDS:
		kept_mix = mix
	if not words or kept_mix != mix:
		return None
	return words


def _nameless_spec_set(title: str) -> set[str]:
	"""Alle namenlosen Fassungs-Woerter aus den Qualifiern (nicht dem
	Haupttitel) eines rohen Titels."""
	out = set()
	for kind, part in _title_pieces(title):
		if kind != "body":
			out.update(_nameless_spec_words(normalize(part)) or ())
	return out


def _symbol_letters(title: str) -> str:
	"""Symbol statt Buchstabe ist dieselbe Schreibweise: '$' und '!' zwischen
	Buchstaben ('Ca$h', 'Sh!t'), ein freistehendes '@' ('Love @ First
	Sight'). normalize machte daraus ein Leerzeichen bzw. nichts, und der
	Wortvergleich (base_title_ratio) wertete denselben Titel mit 0."""
	title = re.sub(r"(?<=[A-Za-z])\$(?=[A-Za-z])", "s", title)
	title = re.sub(r"(?<=[A-Za-z])!(?=[A-Za-z])", "i", title)
	return re.sub(r"(?<!\S)@(?!\S)", "at", title)


# Laenderkuerzel direkt hinter dem Namen eines Credits ohne Klammer ('feat.
# Miss K8 (UA)'): gehoert zum Credit. Nur zwei GROSSE Buchstaben aus dieser
# Liste — '(RAW)'/'(VIP)'/'(DUB)', '(GER)' oder '(ua)' bleiben Titel-Zusatz;
# Kuerzel mit Fassungs-Bedeutung ('DJ', 'TV', 'ID', 'AI', 'MV', 'VA') fehlen
# bewusst (fail-closed, 02.12.2026).
_CREDIT_COUNTRY_CODES = (
	"AR", "AT", "AU", "BE", "BG", "BR", "BY", "CA", "CH", "CL", "CN", "CO", "CZ", "DE", "DK",
	"EE", "ES", "FI", "FR", "GB", "GR", "HK", "HR", "HU", "IE", "IL", "IS", "IT", "JP", "KR",
	"LT", "LV", "MX", "NL", "NO", "NZ", "PL", "PT", "RO", "RS", "RU", "SE", "SG", "SI", "SK",
	"TR", "TW", "UA", "UK", "US", "ZA",
)
_CREDIT_WORD = r"(?:(?:featuring|feat|ft)\b\.?\s+|w\s*/\s*)"
# Der Credit selbst: eine eigene Klammer '(feat. X)'/'[feat. X]' (der Name
# darf Laenderkuerzel-Klammern tragen: '(feat. Miss K8 (UA))'; jede andere
# innere Klammer laesst den Credit stehen, 02.12.2026), sonst
# 'feat. X'/'w/ X' bis zur naechsten Klammer, ' - ' oder '|' — auch mitten in
# einer Klammer ('(Original Mix feat. X)') und am Titelanfang (ein Segment
# nur aus 'feat. Enfor' ist leer, wie in seekfix1; SoundCloud nimmt es als
# Credit-Segment). Vorher fiel ab dem Credit ALLES bis zum
# Titelende: '(feat. X) (Uptempo)' war 'kick back' und die andere Fassung ein
# Fund (02.12.2026). Vorlage: bandcamp.py _CREDIT_RE.
_CREDIT_CC = r"(?-i:" + "|".join(_CREDIT_COUNTRY_CODES) + r")"
# Zeichen eines Credit-Namens: keine Klammer und kein Trenner, hinter dem ein
# Zusatz stehen kann ('/', ':', '{..}', '<<..>>', Gedankenstrich ohne
# Leerzeichen, '|'). Steht einer davon im Credit, laesst die Regel den Credit
# fail-closed stehen ('feat. X / Uptempo' war 'kick back', 02.12.2026).
_CREDIT_NAME = r"[^()\[\]{}|/:\u00ab\u00bb\u2013\u2014]"
_CREDIT_RE = re.compile(
	r"\s*\(\s*" + _CREDIT_WORD + r"(?:" + _CREDIT_NAME + r"|\(" + _CREDIT_CC + r"\))*\)"
	r"|\s*\[\s*" + _CREDIT_WORD + r"(?:" + _CREDIT_NAME + r"|\[" + _CREDIT_CC + r"\])*\]"
	r"|(?:^|\s+)" + _CREDIT_WORD + _CREDIT_NAME + r"*?"
	r"(?:\s*\(" + _CREDIT_CC + r"\))?"
	r"(?=\s*[()\[\]|]|\s+[-–—]\s|\s*$)",
	re.IGNORECASE,
)
# 'w/o' / 'w/out' ist "without", kein 'w/'-Credit ('Life w/o You').
_WITHOUT_RE = re.compile(r"\bw/o(?:ut)?\b", re.IGNORECASE)

# Laenderkuerzel-Klammer direkt hinter einem Namen ('Rein (NL)', 'dBL [UK]',
# auch ohne Leerzeichen 'Rein(NL)'): nur die Kuerzel der Credit-Liste, nur
# genau so (Grossbuchstaben) und nur mit passender Klammer. '(RAW)', '(VIP)',
# '(ID)', '(II)' oder '(uk)' sind keine Kuerzel (Audit 04.12.2026, fuenfte
# Welle, Paket rk).
_NAME_CC = "|".join(_CREDIT_COUNTRY_CODES)
_NAME_CC_RE = re.compile(r"(?<=\w)\s*(?:\((" + _NAME_CC + r")\)|\[(" + _NAME_CC + r")\])")

# Namensende in der namensweisen Kuerzel-Pruefung (_credit_names; Audit
# 04.12.2026): 'Faith - Mio (NL)/Kai Remix' fand 'Faith (Kai (NL)/Mio
# Remix)' in allen Quellen, weil '/' ohne Leerzeichen, ';' und 'und' nicht
# trennten. Hinter einer Kuerzel-Klammer ist der Name zu Ende, gleich womit
# oder ob verbunden; 'AC/DC' (keine Klammer davor) bleibt ein Name.
_CODE_BRACKET_END_RE = re.compile(r"\((?:" + _NAME_CC + r")\)|\[(?:" + _NAME_CC + r")\]")
_CODE_BRACKET_SLASH_RE = re.compile(r"(?:\((?:" + _NAME_CC + r")\)|\[(?:" + _NAME_CC + r")\])/")
# Folgt schon ein Verbinder (oder nichts, oder die Klammer schliesst), trennt
# _CODE_NAME_SPLIT_RE bzw. _CODE_SLASH_RE selbst.
_CODE_JOINED_AHEAD_RE = re.compile(r"\s*(?:$|[/)\]])|" + _CODE_JOIN, re.IGNORECASE)
# Am Remixer zaehlt reiner Leerraum nicht als Verbinder: die Remixer-Erkennung
# fasst ihn zu einem Leerzeichen zusammen, 'dBL (UK)  T78' wurde EIN Name
# 'dbl uk t78' und fand 'T78 (UK)  dBL' (Audit 04.12.2026, achte Welle, Paket
# w8; README "behind a code in brackets the name ends, whatever follows").
_REMIXER_JOINED_AHEAD_RE = re.compile(r"\s*(?:$|[/)\]])|" + _NAME_JOIN, re.IGNORECASE)
# Ein '/' direkt hinter einem nackten Kuerzel-Wort, das einem Namenswort
# folgt, trennt ('Mio NL/Kai'); 'AC/DC', 'N/A', 'Mio/Kai' und ein Kuerzel als
# ERSTES Wort eines Namens ('Sub Focus & AR/CO', 'Westend & No/Me', echte
# Credits der Aufzeichnungen) nicht. Je Name angewandt (_credit_names). Gross
# und klein: der Remixer kommt kleingeschrieben an ('mio nl/kai', auch aus
# 'Mio (NL)/Kai' -> 'mio nl /kai'); der Vergleich der Artist-Tokens kennt
# ohnehin keine Grossschreibung.
_CODE_SLASH_RE = re.compile(r"(?<=\S\s(?:" + _NAME_CC + r"))\s*/\s*", re.IGNORECASE)


def _slash_joins(credit) -> bool:
	"""Trennt in diesem Credit ein '/' ohne Leerzeichen hinter einem Kuerzel
	(Klammer oder nacktes Kuerzel-Wort)? Dann ist '/' in diesem Vergleich ein
	Verbinder, auf BEIDEN Seiten: 'Angerfist/Da Tweekaz (UK)/Kaspar' gegen
	'Angerfist/Kaspar/Da Tweekaz (UK)' zerfiel sonst nur links und passte
	nicht mehr. 'AC/DC' ohne Kuerzel davor
	bleibt ein Name."""
	text = str(credit or "")
	if "/" not in text:
		return False
	if _CODE_BRACKET_SLASH_RE.search(text):
		return True
	text = _mark_code_bracket_ends(_CODE_GLUE_RE.sub(" ", _ARTIST_CREDIT_GUEST_RE.sub(r" \1 ", text).strip()))
	return any(_CODE_SLASH_RE.search(name) for name in _CODE_NAME_SPLIT_RE.split(text))


def _mark_code_bracket_ends(text: str) -> str:
	"""Setzt ' / ' hinter jede Kuerzel-Klammer, auf die ohne Verbinder noch
	etwas folgt ('Mio (NL)/Kai' -> 'Mio (NL) / Kai', 'Mio (NL) Kai' -> 'Mio
	(NL) / Kai'); nur fuer _credit_names."""
	if "(" not in text and "[" not in text:
		return text
	out, pos = [], 0
	for m in _CODE_BRACKET_END_RE.finditer(text):
		out.append(text[pos:m.end()])
		pos = m.end()
		slash = re.match(r"\s*/\s*", text[pos:])
		if slash:
			out.append(" / ")
			pos += slash.end()
		elif not _CODE_JOINED_AHEAD_RE.match(text[pos:]):
			out.append(" / ")
	out.append(text[pos:])
	return "".join(out)


def _remixer_country_codes(title: str, *, bare: bool = False, drop: bool = False) -> str:
	"""Titel mit aufgeloester Laenderkuerzel-Klammer am Remixer/Edit-Namen:
	'Faith - Rein (NL) Remix' -> 'Faith - Rein NL Remix', 'Faith (Rein (NL)
	Remix)' -> 'Faith (Rein NL Remix)'. drop=True laesst das Kuerzel ganz weg
	('Faith - Rein Remix'; nur fuer Suchanfragen, search_remix_author).

	Anlass (Audit 04.12.2026, fuenfte Welle, Paket rk): title_pieces loest
	Klammern von innen nach aussen; das Kuerzel wurde ein eigenes Stueck und
	blieb im Basistitel ('faith nl'), der Remixer verlor es ('rein'). Ein
	Shop mit 'Faith (Rein Remix)' fand sich nie, die Suchanfrage trug 'nl',
	und 'dBL (UK) Remix' galt fuer Spotify 'DBL Remix' als derselbe Remixer.
	Das Kuerzel gehoert zum Namen, wie beim Artist ('Rein (NL)') und beim
	Gast-Credit ('(feat. Miss K8 (UA))').

	Aufgeloest wird nur, wenn der Zusatz, in dem die Klammer steht, danach
	einen Remixer bzw. Edit-Namen ergibt und das Kuerzel darin hinter einem
	Namenswort steht (nicht hinter 'Extended'/'Original'). Ein Kuerzel am
	Haupttitel ('Faith (UK) - Rein Remix'; mit bare=True gilt der Hauptteil
	als Zusatz), hinter dem Remix-Wort ('(Rein Remix (NL))'), in einem
	Zusatz ohne Namen ('(UK Mix)') oder ohne Remix/Edit ('Faith - Rein (NL)')
	bleibt ein eigenes Stueck wie bisher."""
	if not title or not _NAME_CC_RE.search(title):
		return title
	keep = []
	for m in _NAME_CC_RE.finditer(title):
		code = m.group(1) or m.group(2)
		after = title[m.end():m.end() + 1]
		glue = "" if after in ("'", "\u2019") else " "
		probe = title[:m.start()] + " " + code + glue + title[m.end():]
		if _country_code_in_name(probe, m.start() + 1, code, bare):
			# Geht der Name hinter der Klammer weiter, ohne Verbinder ('Mio
			# (NL) Kai Remix', '(Mio (NL) avec Kai Remix)'), markiert ' / '
			# das Namensende fuer die namensweise Kuerzel-Pruefung; Tokens und
			# Suchanfrage bleiben gleich (w7kl, _mark_code_bracket_ends).
			if (not drop and glue == " " and not _REMIXER_JOINED_AHEAD_RE.match(title[m.end():])
					and _country_code_in_name(probe, m.start() + 1, code, bare, followed=True)):
				glue = " / "
			keep.append((m, code, glue))
	for m, code, glue in reversed(keep):
		title = title[:m.start()] + ("" if drop else " " + code) + glue + title[m.end():]
	return title


def _country_code_in_name(probe: str, at: int, code: str, bare: bool, followed: bool = False) -> bool:
	"""Steht das (schon aufgeloeste) Kuerzel an Stelle `at` in einem Zusatz,
	der einen Remixer oder Edit-Namen ergibt, direkt hinter einem
	Namenswort dieses Namens? followed=True: und folgt im Namen danach noch
	ein Wort?"""
	spans = _title_piece_spans(probe)
	inner = [sp for sp in spans if sp[2] == "bracket" and sp[0] < at < sp[1]]
	if inner:
		piece = min(inner, key=lambda sp: sp[1] - sp[0])
	else:
		piece = next((sp for sp in spans if sp[2] != "bracket" and sp[0] <= at < sp[1]), None)
	if piece is None or (piece[2] == "body" and not bare):
		return False
	part = piece[3]
	name = _qualifier_remix_author(part)
	if not name:
		name = _edit_name(normalize(strip_credit(part).replace("$", "s")))
	toks = normalize(name or "").split()
	low = code.lower()
	# Hinter einem Mix-Wort steht das Kuerzel nicht an einem Namen ('(Extended
	# (UK) Mix)', '(Original (UK) Remix)').
	not_a_name = _REMIX_AUTHOR_NOISE | _EDIT_NAME_NOISE
	return any(tok == low and i > 0 and toks[i - 1] not in not_a_name and (not followed or i + 1 < len(toks))
			   for i, tok in enumerate(toks))


def search_remix_author(text: str):
	"""Remixer fuer eine SUCHANFRAGE: wie extract_remix_author, aber ohne
	eine Laenderkuerzel-Klammer am Namen ('Faith - Rein (NL) Remix' ->
	'rein'). So suchten die Shops schon vor der fuenften Welle; verglichen
	wird weiter mit dem ganzen Namen ('rein nl'). Ein Kuerzel ohne Klammer
	('Rein NL Remix') ist Teil der Schreibweise und bleibt."""
	if not text:
		return None
	return extract_remix_author(_remixer_country_codes(text, drop=True))


def strip_credit(title: str) -> str:
	"""Titel ohne feat-/ft-/featuring-/w/-Credit; alle anderen Zusaetze
	bleiben stehen ('Kick Back (feat. X) (Uptempo)' -> 'Kick Back
	(Uptempo)').

	Fail-closed: einen Credit, den die Regel nicht sauber abgrenzt (tiefer
	geschachtelt, Klammer offen: 'Kick Back (feat. X'), laesst sie ganz
	stehen — er bleibt im Basistitel und der Titel passt nicht, statt dass
	ein Zusatz dahinter still verschwindet (02.12.2026)."""
	if not title:
		return ""
	return _CREDIT_RE.sub("", _WITHOUT_RE.sub("without", title)).strip()


def clean_base_title(title: str, *, drop_version: bool = False) -> str:
	"""Basistitel fuer den Titelvergleich: normalisiert, ohne feat-/w/-Credit,
	ohne Remix-Qualifier und ohne Mix-/BAD-Woerter.

	Mix- und BAD-Woerter werden NUR als ganze Woerter und NUR in Qualifiern
	gestrichen: im Klammerinhalt, in einem Segment hinter " - "/"|", das nur
	aus solchen Woertern (und Zahlen) besteht oder auf eines endet ('Fire -
	Hardstyle Edit' = 'Fire (Hardstyle Edit)'), als Mix-Angabe am Ende
	('Fire Extended Mix') und 'FREE DOWNLOAD' vorn im Titel. Frueher per str.replace ueberall: 'Meditation'
	wurde 'm ation', 'Radioactive' = 'Active', 'Pitch Black' = 'Black' —
	verschiedene Titel galten als gleich (Audit 30.11.2026, utils.py:954).
	Ein Titel nur aus solchen Woertern ('Original', 'Radio') bleibt deshalb
	stehen; eine reine Mix-Angabe ('Extended Mix') wird leer.

	drop_version=True ist NUR fuer Suchanfragen (search_base_title): ein
	Qualifier, der eine Mix-/Fassungsangabe ist, faellt dann ganz — auch der
	Fassungsname ('Fire - Hardstyle Edit' -> 'fire', 'F The World -
	Remaster' -> 'f the world'). Fuer den Titelvergleich nie setzen: der
	Fassungsname gehoert zur Identitaet des Tracks."""
	if not title:
		return ""
	# feat-/ft-/w/-Credit weg (Shops haengen den Gast an den TITEL, Spotify
	# fuehrt ihn in der Artist-Liste: "Bring It Back (feat. Jabul)") — aber NUR
	# den Credit (strip_credit).
	title = strip_credit(title)
	title = _symbol_letters(title)
	out = []
	for kind, part in _title_pieces(title):
		# Remix-Qualifier ('Mike Remix') ganz weg — die Remix-Identitaet
		# prueft remix_status_matches bzw. same_version. Ein namenloses VIP
		# ('(VIP)', '- VIP Mix', '(V.I.P.)') ebenso wie ein benanntes
		# ('(Artist X VIP)'): vorher blieb nur das namenlose als 'vip'
		# stehen (Audit 30.11.2026, kern2 B4).
		if kind != "body" and (_qualifier_remix_author(part) or _is_nameless_vip(part)):
			continue
		t = normalize(part)
		if kind != "body":
			# 'Remastered'/'Re-Mastered' heisst in Qualifiern einheitlich
			# 'remaster': same_version zaehlt beide als denselben Marker, der
			# Wortvergleich wertete sie als verschiedene Woerter (Audit
			# 04.12.2026, KT-03). Im Haupttitel bleibt es ('Remastered Soul').
			t = _REMASTERED_RE.sub("remaster", t)
			if drop_version and (_MIX_END_RE.search(t) or _REMASTER_WORD_RE.search(t)):
				continue
		if kind == "body":
			# 'FREE DOWNLOAD: Fire' und 'Fire Extended Mix FREE DOWNLOAD':
			# vorn und mehrfach am Ende (Audit 30.11.2026).
			t = _LEADING_FREE_RE.sub("", t)
			prev = None
			while prev != t:
				prev, t = t, _TRAILING_MIX_RE.sub("", t)
		elif kind == "bracket" or _MIX_END_RE.search(t) or _REMASTER_WORD_RE.search(t):
			# Ein Segment mit Remaster-Zusatz (' - Edit Remaster') ebenso wie
			# eine Klammer: vorher blieb 'edit' stehen, in '(Edit Remaster)'
			# nicht (Audit 04.12.2026, KT-02/HT-04).
			# Ein Segment, das auf ein Mix-Wort endet (' - Hardstyle Edit'),
			# wie eine Klammer: vorher blieb es ganz stehen und die
			# Extended-Fassung desselben Edits fiel durch die Titelschwelle
			# (Audit 30.11.2026). Allgemeine 'mix'/'edit'/
			# 'version' fallen nur, wenn sonst nichts uebrig ist ('Mix Cut').
			rest = _MIX_STRIP_RE.sub(" ", t).split()
			# In einer Mix-Angabe (endet auf Mix/Edit/Version) fallen auch
			# 'club', 'floorfiller', 'full' und 'long': '(Club Edit)',
			# '(Floorfiller Extended Mix)', '(Long Version)' blieben sonst
			# 'club'/'floorfiller'/'long' und der Titelvergleich scheiterte
			# (Audit 30.11.2026, kern2 B6/B8/B10). 'Album'/'Clean' bleiben.
			if _MIX_GENERIC_TAIL_RE.search(t):
				rest = [tok for tok in rest if tok not in _MIX_SPEC_WORDS]
			# Eine namenlose Mix-Angabe ('Album Version', 'Video Edit', 'Main
			# Mix') faellt ganz: same_version hielt sie schon fuer namenlos,
			# der Basistitel behielt aber 'album'/'video'/'main', und kein
			# Shop fand je die laengere Fassung (Ratio 0 bzw. 64,3; 02.12.2026).
			if _nameless_spec_words(t):
				rest = [tok for tok in rest if tok not in _NAMELESS_SPEC_WORDS]
			# Das abschliessende allgemeine Mix-Wort einer Mix-Angabe faellt
			# immer: '<Name> Mix' = '<Name> Extended Mix' (dort fiel 'extended
			# mix' als Ganzes). Vorher blieb 'mix' nur auf einer Seite stehen
			# ('attraction ferry s mix' / 'attraction ferry s', Ratio 0), obwohl
			# same_version dieselbe Fassung sah; den Fassungs-Namen prueft
			# same_version weiter (Audit 04.12.2026, KT-01/QU-01).
			if _MIX_GENERIC_TAIL_RE.search(t):
				while rest and rest[-1] in _GENERIC_MIX_TOKENS:
					rest.pop()
			if all(tok in _GENERIC_MIX_TOKENS or tok.replace(".", "").isdigit() for tok in rest):
				rest = [tok for tok in rest if tok not in _GENERIC_MIX_TOKENS]
			t = " ".join(rest)
		else:
			rest = _MIX_STRIP_RE.sub(" ", t).split()
			if rest != t.split() and all(tok in _GENERIC_MIX_TOKENS or tok.replace(".", "").isdigit() for tok in rest):
				t = " ".join(tok for tok in rest if tok not in _GENERIC_MIX_TOKENS)
		out.append(t)
	return re.sub(r"\s+", " ", " ".join(out)).strip()


def search_base_title(title: str) -> str:
	"""Basistitel fuer die SUCHANFRAGE an einen Shop, dessen Suche jedes Wort
	der Anfrage verlangt: wie clean_base_title, aber ohne Mix-/
	Fassungsangaben (ein Klammerinhalt oder ein Stueck hinter " - "/"|", das
	auf ein Mix-Wort endet oder ein Remaster-Wort traegt). Untertitel ohne
	Fassungswort ('Face Down (Ass Up)') und der Haupttitel bleiben.

	Echt gemessen am 04.12.2026: Hardtunes liefert zu 'f the world remaster'
	nur seine Top-10-Leiste, zu 'f the world' das Produkt 'Dione - F The
	World (Remaster)'; Bandcamp liefert zu 'Warp Brothers phatt bass' sechs
	Treffer, mit dem Zusatzwort 'remaster' oder 'spotify' keinen (HT-05,
	BC-07). Mit dem Fassungsnamen in der Anfrage war der Shop fuer solche
	Titel blind, auch wenn er genau diese Fassung fuehrt.

	NUR fuer die Anfrage: ob Titel und Fassung passen, entscheidet weiter
	der Vergleich mit clean_base_title/same_version. Bleibt ohne
	Fassungsangabe nichts uebrig, gilt der ganze Basistitel."""
	return clean_base_title(title, drop_version=True) or clean_base_title(title)


def _is_nameless_vip(part: str) -> bool:
	"""Namenloser VIP-Qualifier ('VIP', 'VIP Mix', 'Extended VIP Mix',
	'V.I.P.'), kern2 B4."""
	return _is_nameless_remix(part) and bool(_qualifier_markers("(" + part + ")", ("vip",)))


def base_title_ratio(a: str, b: str) -> float:
	"""token_sort_ratio zweier Basistitel (clean_base_title-Ergebnisse), wenn
	sie Wort fuer Wort derselbe Titel sein duerfen (_same_title_words) —
	sonst 0. 0 auch, wenn eine Seite leer ist.

	Ein leerer Basistitel ist NIE ein Titel-Match: normalize leert
	nicht-lateinische Schrift, und rapidfuzz bewertet token_sort_ratio('', '')
	mit 100. Bandcamp, SoundCloud, Blackreaper und Hardtunes werteten so
	einen ANDEREN Track desselben Artists als Fund ('Shortparis - Страшно'
	gegen 'Яблонный сад', Audit 30.11.2026, bandcamp.py:215).

	Die Zeichen-Aehnlichkeit allein liess ein Wort mehr oder ein anderes
	Wort durch, sobald der Titel lang genug war: 'Never Let Me Go Tonight
	Again' (88,5), 'Never Let Go' (94), 'Into The Light' (92,9) bestanden
	die Schwellen 85 bzw. 92 (Audit 01.12.2026, kern3 C3).

	Hat die Wortpruefung ein Slang-Paar gestrichen ('Tha' gegen 'The',
	_TITLE_SLANG), zaehlt die Zahl der Form, in der genau diese Woerter
	ausgeschrieben sind, wenn sie hoeher ist.

	Besteht die Wortpruefung direkt (ohne Fassungs-Anhang), zaehlt auch die
	Form, in der beide Seiten dieselben Woerter gleich geschrieben tragen
	(_same_words_ratio): was der Kern Wort fuer Wort fuer denselben Titel
	haelt, scheitert nicht an der Zahl ('Dont Stop' / "Don't Stop" 84,2,
	'Hard Style Nation' / 'Hardstyle Nation' 66,7; Audit 04.12.2026, Welle 6)."""
	if not a or not b or not str(a).strip() or not str(b).strip():
		return 0.0
	paired: set[str] = set()
	how: dict = {}
	if not _same_title_words(str(a), str(b), paired, how):
		return 0.0
	ratio = fuzz.token_sort_ratio(a, b)
	# Hat die Wortpruefung ein Slang-PAAR gestrichen ('tha' gegen 'the',
	# _pair_slang_words), blieb die Zahl aus den rohen Titeln trotzdem unter
	# den Schwellen der Shops ('Welcome To Da Hood' 81,1 < 85). Dann
	# zusaetzlich die Form bewerten, in der genau diese Woerter ausgeschrieben
	# sind — nie niedriger als bisher. Ohne gestrichenes Paar bleibt es exakt
	# bei der alten Zahl, auch wenn beide Seiten dasselbe Slang-Wort tragen:
	# dort ist die niedrige Zahl der letzte Schutz ('Da Hood' / 'The Da Hood',
	# 01.12.2026).
	if paired:
		ratio = max(ratio, fuzz.token_sort_ratio(
			_slang_spelled_out(str(a), paired), _slang_spelled_out(str(b), paired)))
	# Verbinder ('&', '+', 'and', "'n'") gelten im Wortvergleich schon als
	# dasselbe, die Zahl aus den rohen Titeln blieb aber darunter ('jazz bass'
	# gegen 'jazz and bass' 81,8 < 85 bei SoundCloud). Dann zusaetzlich die
	# Form ohne Verbinder auf BEIDEN Seiten bewerten — nie niedriger als
	# bisher. Ein einseitiges '&' -> 'and' brach 'Night & Day' gegen 'Night
	# Day' (Audit 04.12.2026, KT-05). Gestrichen werden nur
	# Verbinder ZWISCHEN zwei Titelwoertern, wie im Wortvergleich
	# (_drop_inner_connectors): 'And Then' / 'Then' bleibt bei 66,7.
	wa, wb = _without_connectors(str(a)), _without_connectors(str(b))
	if wa and wb:
		ratio = max(ratio, fuzz.token_sort_ratio(wa, wb))
	# Die uebrigen Gleichsetzungen der Wortpruefung (Apostroph-Form und
	# Umschrift, Abkuerzung, zusammen/getrennt, die eine Schreibvariante, ein
	# Artikel mehr oder weniger) blieben unter den Schwellen der Shops ("Don't
	# Stop" / 'Dont Stop' 84,2 < 85, 'The Prophecy' / 'Prophecy' 80 < 92).
	# Dann zusaetzlich die Form bewerten, in der beide Seiten dieselben
	# Woerter gleich geschrieben tragen — nie niedriger als bisher.
	canon = _same_words_ratio(str(a), str(b), how)
	if canon is not None:
		ratio = max(ratio, canon)
	return ratio


def _same_words_ratio(a: str, b: str, how: dict) -> float | None:
	"""Zahl der kanonischen Form zweier Basistitel, deren Wortpruefung DIREKT
	bestanden hat (how aus _same_title_words): auf beiden Seiten die
	gemeinsamen Woerter in einer Schreibung, dazu die Zahlen der jeweiligen
	Seite. None, wo die bisherige Zahl der Schutz ist:

	* Wortpruefung nur ueber einen Fassungs-Anhang bestanden ('Thru Nite
	  Live' / 'Thru Nite'): how ist leer — die Zahl schuetzt davor, eine
	  andere Fassung als denselben Titel zu nehmen.
	* ein Artikel mehr oder weniger UND ein Slang-Wort (_TITLE_SLANG) im
	  Titel ('Da Hood' / 'The Da Hood', 'A Da Bomb' / 'The Bomb'): 'da' kann
	  selbst der Artikel sein (01.12.2026: die niedrige Zahl ist dort
	  der letzte Schutz).
	* verschiedene Zahlen ('Trip Pt. 2' / 'Trip Part 3'): die Wortpruefung
	  sieht Zahlen nicht, nicht jeder Weg prueft numeric_tokens_match vor
	  der Zahl.
	* kein Titelwort ('1999' / '2000').
	* eine Gleichsetzung, die oft zwei verschiedene Woerter trifft
	  ('Komm An Mich' / 'Komm Mich', 'The Rapist' / 'Therapist', 'Later' /
	  'Latter'; _keeps_raw_ratio)."""
	words = how.get("words")
	if not words or how.get("raw"):
		return None
	if how.get("article") and any(
			w in _TITLE_SLANG for w in _title_words(a) + _title_words(b)):
		return None
	nums_a, nums_b = _title_number_tokens(a), _title_number_tokens(b)
	if nums_a != nums_b:
		return None
	canon = " ".join(sorted(words.elements()))
	return fuzz.token_sort_ratio(
		" ".join([canon] + sorted(nums_a.elements())), " ".join([canon] + sorted(nums_b.elements())))


def _title_number_tokens(text: str) -> Counter:
	"""Die Woerter mit Ziffer eines Basistitels, so zerlegt wie in
	_title_words (dort fallen sie weg)."""
	text = text.replace("&", " and ").replace("+", " and ")
	return Counter(
		tok.replace(".", "")
		for tok in _TITLE_NUMBERED_WORD_RE.sub(r"\1 ", normalize(text)).split()
		if any(c.isdigit() for c in tok)
	)


def _without_connectors(text: str) -> str:
	"""Basistitel ohne die Verbinder ('&', '+', 'and', 'n') zwischen zwei
	Titelwoertern — nur fuer die Zahl in base_title_ratio, nachdem
	_same_title_words die Woerter schon geprueft hat."""
	toks = text.replace("&", " and ").replace("+", " and ").split()
	return " ".join(_drop_inner_connectors(toks))


def _drop_inner_connectors(words: list[str]) -> list[str]:
	"""Die Woerter ohne die Verbinder ('and', 'n'), die zwei Titelwoerter
	verbinden ('Night and Day', 'Hip N Hop'). Ein Verbinder am Titelrand
	('And Then', 'Go And') oder als einzelner Buchstabe am Ende ('Vitamin N')
	verbindet nichts und bleibt ein Wort (KT-05, 04.12.2026).
	Ein Wort mit Ziffer ist kein Titelwort (wie in _title_words) und
	verankert keinen Verbinder: 'Vitamin N 2' ist nicht 'Vitamin 2' — sonst
	nahm der Spotify-Schritt, dessen Woerter Zahlen behalten, das Paar an,
	waehrend der Kern es ablehnte (Welle 2, K2-offen, 04.12.2026)."""
	is_conn = [w.lower() in _TITLE_CONNECTORS for w in words]
	anchors = [i for i, w in enumerate(words)
		if not is_conn[i] and not any(c.isdigit() for c in w)]
	if not anchors:
		return list(words)
	first, last = anchors[0], anchors[-1]
	return [w for i, w in enumerate(words) if not (is_conn[i] and first < i < last)]


# Artikel: einer mehr oder weniger ist derselbe Titel ('The Prophecy').
_TITLE_ARTICLES = frozenset({"the", "a", "an"})
# Artikel, die am Titelende ein Wort sind ('Plan A', 'Komm An'), mitten im
# Titel nicht sicher ein Artikel ('Komm An Mich'); nur vorn sicher einer.
_LETTER_ARTICLES = frozenset({"a", "an"})
# Verbinder: '&' und '+' fallen in normalize weg, 'and' und "'n'" sind
# dasselbe ('Raise & Revolt' = 'Raise And Revolt', "Rock 'n' Roll").
_TITLE_CONNECTORS = frozenset({"and", "n"})
# Abkuerzungen, die dasselbe Wort sind ('Pt. 2' = 'Part 2').
_TITLE_WORD_ALIASES = {"pt": "part", "vs": "versus"}
# Slang-Schreibungen DESSELBEN Worts: mit dem Wort-fuer-Wort-Vergleich
# (kern3 C3) galten 'Fuck Tha Police' und 'Fuck The Police' als verschiedene
# Titel — im Hardcore der groesste Recall-Posten der Vergleichstabelle
# (01.12.2026). Bewusst eine kurze, feste Liste; jedes andere abweichende
# Wort bleibt ein anderer Titel.
# Die Liste wird NICHT wie _TITLE_WORD_ALIASES umgeschrieben, sondern nur als
# Wortpaar gewertet (_pair_slang_words): ein Slang-Wort ist dasselbe Wort nur
# gegenueber seiner ausgeschriebenen Form oder einer anderen Slang-Schreibung
# desselben Worts auf der anderen Seite ('da' / 'tha'). Umgeschrieben
# wurde 'da' zum Artikel 'the' und durfte damit ganz fehlen ('Ich Bin Wieder
# Da' = 'Ich Bin Wieder', 'Da Da Da' = 'Da Da'), und getrennt geschriebene
# Woerter fanden ihre Verbindung nicht mehr ('Break Thru' / 'Breakthru') —
# Gegenpruefung 01.12.2026.
_TITLE_SLANG = {
	"tha": "the", "da": "the", "u": "you", "ur": "your",
	"nite": "night", "tonite": "tonight", "luv": "love", "thru": "through",
}
# Ganze Woerter, und der Punkt ist KEINE Wortgrenze: in 'u.s.' steht kein
# Slang-'u' (dritte Pruefung 01.12.2026). IGNORECASE laesst das tuerkische
# 'İ' auf 'i' passen — _slang_spelled_out schreibt deshalb nur aus, was
# kleingeschrieben wirklich in words steht.
_TITLE_SLANG_RE = re.compile(
	r"(?<![\w.])(" + "|".join(sorted(_TITLE_SLANG, key=len, reverse=True)) + r")(?!\w)(?!\.\w)", re.IGNORECASE)


def _slang_spelled_out(text: str, words: set[str]) -> str:
	"""Der Text, in dem die Slang-Woerter aus words ausgeschrieben sind — nur
	fuer die Zahl in base_title_ratio, nie fuer die Wortpruefung."""
	def spell(m):
		word = m.group(1).lower()
		return _TITLE_SLANG[word] if word in words else m.group(1)
	return _TITLE_SLANG_RE.sub(spell, text)


def _pair_slang_words(only_a: Counter, only_b: Counter, no_slang: frozenset = frozenset()) -> set[str]:
	"""Streicht aus den Woertern, die nur eine Seite hat, die Paare aus
	Slang-Schreibung und ausgeschriebener Form ('tha'/'the', 'u'/'you') und
	danach zwei Slang-Schreibungen desselben Worts ('da'/'tha'); liefert die
	gestrichenen Slang-Woerter. Ein Slang-Wort ohne Gegenstueck bleibt stehen
	und zaehlt als echtes Wort. Erst gegen die ausgeschriebene Form, dann
	Slang gegen Slang: sonst entschiede die Wortfolge, ob als Rest der
	Artikel 'the' (darf fehlen) oder das Wort 'tha' bleibt
	(01.12.2026). Woerter aus no_slang (Abkuerzungen mit Punkten,
	_abbreviation_words) werden nie gepaart.

	Grenze: die Paarung laeuft vor den Schreibvarianten. Braucht ein Titel
	das Slang-Wort fuer eine Schreibvariante und sein Gegenstueck fuer eine
	zweite ('Thru Throough' / 'Thrue Through'), bleibt er verschieden."""
	paired: set[str] = set()
	for both_slang in (False, True):
		for x in sorted(only_a):
			for y in sorted(only_b):
				if x == y or _TITLE_SLANG.get(x, x) != _TITLE_SLANG.get(y, y):
					continue
				if x in no_slang or y in no_slang:
					continue
				if (x in _TITLE_SLANG and y in _TITLE_SLANG) != both_slang:
					continue
				n = min(only_a[x], only_b[y])
				if n > 0:
					only_a[x] -= n
					only_b[y] -= n
					paired.update(w for w in (x, y) if w in _TITLE_SLANG)
	return paired


# Fortsetzungs-Kuerzel mit Zahl ('Pt.2', 'Vol.1', 'Part2', 'Mk2'): das Wort
# bleibt, nur die Zahl faellt.
_TITLE_NUMBERED_WORD_RE = re.compile(r"(?<![a-z0-9])(part|pt|vol|no|mk|chapter|chap|episode)\.?(?=\d)")


def _title_words(text: str) -> list[str]:
	"""Woerter eines Basistitels fuer den Wortvergleich: normalisiert, ohne
	Punkte ('Mr.' = 'Mr', 'S.O.S.' = 'SOS'), Abkuerzungen ausgeschrieben.
	Woerter mit Ziffer zaehlen nicht — Zahlen prueft numeric_tokens_match;
	an einem Fortsetzungs-Kuerzel ('Pt.2', 'Vol1') faellt nur die Zahl, das
	Wort bleibt wie in 'Pt. 2'. Verbinder bleiben stehen und
	fallen erst in _same_word_lists, nach dem Zusammensetzen ("Rock 'n'
	Roll" = 'Rocknroll')."""
	text = text.replace("&", " and ").replace("+", " and ")
	out = []
	for tok in _TITLE_NUMBERED_WORD_RE.sub(r"\1 ", normalize(text)).split():
		word = tok.replace(".", "")
		if not word or any(c.isdigit() for c in word):
			continue
		out.append(_TITLE_WORD_ALIASES.get(word, word))
	return out


def _abbreviation_words(text: str) -> set[str]:
	"""Woerter, die _title_words aus einer Abkuerzung mit Punkten im Inneren
	macht ('D.A.' -> 'da', 'U.R.' -> 'ur'). Sie sind nie Slang: sonst galt
	'D.A. Hood' als 'The Hood' (dritte Pruefung 01.12.2026). Ein Wort mit
	Satzpunkt am Ende ('U.') ist keine Abkuerzung."""
	text = text.replace("&", " and ").replace("+", " and ")
	return {
		tok.replace(".", "")
		for tok in _TITLE_NUMBERED_WORD_RE.sub(r"\1 ", normalize(text)).split()
		if "." in tok.strip(".")
	}


def _join_split_words(words: list[str], wanted: Counter, pieces: list | None = None) -> list[str]:
	"""Fuegt benachbarte Woerter zusammen, deren Verbindung auf der anderen
	Seite als ein Wort steht ('hard style' -> 'hardstyle', 'don t' -> 'dont');
	wanted zaehlt die Woerter, die nur die andere Seite hat. pieces (nur fuer
	die Zahl in base_title_ratio) nimmt die Teile jeder Verbindung auf."""
	out, i = [], 0
	while i < len(words):
		for n in range(min(4, len(words) - i), 1, -1):
			joined = "".join(words[i:i + n])
			if wanted[joined] > 0:
				wanted[joined] -= 1
				out.append(joined)
				if pieces is not None:
					pieces.append(tuple(words[i:i + n]))
				i += n
				break
		else:
			out.append(words[i])
			i += 1
	return out


def _same_word_spelling(x: str, y: str) -> bool:
	"""Dasselbe Wort in anderer Schreibung, die keine Schwelle braucht:
	Apostroph-Kurzform ("Goin'"/'Going' ab 4 Zeichen, "'Til"/'Till') und
	deutsche Umschrift ('Über'/'Ueber', 'Grüße'/'Gruesse'; normalize macht
	aus 'ü' ein 'u').

	Die Regeln treffen auch verschiedene Woerter: jedes 'e' hinter a/o/u
	('Venues'/'Venus', 'The Statues'/'Status', 'Hoest'/'Host') und jedes
	Wort auf '-in' neben seinem '-ing' ('Thin'/'Thing', 'Satin'/'Sating').
	Die Wortpruefung laesst sie gelten; die Zahl in base_title_ratio bleibt
	dann roh (_keeps_raw_ratio), sodass die Schwelle jedes Shops entscheidet
	(Audit 04.12.2026, neunte Welle)."""
	short, long = sorted((x, y), key=len)
	if (short, long) in _APOSTROPHE_VARIANTS:
		return True
	if long == short + "g" and short.endswith("in") and len(short) >= 4:
		return True
	return len(short) >= 4 and re.sub(r"(?<=[aou])e", "", long) == short


def _spelling_canon(word: str, doubles: bool = True) -> str:
	"""Wort ohne die Unterschiede ueblicher Schreibvarianten: Doppelbuchstaben
	einfach (doubles=False laesst sie stehen), 'z' = 's', 'our' = 'or', 're'
	am Ende = 'er'.

	'our' = 'or' nur bei britischer Schreibung, wo im Wort VOR dem 'our'
	schon ein Vokal steht ('colour', 'favourite', 'neighbour', 'harbour',
	'armour'); sonst ist es ein anderes Wort ('Mourning'/'Morning',
	'Fourth'/'Forth', 'Pouring'/'Poring', 'Course'/'Corse'). Bis zur neunten
	Welle galt jedes 'our': 'Good Morning' fand 'Good Mourning' desselben
	Artists in jeder Quelle (Audit
	04.12.2026)."""
	if doubles:
		word = re.sub(r"(.)\1+", r"\1", word)
	word = _BRITISH_OUR_RE.sub(r"\1or", word.replace("z", "s"))
	return re.sub(r"re$", "er", word)


# 'our' mit einem Vokal davor im selben Wort (britische Schreibung, s.
# _spelling_canon): 'col' + 'our', 'neighb' + 'our', 'behavi' + 'our'.
_BRITISH_OUR_RE = re.compile(r"(?<=[aeiou])([^aeiou]*)our")


def _spelling_variant(x: str, y: str) -> bool:
	"""Eine Schreibvariante ('Hypnotized'/'Hypnotised', 'Colour'/'Color',
	'Theatre'/'Theater', 'Rebellion'/'Rebelion'): beide Woerter ab 5 Zeichen,
	hoechstens ein Buchstabe Laengenunterschied, fuzz.ratio >= 85, keine
	Verlaengerung ('Heaven'/'Heavens', 'Fire'/'Fired', kern2 B7) — und nach
	_spelling_canon gleich. Die Aehnlichkeit allein liess andere Woerter durch:
	'Evolution'/'Revolution', 'Nightmare'/'Lightmare', 'Fighter'/'Lighter'.

	Ein Doppelbuchstabe ist dabei nur dort eine Variante, wo das laengere
	Wort GENAU EINEN Buchstaben mehr hat, der seinen Nachbarn verdoppelt
	('Staring'/'Starring'). Gleich lange Woerter mit dem Doppelbuchstaben an
	anderer Stelle sind verschiedene Woerter: 'Feeling'/'Felling',
	'Wedding'/'Weeding', 'Dropping'/'Drooping' galten als dasselbe Wort —
	bei SoundCloud ein Fund, mit der Anhebung auf die kanonische Form auch
	bei Blackreaper und Beatport (05.12.2026)."""
	short, long = sorted((x, y), key=len)
	if len(short) < 5 or len(long) - len(short) > 1 or fuzz.ratio(short, long) < 85:
		return False
	if len(short) != len(long) and long.startswith(short):
		return False
	if _spelling_canon(short) != _spelling_canon(long):
		return False
	plain_short, plain_long = _spelling_canon(short, doubles=False), _spelling_canon(long, doubles=False)
	if plain_short == plain_long:
		return True
	# Der verdoppelte Buchstabe wird am ROHEN Wort weggenommen: 're' = 'er'
	# trennte sonst die beiden 'r' von 'Bizarre', bevor sie zaehlen.
	return any(_spelling_canon(less, doubles=False) == plain
			for word, plain in ((long, plain_short), (short, plain_long))
			for less in _one_doubled_letter_less(word))


def _one_doubled_letter_less(word: str) -> set[str]:
	"""Jede Form des Worts mit einem verdoppelten Buchstaben weniger
	('starring' -> 'staring', 'rebellion' -> 'rebelion')."""
	return {word[:i] + word[i + 1:] for i in range(len(word) - 1) if word[i] == word[i + 1]}


def _same_title_words(a: str, b: str, paired: set[str] | None = None,
		how: dict | None = None) -> bool:
	"""Duerfen zwei Basistitel derselbe Titel sein? Dieselben Woerter in
	beliebiger Reihenfolge, zusammengeschrieben oder getrennt ('Hard Style' =
	'Hardstyle', 'Re-Style' = 'Restyle'), '&' = 'and' — bis auf einen Artikel
	(the/a/an) mehr oder weniger (ein 'a'/'an' als letztes Wort nur einer
	Seite ist ein Wort: 'Plan A' / 'Plan'), Apostroph-Kurzformen und Umschrift
	(_same_word_spelling), Slang-Schreibungen aus der festen Liste als
	Wortpaar ('Tha'/'The', _pair_slang_words; paired nimmt die gestrichenen
	Slang-Woerter auf) und HOECHSTENS EIN Wortpaar, das eine Schreibvariante
	ist (_spelling_variant). Ein Wort mehr oder weniger ('Never Let Me Go' /
	'Never Let Go') oder ein anderes Wort ('Night'/'Light') ist ein anderer
	Titel (Audit 01.12.2026, kern3 C3).

	Ausnahme Fassungs-Anhang (_version_tail_cuts): steht am Ende NUR einer
	Seite ein Fassungs-Zusatz ('live', 'vip'), ein Stil-Name ('hardstyle')
	oder eine Mix-Angabe '<Name> Mix', zaehlt er nicht als Titelwort.
	Bandcamp vergleicht die Spotify-Basis MIT ihrer Mix-Angabe gegen die
	Seiten-Basis OHNE ('Into The Night - Live' gegen 'Into The Night' +
	Mix 'Live'); die Fassung selbst prueft same_version in jedem Shop.

	how (nur fuer die Zahl in base_title_ratio) nimmt auf, WIE der Vergleich
	bestanden hat — nur wenn er ohne Fassungs-Anhang bestand: 'words' (die
	gemeinsamen Woerter in einer Schreibung), 'article' (ein Artikel nur auf
	einer Seite). Das Urteil haengt nicht davon ab."""
	wa, wb = _title_words(a), _title_words(b)
	attempts = [(wa, wb)] + [(cut, wb) for cut in _version_tail_cuts(wa)] + [
		(wa, cut) for cut in _version_tail_cuts(wb)]
	no_slang = frozenset(_abbreviation_words(a) | _abbreviation_words(b))
	for i, (xa, xb) in enumerate(attempts):
		used: set[str] = set()
		canon: dict = {}
		if _same_word_lists(xa, xb, used, no_slang, canon):
			# paired: die Slang-Woerter, die der erfolgreiche Vergleich als
			# Paar gestrichen hat (fuer die Zahl in base_title_ratio).
			if paired is not None:
				paired.update(used)
			if how is not None and i == 0:
				how.update(canon)
			return True
	return False


# Stil-Namen, die als Genre-Tag oder Fassungs-Name ('Hardstyle Edit') am
# Titelende stehen (kern3 C3, Ausnahme Fassungs-Anhang).
_TITLE_STYLE_WORDS = frozenset({
	"hardstyle", "hardcore", "uptempo", "frenchcore", "rawstyle", "gabber",
	"terrorcore", "speedcore", "hardtechno",
})


def _is_version_tail_word(word: str) -> bool:
	return word in _TITLE_STYLE_WORDS or any(rx.fullmatch(word) for _, rx in _VERSION_MARKER_RES)


def _version_tail_cuts(words: list[str]) -> list[list[str]]:
	"""Die Woerter ohne einen Fassungs-Anhang am Ende: ein oder zwei
	Fassungs-Zusaetze/Stil-Namen ('live', 'vip', 'hardstyle') oder eine
	Mix-Angabe aus Name und 'mix' ('pro mix'); vorn bleibt mindestens ein
	Wort stehen."""
	cuts = []
	k = 0
	while k < 2 and len(words) - k > 1 and _is_version_tail_word(words[-k - 1]):
		k += 1
		cuts.append(words[:-k])
	if len(words) > 2 and words[-1] == "mix":
		cuts.append(words[:-2])
	return cuts


def _common_version_tail(wa: list[str], wb: list[str]) -> int:
	"""Zahl der Woerter, die beide Seiten gleich als Fassungs-Anhang am Ende
	tragen: Fassungs-Zusaetze und Stil-Namen (_is_version_tail_word),
	namenlose Mix-Woerter ('extended', 'edit', 'mix', _EDIT_NAME_NOISE) und
	ein Name vor 'mix' wie in _version_tail_cuts ('pro mix'); vorn bleibt
	auf jeder Seite mindestens ein Wort. Nur fuer die Frage, welches Wort
	das letzte des Titels ist."""
	n, named = 0, False
	while len(wa) - n > 1 and len(wb) - n > 1 and wa[-n - 1] == wb[-n - 1]:
		word = wa[-n - 1]
		if _is_version_tail_word(word) or word in _EDIT_NAME_NOISE:
			n += 1
		elif n and not named and wa[-n] == "mix":
			named = True
			n += 1
		else:
			break
	return n


def _same_word_lists(wa: list[str], wb: list[str], paired: set[str] | None = None,
		no_slang: frozenset = frozenset(), canon: dict | None = None) -> bool:
	"""Kern von _same_title_words auf fertigen Wortlisten. Verbinder ('and',
	'n') fallen erst nach dem Zusammensetzen weg. Steht ein Verbinder nur auf
	der einen und ein Artikel nur auf der anderen Seite, ist das ein anderes
	Wort ('Wake Up And Rave' / 'Wake Up A Rave').

	canon (nur fuer die Zahl in base_title_ratio) nimmt bei True auf: 'words'
	= die Woerter, die beide Seiten danach gemeinsam tragen, in der
	Schreibung von wb (ohne den Artikel und die Verbinder, die nur eine Seite
	hat); 'article' = ein Artikel stand nur auf einer Seite; 'raw' = eine
	Gleichsetzung, die zwei verschiedene Woerter treffen kann
	(_keeps_raw_ratio)."""
	pieces: list = []
	wa = _join_split_words(wa, Counter(wb) - Counter(wa), pieces)
	wb = _join_split_words(wb, Counter(wa) - Counter(wb), pieces)
	only_a, only_b = Counter(wa) - Counter(wb), Counter(wb) - Counter(wa)
	# Slang-Paare zuerst: 'tha' gegen 'the' ist dasselbe Wort, bevor 'the'
	# als Artikel wegfallen darf.
	slang = _pair_slang_words(only_a, only_b, no_slang)
	if paired is not None:
		paired.update(slang)
	# Ein 'a'/'an' nur auf einer Seite, das dort das letzte Wort ist, ist
	# kein Artikel, sondern ein Wort wie 'Vitamin N' ('Plan A' / 'Plan',
	# 'Komm An' / 'Komm'; Audit 04.12.2026, siebte Welle). Endet die andere
	# Seite auf dasselbe Wort, steht das einseitige weiter vorn. Tragen
	# beide Seiten denselben Fassungs-Anhang ('Plan A Hardstyle' / 'Plan
	# Hardstyle'), zaehlt das Wort davor als letztes.
	n = _common_version_tail(wa, wb)
	for cut in sorted({0, n}):
		ka, kb = wa[:len(wa) - cut], wb[:len(wb) - cut]
		for side, other, only in ((ka, kb, only_a), (kb, ka, only_b)):
			if side and side[-1] in _LETTER_ARTICLES and only[side[-1]] > 0 and other[-1:] != side[-1:]:
				return False
	# Wegfallen duerfen nur Verbinder zwischen zwei Titelwoertern; ein 'and'
	# am Rand oder ein 'n' am Ende ist ein Wort ('And Then' / 'Then',
	# 'Vitamin N' / 'Vitamin' — KT-05, 04.12.2026).
	inner_a = Counter(wa) - Counter(_drop_inner_connectors(wa))
	inner_b = Counter(wb) - Counter(_drop_inner_connectors(wb))
	if sum(only_a[w] + only_b[w] for w in _TITLE_ARTICLES) > 1:
		return False
	conn_a = any(only_a[w] for w in _TITLE_CONNECTORS)
	conn_b = any(only_b[w] for w in _TITLE_CONNECTORS)
	if (conn_a and any(only_b[w] for w in _TITLE_ARTICLES)) or (
			conn_b and any(only_a[w] for w in _TITLE_ARTICLES)):
		return False
	rest_a = [w for w in (only_a - inner_a).elements() if w not in _TITLE_ARTICLES]
	rest_b = [w for w in (only_b - inner_b).elements() if w not in _TITLE_ARTICLES]
	spellings = []
	for x in list(rest_a):
		y = next((y for y in rest_b if _same_word_spelling(x, y)), None)
		if y is not None:
			rest_a.remove(x)
			rest_b.remove(y)
			spellings.append((x, y))
	same = (not rest_a and not rest_b) or (
		len(rest_a) == 1 and len(rest_b) == 1 and _spelling_variant(rest_a[0], rest_b[0]))
	if same and canon is not None:
		# Was nur wb traegt und nicht gegen ein Wort von wa steht: der
		# Artikel und die Verbinder zwischen zwei Woertern. Alles andere aus
		# only_b ist ein Gegenstueck zu einem Wort von wa (Slang-Paar,
		# Apostroph/Umschrift, Schreibvariante).
		extra_b = Counter({w: only_b[w] for w in _TITLE_ARTICLES if only_b[w] > 0}) + (only_b & inner_b)
		canon["words"] = Counter(wb) - extra_b
		canon["article"] = any(only_a[w] > 0 or only_b[w] > 0 for w in _TITLE_ARTICLES)
		variant = (rest_a[0], rest_b[0]) if rest_a else None
		canon["raw"] = _keeps_raw_ratio(wa, wb, only_a, only_b, pieces, spellings, variant)
	return same


def _keeps_raw_ratio(wa: list[str], wb: list[str], only_a: Counter, only_b: Counter,
		pieces: list, spellings: list, variant: tuple | None) -> bool:
	"""Hat die Wortpruefung zwei Woerter gleichgesetzt, die oft VERSCHIEDENE
	Woerter sind? Dann behaelt base_title_ratio die bisherige Zahl, keine
	Anhebung auf die kanonische Form (Gegenpruefung 04.12.2026;
	vorher machte die Anhebung daraus neue Funde bei SoundCloud, Hardtunes,
	Blackreaper und der Genre-Erkennung):

	* ein 'a'/'an'/'the' nur auf einer Seite, das dort das LETZTE Wort ist —
	  kein Artikel vor einem Wort, sondern ein Buchstabe oder eine deutsche
	  Partikel ('Plan A' / 'Plan', 'Komm An' / 'Komm'). Fuer 'a'/'an' laesst
	  seit der siebten Welle schon _same_word_lists die Wortpruefung
	  scheitern; hier bleibt das 'the' ('Rave The' / 'Rave') und ein 'a'/'an',
	  das am Ende beider Seiten steht ('A Plan A' / 'Plan A').
	* ein 'a'/'an' nur auf einer Seite, das dort nicht das ERSTE Wort ist
	  (oder beide Seiten beginnen damit): mitten im Titel ist es nicht sicher
	  ein Artikel ('Komm An Mich' / 'Komm Mich' 85,7, 'Plan A Song' / 'Plan
	  Song' 90). Nur vorn hebt es an
	  ('A Plan' / 'Plan', 'An Ode' / 'Ode').
	* ein zusammengesetztes Wort mit einem Teil unter 4 Buchstaben: der Teil
	  ist selbst ein Wort oder ein Apostroph-Anhang, die Verbindung oft ein
	  anderes Wort ('The Rapist' / 'Therapist', 'Now Here' / 'Nowhere',
	  "She'll" / 'Shell'). Ausnahme die Verneinung "n't" ("Don't" / 'Dont').
	* ein Doppelbuchstabe bei einem Wort unter 7 Buchstaben ('Later' /
	  'Latter', 'Diner' / 'Dinner').
	* ein verdoppelter Buchstabe ZUSAMMEN mit einer zweiten Schreibvariante
	  ('z' / 's', 'our' / 'or', 're' / 'er'), bei jeder Wortlaenge: zwei
	  Abweichungen in einem Wort sind oft ein anderes Wort - ueber 'ss' fuer
	  'ß' etwa 'Aufreissend' / 'Aufreizend' (85,7), 'Rechtsseitig' /
	  'Rechtzeitig', 'Schweisserin' / 'Schweizerin' (87,0). Die rohe Zahl
	  hielt solche Paare bei Hardtunes, Blackreaper und Beatport draussen;
	  die Anhebung machte daraus 100 und einen Fund
	  (05.12.2026). 'Organisation' / 'Organizzation' (88,0) besteht
	  mit der rohen Zahl weiter bei SoundCloud.
	* jede Gleichsetzung aus _same_word_spelling ausser den Apostroph-Formen
	  der festen Liste (_APOSTROPHE_VARIANTS, 'til' / 'till'): ein 'e' hinter
	  a/o/u ist nur manchmal ein ausgeschriebener Umlaut ('Ueber' / 'Uber'),
	  oft ein anderes Wort ('Venues' / 'Venus', 'The Statues' / 'Status',
	  'Hoest' / 'Host', 'Queer' / 'Quer'), und ein Wort auf '-in' neben seinem
	  '-ing' ebenso ('Thin' / 'Thing', 'Satin' / 'Sating'; nach normalize ist
	  weder Umlaut noch Apostroph zu sehen). Bis zur neunten Welle galt das
	  nur fuer 'qu' + 'e'; die Anhebung machte die uebrigen Paare seit der
	  sechsten Welle in Hardtunes, Blackreaper und Beatport zum Treffer
	  (Audit 04.12.2026). "Rollin'" /
	  'Rolling' (92,3) und 'Ueber Alles' / 'Uber Alles' (95,2) bestehen mit
	  der rohen Zahl weiter."""
	for side, other, only in ((wa, wb, only_a), (wb, wa, only_b)):
		if side and side[-1] in _TITLE_ARTICLES and only[side[-1]] > 0:
			return True
		if any(only[w] > 0 and not (side[:1] == [w] and other[:1] != [w]) for w in _LETTER_ARTICLES):
			return True
	for parts in pieces:
		negation = parts[-1] == "t" and parts[-2].endswith("n")
		if not negation and any(len(part) < _RAW_JOIN_PART_LEN for part in parts):
			return True
	if variant is not None:
		short, long = sorted(variant, key=len)
		if re.sub(r"(.)\1+", r"\1", short) == re.sub(r"(.)\1+", r"\1", long):
			# Nur der Doppelbuchstabe unterscheidet die Woerter.
			if len(short) < _RAW_DOUBLE_LETTER_LEN:
				return True
		elif _spelling_canon(short, doubles=False) != _spelling_canon(long, doubles=False):
			# Ein Doppelbuchstabe und dazu 'z' / 's', 'our' / 'or' oder 're' / 'er'.
			return True
	for x, y in spellings:
		short, long = sorted((x, y), key=len)
		if (short, long) not in _APOSTROPHE_VARIANTS:
			return True
	return False


# Ab dieser Laenge ist ein Teil eines zusammengesetzten Worts kein kurzes
# eigenes Wort mehr ('hard style'); darunter behaelt die Zahl ihren Schutz.
_RAW_JOIN_PART_LEN = 4
# Unter dieser Laenge ist ein Doppelbuchstabe oft ein anderes Wort
# ('later'/'latter'); laengere Paare mit EINEM Buchstaben mehr liegen ohnehin
# ueber 92 (ab 93,3). Gleich lange Paare mit dem Doppelbuchstaben an anderer
# Stelle ('feeling'/'felling') laesst schon _spelling_variant nicht gelten.
# Kommt zum Doppelbuchstaben eine zweite Schreibvariante, bleibt die Zahl bei
# jeder Laenge roh (_keeps_raw_ratio).
_RAW_DOUBLE_LETTER_LEN = 7


# Apostroph-Kurzformen, die wie eine Verlaengerung aussehen (kern2 B7).
_APOSTROPHE_VARIANTS = frozenset({("til", "till")})


# ==============================
# REMIX-MATCH
# ==============================

def remix_status_matches(spotify_title: str, page_text: str, mode: str, *,
						 spotify_first: bool | None = None) -> bool:
	"""Prüft ob Remix-Identitaet UND Mix-Typ zwischen Spotify und Shop kompatibel sind.

	page_text ist bei mode='beatport' der nackte Mix-Name ('Mbk Heem Remix',
	'Extended Mix'), sonst der Shop-Titel MIT allen Klammern ('Fire (Mike
	Remix) (Extended Mix)', SoundCloud/Hardtunes/Blackreaper auch mit Artist
	davor). Der Remixer wird in jedem Qualifier gesucht und als GANZER Name
	verglichen (artist_names_match) — frueher in allen Zweigen als
	Teilstring: 'Ian' passte zu 'Brian Remix', 'MBK' zu 'Mbk Heem Remix',
	'Enfor' zu 'Enforcer Remix' (Audit 30.11.2026, utils.py:994/1005/1016,
	Nachtrag 3). Ein namenloser Remix ('(Remix)') passt nur zu namenlos.
	spotify_first: Richtungsregel fuer Laenderkuerzel am Remixer
	(_remixers_match); ohne Angabe gerichtet ausser bei Beatport. Beatport
	verlangt sie nur, wenn das Kuerzel dort in Klammern am Remixer steht
	(BeatportSearch._mix_ok; Audit 04.12.2026)."""

	# --- Content-Variante (Instrumental/Acapella) muss EXAKT passen ---
	# Unabhaengig von Remix/Mix-Typ: ein Vocal-Track darf nie durch ein
	# Instrumental (oder Acapella) ersetzt werden und umgekehrt.
	if not content_variant_matches(spotify_title, page_text or ""):
		return False

	# --- Mix-Typ-Kompatibilitaet (extended/original/radio etc.) ---
	# Bei Beatport wird das separat in _mix_ok geprüft, daher hier nur für andere Shops.
	if mode != "beatport":
		sp_mix = extract_mix_type(spotify_title)
		pg_mix = extract_mix_type(page_text)
		if not mix_types_compatible(sp_mix, pg_mix):
			return False
	elif page_text is None:
		return False

	# --- Gemixte Compilation-Fassung (DJ Mix/Mixed/...) muss EXAKT passen ---
	# 'DJ Mix' ist Mix-Typ None und ging gegen 'Paranoia' bzw. den Radio Edit
	# als Upgrade durch (Audit 30.11.2026).
	if compilation_markers(spotify_title) != compilation_markers(page_text or "", bare=(mode == "beatport")):
		return False

	# --- Remix-Autor-Kompatibilitaet ---
	sp_remixers = _remix_qualifiers(spotify_title)
	pg_remixers = _remix_qualifiers(page_text or "", bare=(mode == "beatport"))
	if not sp_remixers:
		# Kein Remix auf Spotify -> nur matchen wenn Shop-Track ebenfalls kein Remix
		return not pg_remixers
	if not pg_remixers:
		return False
	# Gleiche Remix-Art: 'Ran-D Extended VIP Mix' ist kein 'Ran-D Remix' —
	# seit Mix-Woerter hinter dem Remix-Wort stoeren nicht mehr.
	pg_bare = mode == "beatport"
	if _qualifier_markers(spotify_title, _REMIX_KIND_KEYS) != _qualifier_markers(page_text, _REMIX_KIND_KEYS, pg_bare):
		return False
	# Spotify-Remixer zuerst, gerichtet ausser bei Beatport (eigene Regel).
	if spotify_first is None:
		spotify_first = mode != "beatport"
	return _remixers_match(sp_remixers, pg_remixers, spotify_first=spotify_first)


# ==============================
# FASSUNG (gemeinsame Versionspruefung)
# ==============================
# Fassungs-Zusaetze: (Schluessel, Regex auf dem normalisierten Titel). Jeder
# zaehlt nur als GANZES Wort ('Alive' ist kein Live, 'Reverberation' kein
# Reverb, 'Pitch Black' nicht Pitched).
_VERSION_MARKERS = (
	("instrumental", r"instrumentals?"),
	("acapella", r"a\s?c?cap+el+as?"),
	("karaoke", r"karaoke"),
	# 'V.I.P.' mit Punkten ist dieselbe Remix-Art (Audit 30.11.2026, kern2 A1).
	("vip", r"v\.?i\.?p\.?"),
	("dub", r"dub"),
	("live", r"live"),
	("acoustic", r"acoustic|unplugged"),
	("demo", r"demo"),
	# 'Re-Mastered' (normalisiert 're mastered'), Audit 30.11.2026, kern2 A6.
	("remaster", r"re\s?master(?:ed)?"),
	("rerecord", r"re\s?recorded|taylor\s?s version"),
	("mono", r"mono"),
	("orchestral", r"orchestral"),
	("nightcore", r"nightcore"),
	("slowed", r"slowed"),
	("ultraslowed", r"ultra\s?slowed"),
	("sped_up", r"sped(?:\s?up)?|speed\s?up"),
	("bass_boosted", r"bass\s?boost(?:ed)?"),
	("reverb", r"reverb"),
	("reverbed", r"reverbed"),
	("pitched", r"pitched"),
	("tiktok", r"tik\s?tok"),
	("chipmunk", r"chipmunk"),
	("8d", r"8d"),
	("mashup", r"mash\s?up"),
	("megamix", r"megamix"),
	("reprise", r"reprise"),
	("bootleg", r"bootleg"),
	("rework", r"re\s?work"),
	("flip", r"flip"),
	("re_edit", r"re\s?edit"),
	# 'Re-Rub' ist eine eigene Fassung wie ein Re-Edit: '(Re Rub)' passt zu
	# '(Extended Re Rub)', nicht zum schlichten Extended Mix (Audit
	# 04.12.2026: Lisa Lashes "Lookin' Good").
	("re_rub", r"re\s?rub"),
	("refix", r"refix"),
	("remix", r"remix(?:ed)?|rmx|re\s?mix"),
	# Audit 30.11.2026: weitere eigene Fassungen.
	("cover", r"cover"),
	("remode", r"remode"),
	("remake", r"remake"),
	("stripped", r"stripped"),
	("piano", r"piano"),
	("lofi", r"lo\s?fi"),
	("dj_mix", r"dj\s?mix"),
	("mixed", r"mixed"),
	("continuous_mix", r"continuous\s?mix"),
	("mix_cut", r"mix\s?cut"),
	("intro", r"intro"),
	("outro", r"outro"),
	# Beatport-Fassung 'DJ Tool' (Audit 30.11.2026, kern2 B3).
	("dj_tool", r"dj\s?tools?"),
)

_VERSION_MARKER_RES = tuple(
	(key, re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])"))
	for key, pattern in _VERSION_MARKERS
)
# Fassungswort mit direkt angehaengter Zahl ('VIP2024', 'Dub001', 'Edit2024'):
# Uploader schreiben Jahr oder Nummer oft ohne Leerzeichen an, der Zusatz
# zaehlte dann nicht (Audit 01.12.2026, kern3 C1).
_GLUED_VERSION_WORD_RE = re.compile(
	r"(?<![a-z0-9])(" + "|".join(pattern for _, pattern in _VERSION_MARKERS)
	+ r"|part|pt|chapter|chap|edit|mix|version)(?=\d)"
)


# Zahl direkt VOR dem Fassungswort ('2024VIP', '2024Remix');
# nur Fassungswoerter, die mit einem Buchstaben beginnen ('8d' nicht).
_GLUED_NUMBER_VERSION_RE = re.compile(
	r"(?<=\d)(" + "|".join(pattern for _, pattern in _VERSION_MARKERS if pattern[0].isalpha())
	+ r")(?![a-z0-9])"
)


def _split_glued_numbers(t: str) -> str:
	"""'vip2024' -> 'vip 2024', '2024vip' -> '2024 vip' im normalisierten
	Text (kern3 C1)."""
	return _GLUED_NUMBER_VERSION_RE.sub(r" \1", _GLUED_VERSION_WORD_RE.sub(r"\1 ", t))


# Mix-Angabe mit Jahreszahl ('(2024 Version)', '- Edit 2024', '(1999
# Rework)'): eine Neuauflage, nicht das Original (kern3 C2).
_YEAR_RE = re.compile(r"(?<![a-z0-9])(?:19|20)\d\d(?![a-z0-9])")
_YEAR_VERSION_WORD_RE = re.compile(
	r"(?<![a-z0-9])(?:version|edit|mix|extended|re\s?master(?:ed)?|re\s?work)(?![a-z0-9])"
)
# Zahl direkt hinter einem Fassungswort ('Dub 001', 'Live 2024'): sie gehoert
# zur Fassung und muss auf beiden Seiten stehen.
_MARKER_NUMBER_RE = re.compile(
	r"(?<![a-z0-9])(?:" + "|".join(pattern for _, pattern in _VERSION_MARKERS) + r")\s(\d+)(?![a-z0-9])"
)
# Klammer, die nur ein Jahr oder eine Versionsnummer traegt ('2024', 'v2',
# 'version 2'); neben einer Mix-Angabe eine Fassungs-Angabe.
# Auch Kurzjahr ('2k24') und nackte Nummer ('(2)', '(1)'): ob Neuauflage,
# Teil oder Upload-Doublette ist offen, also fail-closed.
_NUMBER_ONLY_PIECE_RE = re.compile(r"\d+(?:k\d\d)?|v\.?\s?\d+|version\s\d+")


def _version_years(title: str) -> set:
	"""Jahreszahlen aus Mix-Angaben (Klammer oder Segment) mit Version/Edit/
	Mix/Extended/Remaster/Rework und jede Zahl direkt hinter einem
	Fassungswort ('Dub001', 'Live 2024'); eine Zahl im Haupttitel
	('1999', 'Summer 2012', 'Live2024') ist kein Fassungs-Zusatz.

	Eine eigene Klammer neben einer Mix-Angabe, die nur ein Jahr oder eine
	Versionsnummer traegt ('(Extended Mix) (2024)', '[2024]', '(V2)',
	'(Version 2)'), ist ebenso ein Fassungs-Zusatz. Vorher zaehlte sie nicht,
	und SoundCloud._numbers_ok liess sie ohne Klammerinhalte durch
	(02.12.2026)."""
	years = set()
	pieces = _title_pieces(title)
	mix_spec = any(
		kind != "body" and (extract_mix_type(part) or _MIX_GENERIC_TAIL_RE.search(" " + normalize(part)))
		for kind, part in pieces
	)
	for kind, part in pieces:
		if kind == "body":
			continue
		pt = _split_glued_numbers(normalize(part))
		if _YEAR_VERSION_WORD_RE.search(pt):
			years.update(_YEAR_RE.findall(pt))
		years.update(_MARKER_NUMBER_RE.findall(pt))
		if kind == "bracket" and mix_spec and _NUMBER_ONLY_PIECE_RE.fullmatch(pt):
			years.add(pt.split()[-1])
	return years


def _version_years_match(a: str, b: str) -> bool:
	"""Jede Jahreszahl einer Jahres-Fassung steht auf beiden Seiten gleich
	oft — auch im Haupttitel der anderen Seite: 'Fire - Extended Mix 2024' =
	'Fire 2024 (Extended Mix)', aber 'Never Let Me Go Tonight' ist nicht
	'Never Let Me Go Tonight (2024 Version)' (kern3 C2)."""
	ta, tb = _split_glued_numbers(normalize(a)), _split_glued_numbers(normalize(b))
	return all(
		ta.split().count(year) == tb.split().count(year)
		for year in _version_years(a) | _version_years(b)
	)
_ROMAN_VALUES = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
_PART_RE = re.compile(r"(?<![a-z0-9])(?:part|pt|chapter|chap)\.?\s*([0-9]+|[ivx]+)(?![a-z0-9])")
# Freistehende roemische Zahl als Nachfolger ('Street Fighter II'); 'I', 'V'
# und 'X' nicht — das sind auch Woerter bzw. Verbinder ('A x B').
_ROMAN_RE = re.compile(r"(?<![a-z0-9.])(ii|iii|iv|vi|vii|viii|ix)(?![a-z0-9])")


# Woerter einer Mix-Angabe ohne eigene Aussage; was in '(X Edit)'/'(X Mix)'
# sonst noch steht, ist ein Fassungs-Name ('Kick Edit', 'Festival Mix').
_EDIT_NAME_NOISE = frozenset({
	"extended", "club", "original", "radio", "mix", "edit", "version",
	"short", "single", "dj", "friendly", "floorfiller", "clean", "explicit",
	"cut", "dirty", "full", "long",
}) | _NAMELESS_SPEC_WORDS
_EDIT_END_TOKENS = frozenset({"edit", "mix", "version"})
# Namenlose Mix-Angaben aus mehreren Woertern, deren erstes Wort sonst als
# Fassungs-Name zaehlte ('Spotify Edit' -> 'spotify'); nur als ganze Angabe
# (Audit 04.12.2026, KT-04).
_NAMELESS_EDIT_RE = re.compile(_word_re("spotify edit"))
# Mix-Art ohne Mix-Wort ('Extended', 'Original', 'Radio', 'DJ Friendly'):
# zaehlt in _edit_name wie ein Mix-Wort, '(Extended Uptempo)' traegt den
# Namen 'uptempo' wie '(Extended Mix - Uptempo)' (02.12.2026).
_BARE_MIX_TYPE_RE = re.compile("|".join(
	_word_re(p) for _, patterns in _MIX_TYPE_PATTERNS for p in patterns
	if p.split()[-1] not in _GENERIC_MIX_TOKENS
))


def _edit_name(t: str):
	"""Fassungs-Name eines normalisierten Qualifiers, der auf Edit/Mix/Version
	endet ('hardstyle edit' -> 'hardstyle', 'brennan heart extended edit' ->
	'brennan heart'); Fassungs-Zusaetze (VIP, Dub ...) zaehlen dort schon
	selbst und gehoeren nicht zum Namen. Sonst None."""
	toks = t.split()
	# Ein Stil-Name allein ('(Uptempo)', ' - Hardstyle') ist ein Fassungs-Name
	# wie 'Uptempo Edit'. Vorher sperrte ihn nur die Ratio des Basistitels,
	# ab drei Titelwoertern nicht mehr ('Kick Back Tonight (Uptempo)' gegen
	# den Extended Mix 81,0; 02.12.2026).
	if toks and all(tok in _TITLE_STYLE_WORDS for tok in toks):
		return " ".join(toks)
	if not toks:
		return None
	# Ein Zusatz HINTER dem Mix-Wort ('(Extended Mix - Uptempo)', '(Main Mix
	# Reboot)', '(Extended Mix: Raw)') ist ebenso ein Fassungs-Name wie davor
	# ('Uptempo Extended Mix'). Vorher ergab er keinen Namen, und eine
	# namenlose Quelle ('Video Edit') nahm ihn ab ~5 Titelwoertern an
	# (02.12.2026). Werbe-Anhang ('FREE DOWNLOAD')
	# zaehlt nicht. Eine Mix-Art ohne Mix-Wort ('Extended Uptempo') zaehlt wie
	# ein Mix-Wort.
	if toks[-1] not in _EDIT_END_TOKENS:
		if not any(tok in _EDIT_END_TOKENS for tok in toks) and not _BARE_MIX_TYPE_RE.search(t):
			return None
		t = _strip_promo_tail(t)
	# 'Spotify Edit' traegt keinen Namen 'spotify' (KT-04).
	t = _NAMELESS_EDIT_RE.sub(" ", t)
	for _, rx in _VERSION_MARKER_RES:
		t = rx.sub(" ", t)
	# Zahlen ('Remastered 2012 Version') prueft numeric_tokens_match.
	name = [tok for tok in t.split() if tok not in _EDIT_NAME_NOISE and not tok.replace(".", "").isdigit()]
	return " ".join(name) or None


def _edit_names(title: str) -> list[str]:
	"""Fassungs-Namen aller Mix-Angaben ohne Remix ('(Kick Edit)' -> 'kick',
	' - Festival Mix' -> 'festival'), Audit 30.11.2026."""
	out = []
	for kind, part in _title_pieces(title):
		if kind == "body":
			# Stil-Name am Ende des Haupttitels ('Kick Back Uptempo') ist
			# derselbe Fassungs-Name wie '(Uptempo)'/'(Uptempo Extended Mix)';
			# vorn bleibt mindestens ein Wort (02.12.2026).
			# Gelesen wird der Basistitel des Hauptteils (clean_base_title:
			# ohne Credit, ohne 'FREE DOWNLOAD' vorn, ohne Mix-Angabe am
			# Ende) — auf beiden Seiten derselbe Weg. Von hinten: eine Zahl
			# (Jahr, Nummer, 'V2') zaehlt nicht mit, ein Stil-Wort gehoert zum
			# Namen, eine Mix-Angabe ohne Klammer ('... Club Mix 2024') wird
			# abgetrennt; vorn bleibt mindestens ein Wort.
			# Echtlauf Bandcamp 02.12.2026: 'Absolute Hardcore' ergab
			# ['hardcore'], 'Absolute Hardcore Extended Mix' (Slug-Text) [] —
			# das Original wurde statt des Extended Mix genommen.
			# Gegenpruefung 02.12.2026: mit 'FREE DOWNLOAD' vorn und mit Jahr
			# hinter der Mix-Angabe ebenso; in 'Feel The Hardstyle 2024
			# Hardstyle Extended Mix' zaehlen BEIDE Stil-Woerter (der
			# Stil-Mix ist nicht das Original).
			words = normalize(clean_base_title(part)).split()
			tail = []
			steps = 0
			while len(words) > 1 and steps < 32:   # Obergrenze: sehr lange Titel
				steps += 1
				last = words[-1]
				if _NUMBER_ONLY_PIECE_RE.fullmatch(last):
					words.pop()
				elif last in _TITLE_STYLE_WORDS:
					tail.append(words.pop())
				else:
					base = normalize(clean_base_title(" ".join(words))).split()
					if not base or len(base) >= len(words) or words[:len(base)] != base:
						break
					words = base
			if tail:
				out.append(" ".join(reversed(tail)))
			continue
		if _remix_qualifiers("(" + part + ")"):
			continue
		# '$' wie im Artist-Vergleich ('A$AP Rocky Edit'); ohne
		# Credit ('Extended Mix feat. X' ist kein Name 'feat x').
		name = _edit_name(normalize(strip_credit(part).replace("$", "s")))
		if name:
			out.append(name)
	return out


def _version_markers(title: str) -> Counter:
	"""Wie oft jeder Fassungs-Zusatz im Titel steht ('Live Forever (Live)'
	-> live: 2). Teil/Kapitel zaehlt mit Nummer ('part 2'), roemisch wie
	arabisch.

	Ein Zusatz im Haupttitel zaehlt getrennt ('body:live'): 'Live Wire' ist
	nicht 'Wire - Live', 'Dub Siren' nicht 'Siren (Dub)' (Audit
	30.11.2026)."""
	t = normalize(title)
	found = Counter()
	for kind, part in _title_pieces(title):
		pt = _split_glued_numbers(normalize(part))
		zone = "body:" if kind == "body" else ""
		for key, rx in _VERSION_MARKER_RES:
			n = len(rx.findall(pt))
			if n:
				found[zone + key] += n
		if kind == "body":
			continue

	def _part(m):
		num = m.group(1)
		found["part " + str(_ROMAN_VALUES.get(num, num.lstrip("0") or "0"))] += 1
		return " "

	rest = _PART_RE.sub(_part, t)
	for m in _ROMAN_RE.finditer(rest):
		found["nr " + str(_ROMAN_VALUES[m.group(1)])] += 1
	return found


_COMPILATION_KEYS = frozenset({"dj_mix", "mixed", "continuous_mix", "mix_cut"})
# Art des Remixes: 'Ran-D Extended VIP Mix' ist nicht 'Ran-D Remix'.
_REMIX_KIND_KEYS = frozenset({"vip", "bootleg", "rework", "flip"})


def _qualifier_markers(text: str, keys, bare: bool = False) -> Counter:
	"""Zaehlt die Fassungs-Zusaetze aus keys in Klammern und am Ende eines
	Segments bzw. des Haupttitels — nicht als Titelwort vorn ('Mixed
	Feelings', 'Artist - VIP Lounge'). bare=True: der ganze Text ist ein
	Mix-Name."""
	found = Counter()
	for kind, part in _title_pieces(text or ""):
		pt = normalize(part)
		for key, rx in _VERSION_MARKER_RES:
			if key not in keys:
				continue
			for m in rx.finditer(pt):
				at_end = m.end() == len(pt) and (kind == "segment" or m.start() > 0)
				# Ein Segment, das eine Mix-Angabe ist ('- Mixed Version', '- DJ
				# Mix Edit', '- Mixed by Tom'), zaehlt wie eine Klammer (Audit
				# 30.11.2026, kern2 A5); 'Artist - Mixed Feelings' nicht.
				mix_segment = kind == "segment" and bool(
					_MIX_GENERIC_TAIL_RE.search(pt) or pt.startswith("mixed by "))
				if bare or kind == "bracket" or at_end or mix_segment:
					found[key] += 1

	return found


def compilation_markers(text: str, bare: bool = False) -> Counter:
	"""Zusaetze der gemixten Compilation-Fassung ('DJ Mix', 'Mixed',
	'Continuous Mix', 'Mix Cut') mit Anzahl. Gezaehlt in Klammern und am
	Ende eines Segments bzw. des Haupttitels ('Paranoia - Mixed'), nicht als
	Titelwort vorn ('Mixed Feelings', 'Artist - Mixed Feelings').
	bare=True: der ganze Text ist ein Mix-Name (Beatport 'DJ Mix').

	Zwei Titel meinen nur dann dieselbe Fassung, wenn die Zaehlung gleich
	ist: 'DJ Mix' ist Mix-Typ None, und Bandcamp/Beatport ersetzten
	'Paranoia' bzw. den Radio Edit durch die Compilation-Fassung (Audit
	30.11.2026)."""
	return _qualifier_markers(text, _COMPILATION_KEYS, bare)


def same_version(spotify_title: str, cand_title: str, *, spotify_first: bool = False,
				 strict_country: bool = False) -> bool:
	"""Meint cand_title dieselbe Fassung wie spotify_title — oder nur eine
	laengere Mix-Art derselben Fassung (Radio Edit/Original -> Extended/Club)?

	Beide Titel OHNE Artist-Praefix uebergeben (nur den Titel mit allen
	Klammern und Zusaetzen); ein Artist-Name wie 'Live Element' zaehlte sonst
	als Zusatz. Den Basistitel (clean_base_title) und die Laenge prueft die
	Funktion NICHT — das bleibt beim Aufrufer.

	Andere Fassung (False), sobald
	- ein Fassungs-Zusatz auf einer Seite oefter steht als auf der anderen
	  (_VERSION_MARKERS: VIP, Dub, Live, Acoustic/Unplugged, Remaster(ed),
	  Re-Recorded, Nightcore, Slowed, Sped (Up), Bass Boosted, Reverb(ed),
	  Pitched, TikTok, Chipmunk, 8D, Mashup, Megamix, Reprise, Bootleg,
	  Rework/Re-Work, Flip, Re-Edit, Refix, Remix/Rmx/Re-Mix/Remixed, Cover,
	  Remode, Remake, Stripped, Piano, Lo-Fi, Instrumental, Acapella,
	  Karaoke, DJ Mix/Mixed/Continuous Mix/Mix Cut, Intro, Outro,
	  Part/Pt./Chapter + Nummer, roemische Nachfolger-Zahl) — egal in welcher
	  Klammer oder hinter welchem Trenner; im Haupttitel zaehlt ein Zusatz
	  getrennt ('Live Wire' ist nicht 'Wire - Live'), am Ende des
	  Haupttitels wie ein Qualifier ('Fire VIP' = 'Fire (VIP)'); ein
	  Titelwort, das beide Seiten tragen ('Live Forever', 'Remastered
	  Soul'), ist kein Zusatz; ein Fassungswort mit angehaengter Zahl
	  ('VIP2024', 'Dub001') zaehlt wie das Wort (kern3 C1),
	- eine Mix-Angabe mit Jahreszahl ('(2024 Version)', '- Edit 2024') nicht
	  mit derselben Jahreszahl auf der anderen Seite steht (kern3 C2),
	- ein Fassungs-Name in einer Mix-Angabe verschieden ist ('(Kick Edit)',
	  ' - Festival Mix'; 'Hardstyle Edit' -> 'Hardstyle Extended Mix' passt,
	  ein schlichtes 'Edit'/'Radio Edit'/'Album Version' hat keinen Namen),
	- die Remixer verschieden sind (ganze Namen, artist_names_match;
	  namenlos passt nur zu namenlos),
	- die Mix-Art kein Upgrade ist (mix_types_compatible: kein Downgrade,
	  lange Quelle nur dieselbe lange Mix-Art).
	Zusaetze ohne Aussage ('[FREE DL]', '| FREE DOWNLOAD', 'OUT NOW',
	'[HN042]', 'Official Audio', 'Premiere') stoeren nicht. Leerer Titel:
	False.
	spotify_first=True (SoundCloud, Bandcamp, Hardtunes, Blackreaper):
	Remixer- und Fassungs-Namen nach der Richtungsregel fuer Laenderkuerzel
	(_remixers_match); ohne Schalter (Beatport) ungerichtet.
	strict_country=True (Spotify-Schritt): ein Laenderkuerzel am Remixer
	bzw. Fassungs-Namen zaehlt nur, wenn es auf BEIDEN Seiten gleich ist
	(Audit 04.12.2026, fuenfte Welle, Paket rk: der Schritt tauscht selbst
	in der Playlist; vorher schuetzte ihn bei 'dBL (UK) Remix' nur der
	falsche Basistitel 'faith uk')."""
	if not spotify_title or not cand_title:
		return False
	if _version_markers(spotify_title) != _version_markers(cand_title):
		return False
	if not _version_years_match(spotify_title, cand_title):
		return False
	# Fassungs-Namen als ganze Namen ('Dr. Peacock Edit' = 'Dr Peacock
	# Extended Mix'), Audit 30.11.2026.
	if not _remixers_match(_edit_names(spotify_title), _edit_names(cand_title), spotify_first, strict_country):
		return False
	if not _remixers_match(_remix_qualifiers(spotify_title), _remix_qualifiers(cand_title), spotify_first,
						   strict_country):
		return False
	cand_mix = extract_mix_type(cand_title)
	# Eine namenlose Fassungs-Angabe NUR beim Kandidaten ('Fire' -> 'Fire
	# (Album Version)', 'Radio Edit' -> 'Video Edit') ist kein Upgrade, ausser
	# der Kandidat ist eine lange Mix-Art ('Album Extended Mix'). Vorher
	# schuetzte davor allein der Basistitel, der das Wort behielt (02.12.2026).
	sp_nameless = _nameless_spec_set(spotify_title)
	if (not _nameless_spec_set(cand_title) - _STANDARD_SPEC_WORDS <= sp_nameless
			and cand_mix not in _LONG_MIX_TYPES):
		return False
	sp_mix = extract_mix_type(spotify_title)
	# Umgekehrt ist zu einer ausdruecklich genannten Fassung ('Album Version',
	# 'Main Mix') eine kurze Mix-Art (Radio Edit, Single, Short) kein Upgrade:
	# als Mix-Typ None liess sie sonst jede laengere Kurzfassung zu
	# (02.12.2026; vorher sperrte der Basistitel).
	if sp_nameless and sp_mix is None and cand_mix in _SHORT_MIX_TYPES:
		return False
	return mix_types_compatible(sp_mix, cand_mix)
