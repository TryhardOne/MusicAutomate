"""
Beatport OAuth2 Password Grant + Refresh + Token-Cache.

Hintergrund:
    www.beatport.com ist seit ca. 2026-05 hinter Cloudflare Bot Management.
    Das alte HTML-Scrape-Pattern (build_id aus _next/static) funktioniert
    nicht mehr und ist auch mit curl_cffi/cloudscraper/Selenium nicht
    umgehbar. Die offizielle API api.beatport.com/v4/ ist dagegen frei
    erreichbar und unterstuetzt OAuth2 Password Grant.

User-Setup:
    In den Einstellungen (Beatport-Login / Beatport-Passwort). Der Username
    steht in der config.json ("beatport_username"); das Passwort landet im
    Windows Credential Manager (Eintrag MusicAutomate/beatport_password),
    nicht in der Datei.

    Tokens werden in %APPDATA%/MusicAutomate/beatport_tokens.json gecached
    und automatisch refresht. Wenn der Refresh fehlschlaegt, wird ein neuer
    Password Grant ausgefuehrt.
"""

import json
import os
import time
import threading
from urllib.parse import parse_qs, urlparse

import requests

from musicautomate.core.config import Config, APP_DATA_DIR
from musicautomate.core.i18n import t


API_BASE = "https://api.beatport.com/v4"
LOGIN_URL = f"{API_BASE}/auth/login/"
AUTHORIZE_URL = f"{API_BASE}/auth/o/authorize/"
TOKEN_URL = f"{API_BASE}/auth/o/token/"
REDIRECT_URI = f"{API_BASE}/auth/o/post-message/"

TOKEN_FILE = APP_DATA_DIR / "beatport_tokens.json"

# Public client_id aus dem Beatport API-Docs JS-Bundle (api.beatport.com/v4/docs/).
# Rotiert selten; bei "invalid_client"-Response neu extrahieren via:
#   curl https://api.beatport.com/v4/docs/ -> JS-Bundles ziehen
#   grep -oE 'client_id\s*[:=]\s*"[A-Za-z0-9_-]{20,80}"' bundle.js
CLIENT_ID = "0GIvkCltVIuPkkwSJHp6NDb3s0potTjLBQr388Dd"

# Refresh-Token-Antworten kommen mit expires_in (Sekunden). Wir refreshen
# 60s vor Ablauf, um Race-Conditions zu vermeiden.
REFRESH_SAFETY_MARGIN = 60

# Drosselt Beatport (429) oder antwortet mit 5xx, ruht die Anmeldung so lange
# (Sek.), statt dass jeder Track erneut Refresh und Login schickt.
AUTH_RETRY_PAUSE = 300


class BeatportAuthError(Exception):
	pass


class BeatportAuth:
	"""
	Holt und cached OAuth2-Tokens fuer api.beatport.com.

	Thread-safe NUR bei geteilter Instanz: Der per-Instanz-Lock serialisiert
	Login/Refresh ausschliesslich zwischen Aufrufern, die DIESELBE BeatportAuth
	teilen. Parallele Sucher (ExtendedFinder) MUESSEN daher eine gemeinsame
	Instanz nutzen (ExtendedFinder reicht sie via BeatportSearch(auth=...) durch)
	— sonst hat jeder Worker seinen eigenen Lock und es gibt keine
	Cross-Thread-Serialisierung. _save_cache schreibt atomar (temp + os.replace),
	damit parallele Writes die Token-Datei nicht halb beschreiben.
	"""

	def __init__(self, log=None):
		self._log = log or (lambda _: None)
		self._lock = threading.Lock()
		self._access_token: str | None = None
		self._refresh_token: str | None = None
		self._expires_at: float = 0.0
		# Fehlschlag-Merker, nur fuer diese Instanz (ExtendedFinder baut pro Lauf
		# eine neue — nach einer Passwort-Korrektur geht es wieder): Login mit
		# 400/401/403 = falsche Zugangsdaten, kein weiterer Versuch; 429/5xx =
		# Pause bis _pause_until (Audit 30.11.2026).
		self._login_failed: bool = False
		self._pause_until: float = 0.0
		self._load_cache()

	# ==============================
	# PUBLIC
	# ==============================

	def get_access_token(self) -> str | None:
		"""Gibt einen gueltigen Access-Token zurueck. None bei Fehler."""
		with self._lock:
			# Pause nach 429/5xx gilt auch mit gueltigem Token: auch die Suche
			# ruht (pause(), Audit 04.12.2026, BP-04). Der Aufrufer wertet None
			# als errored, der Track bleibt "Unvollständig".
			if time.time() < self._pause_until:
				return None
			if self._access_token and time.time() < self._expires_at - REFRESH_SAFETY_MARGIN:
				return self._access_token

			# Gemerkter Fehlschlag: nicht pro Track erneut gegen das Konto
			# hämmern (falsches Passwort, gescheiterter OAuth-Ablauf).
			if self._login_failed:
				return None

			# Token abgelaufen oder nie geholt — refresh oder neu authentifizieren.
			if self._refresh_token and self._try_refresh():
				return self._access_token
			if time.time() < self._pause_until:
				# Refresh gedrosselt (429/5xx): nicht auf den Login durchfallen.
				return None
			if self._login_and_authorize():
				return self._access_token
			return None

	def invalidate(self) -> None:
		"""Forciert eine Neu-Authentifizierung beim naechsten Call. Bei 401-Antwort vom Search-Endpoint."""
		with self._lock:
			self._access_token = None
			self._expires_at = 0.0
			# Refresh-Token wird beibehalten — er ist meist noch gueltig auch
			# wenn der Access-Token revoked wurde.

	def pause(self, status: int) -> None:
		"""Die Such-API drosselt (429) oder stoert (5xx): Beatport fuer
		AUTH_RETRY_PAUSE ruhen lassen. Alle Sucher teilen diese Instanz, also
		liefert get_access_token bis dahin None (Audit 04.12.2026, BP-04)."""
		with self._lock:
			self._pause_until = time.time() + AUTH_RETRY_PAUSE
		self._log(t("Beatport: Suche antwortet {status} — Beatport ruht {sec} s").format(
			status=status, sec=AUTH_RETRY_PAUSE))

	# ==============================
	# PRIVATE
	# ==============================

	def _load_cache(self) -> None:
		if not TOKEN_FILE.exists():
			return
		try:
			with open(TOKEN_FILE, "r", encoding="utf-8") as f:
				data = json.load(f)
			self._access_token = data.get("access_token")
			self._refresh_token = data.get("refresh_token")
			self._expires_at = float(data.get("expires_at", 0))
		except (json.JSONDecodeError, OSError, ValueError):
			# Korrupte Cache-Datei — ignorieren, beim naechsten Grant neu schreiben.
			pass

	def _save_cache(self) -> None:
		# Atomar schreiben: erst in eine Temp-Datei, dann os.replace. Sonst
		# koennen parallele Worker (oder ein Crash mitten im Write) eine halb
		# geschriebene Token-Datei hinterlassen, die _load_cache nur dank
		# JSONDecodeError-Swallow nicht crasht.
		tmp = f"{TOKEN_FILE}.{os.getpid()}.tmp"
		try:
			with open(tmp, "w", encoding="utf-8") as f:
				json.dump({
					"access_token": self._access_token,
					"refresh_token": self._refresh_token,
					"expires_at": self._expires_at,
				}, f)
			os.replace(tmp, TOKEN_FILE)
		except OSError as e:
			self._log(t("Beatport Auth: Token-Cache nicht schreibbar: {err}").format(err=e))
			try:
				if os.path.exists(tmp):
					os.remove(tmp)
			except OSError:
				pass

	def _pause(self, status: int) -> None:
		"""Beatport drosselt oder stoert: Anmeldung fuer AUTH_RETRY_PAUSE ruhen lassen."""
		self._pause_until = time.time() + AUTH_RETRY_PAUSE
		self._log(t("Beatport Auth: Beatport antwortet {status} — Anmeldung ruht {sec} s").format(
			status=status, sec=AUTH_RETRY_PAUSE))

	def _give_up(self) -> None:
		"""Anmeldung scheitert ohne Drosselung (falsches Passwort, abgelehnter
		Client, unerwartete Antwort): kein weiterer Login in diesem Lauf, sonst
		schickt jeder Track einen neuen Passwort-Login (Audit 04.12.2026, BP-02)."""
		self._login_failed = True
		self._log(t("Beatport Auth: keine weiteren Login-Versuche in diesem Lauf"))

	def _apply_token_response(self, data: dict) -> None:
		self._access_token = data.get("access_token")
		# Beatport rotiert den Refresh-Token bei jedem Refresh — alten Wert
		# nur behalten wenn die Antwort keinen neuen liefert (Spec-konform).
		if data.get("refresh_token"):
			self._refresh_token = data["refresh_token"]
		expires_in = float(data.get("expires_in", 3600))
		self._expires_at = time.time() + expires_in
		self._save_cache()

	def _try_refresh(self) -> bool:
		try:
			r = requests.post(
				TOKEN_URL,
				data={
					"client_id": CLIENT_ID,
					"grant_type": "refresh_token",
					"refresh_token": self._refresh_token,
				},
				timeout=20,
			)
			if r.status_code != 200:
				self._log(t("Beatport Auth: Refresh fehlgeschlagen ({status}): {text}").format(
					status=r.status_code, text=r.text[:200]))
				# Refresh-Token nur bei echten Auth-Fehlern (400/401,
				# invalid_grant) verwerfen. Bei 429/5xx ist er weiterhin
				# gueltig — Verwerfen erzwang unnoetig den vollen
				# Passwort-Login (Audit 2026-08-31).
				if r.status_code in (400, 401):
					self._refresh_token = None
				elif r.status_code == 429 or r.status_code >= 500:
					self._pause(r.status_code)
				return False
			self._apply_token_response(r.json())
			self._log(t("Beatport Auth: Token refresht"))
			return True
		except (requests.RequestException, ValueError) as e:
			self._log(f"Beatport Auth: Refresh-Exception: {e}")
			return False

	def _login_and_authorize(self) -> bool:
		"""
		Beatport OAuth2 Authorization Code Flow in drei Schritten:
			1. POST /auth/login/ — Session-Cookie + CSRF
			2. GET  /auth/o/authorize/ — Authorization Code via 302-Redirect
			3. POST /auth/o/token/ — Code gegen Access+Refresh-Token tauschen

		Der historische Password Grant (grant_type=password) ist auf Beatport
		nicht (mehr) freigeschaltet und antwortet mit "invalid_grant" — egal
		ob die Credentials stimmen.
		"""
		cfg = Config()
		username = (cfg.get("beatport_username", "") or "").strip()
		password = cfg.get("beatport_password", "") or ""

		if not username or not password:
			self._log(t("Beatport Auth: kein Username/Passwort konfiguriert — Beatport-Suche deaktiviert. "
					  "Trage 'beatport_username' und 'beatport_password' in den Settings ein."))
			return False

		try:
			with requests.Session() as s:
				# Step 1: Login -> Session-Cookies
				r = s.post(
					LOGIN_URL,
					json={"username": username, "password": password},
					timeout=20,
				)
				if r.status_code != 200:
					detail = r.text[:200]
					self._log(t("Beatport Auth: Login fehlgeschlagen ({status}): {detail}").format(
						status=r.status_code, detail=detail))
					if r.status_code == 403:
						self._log(
							t("Hinweis: Beatport will den Beatport-Username (oder die E-Mail, "
							  "mit der du dich auf beatport.com einloggst) und das dazugehoerige "
							  "Passwort. Pruefe in den Settings, ob beide Felder exakt deinem "
							  "Login auf https://www.beatport.com entsprechen.")
						)
					# 429/5xx: ruhen; jede andere Antwort (falsches Passwort, 404/405
					# bei verlegtem Endpunkt): kein weiterer Login in diesem Lauf.
					if r.status_code == 429 or r.status_code >= 500:
						self._pause(r.status_code)
					else:
						self._give_up()
					return False
				login_data = r.json() if r.text else {}
				if not isinstance(login_data, dict) or "email" not in login_data:
					self._log(t("Beatport Auth: Login antwortete nicht erwartet: {data}").format(
						data=str(login_data)[:200]))
					self._give_up()
					return False

				# Step 2: Authorization Code holen — 302 mit ?code=... im Location-Header
				r = s.get(
					AUTHORIZE_URL,
					params={
						"response_type": "code",
						"client_id": CLIENT_ID,
						"redirect_uri": REDIRECT_URI,
					},
					allow_redirects=False,
					timeout=20,
				)
				if r.status_code not in (301, 302, 303, 307, 308):
					self._log(t("Beatport Auth: Authorize lieferte kein Redirect ({status}): {text}").format(
						status=r.status_code, text=r.text[:200]))
					# Drosselung/Stoerung nach erfolgreichem Login: ruhen statt pro
					# Track erneut einloggen (Audit 30.11.2026).
					if r.status_code == 429 or r.status_code >= 500:
						self._pause(r.status_code)
					else:
						self._give_up()
					return False
				location = r.headers.get("Location", "")
				code = parse_qs(urlparse(location).query).get("code", [None])[0]
				if not code:
					self._log(t("Beatport Auth: kein Code in Redirect-Location: {location}").format(
						location=location[:200]))
					self._give_up()
					return False

				# Step 3: Code gegen Token tauschen. RFC 6749 §4.1.3: die Parameter
				# gehoeren in den form-encodeten POST-Body (data=), nicht in den
				# Query-String (params=) — konsistent mit _try_refresh und damit
				# der sensible `code` nicht in der URL/Logs/Proxies landet.
				r = s.post(
					TOKEN_URL,
					data={
						"code": code,
						"grant_type": "authorization_code",
						"redirect_uri": REDIRECT_URI,
						"client_id": CLIENT_ID,
					},
					timeout=20,
				)
				if r.status_code != 200:
					self._log(t("Beatport Auth: Token-Tausch fehlgeschlagen ({status}): {text}").format(
						status=r.status_code, text=r.text[:200]))
					if r.status_code == 429 or r.status_code >= 500:
						self._pause(r.status_code)
					else:
						self._give_up()
					return False
				token_data = r.json()
				if not isinstance(token_data, dict) or not token_data.get("access_token"):
					# 200 ohne Token: kein "Login erfolgreich", kein leerer Cache.
					self._log(t("Beatport Auth: Token-Tausch fehlgeschlagen ({status}): {text}").format(
						status=r.status_code, text=r.text[:200]))
					self._give_up()
					return False
				self._apply_token_response(token_data)
				self._log(t("Beatport Auth: Login erfolgreich (Authorization Code Flow)"))
				return True
		except ValueError as e:
			# Antwort nicht lesbar (kein JSON, kaputtes expires_in): unerwartete
			# Login-Antwort, wie oben kein weiterer Versuch in diesem Lauf.
			# MUSS vor RequestException stehen: requests' JSONDecodeError erbt von
			# beiden und landete sonst im Netzfehler-Zweig (Gegenprüfung 04.12.).
			self._log(f"Beatport Auth: Login-Exception: {e}")
			self._give_up()
			return False
		except requests.RequestException as e:
			# Netzfehler: vorübergehend, der nächste Track darf es erneut versuchen.
			self._log(f"Beatport Auth: Login-Exception: {e}")
			return False
