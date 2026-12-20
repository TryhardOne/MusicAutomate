"""Zentraler Spotify-OAuth-Helfer fuer die MusicAutomate-GUI.

Alle User-Token-Stellen (downloader, extended_finder, followed_artists_check und
die Playlist-Vorschau in spotify_playlist) teilen sich denselben Token-Cache (%APPDATA%/MusicAutomate/.spotify_cache) und
erzeugen ihren spotipy-Client ueber make_spotify(). So liegt die Behandlung des
ab 2026-07-20 moeglichen Refresh-Token-Ablaufs (Spotify-Fehler 'invalid_grant')
an genau einer Stelle.

Spotify-Vorgabe bei invalid_grant: das tote Token VERWERFEN (nicht retryen) und
den User neu durch den Sign-in-Flow schicken. Genau das macht make_spotify
proaktiv beim Erzeugen -- single-threaded, bevor z.B. der ExtendedFinder seinen
ThreadPool startet: gueltiges Token -> direkt nutzen; totes Token -> Cache-Datei
loeschen, kurze Logzeile, frischen Auth-Manager bauen -> der bestehende
open_browser-Flow loest den Neu-Login beim ersten API-Call aus. Fuer den User
quasi unsichtbar, aber das Browser-Popup hat einen erkennbaren Grund.
"""

import socket
import threading
import time
import webbrowser
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlparse

import requests
import spotipy
from urllib3.util.retry import Retry
from spotipy.oauth2 import (
    RequestHandler, SpotifyOAuth, SpotifyOauthError, SpotifyStateError, get_host_port,
)

from musicautomate.core.config import DEFAULTS, SPOTIFY_CACHE_FILE, SPOTIFY_SCOPE
from musicautomate.core.i18n import t
from musicautomate.core.reauth_logic import is_invalid_client, is_invalid_grant

# Verstaendliche Meldung statt spotipys "error: invalid_client, error_description:
# Invalid client secret" (26.09.2026: so sah ein ueberschriebenes Secret aus,
# ohne Hinweis, wo es zu beheben ist).
CREDENTIALS_HINT = ("Spotify Client-ID/-Secret fehlt oder ist ungültig — "
                    "Einstellungen > Spotify API prüfen (Client-ID und Client Secret neu eintragen).")
_PLACEHOLDER_CREDENTIALS = {DEFAULTS["spotify_client_id"], DEFAULTS["spotify_client_secret"]}


class SpotifyCredentialsError(RuntimeError):
    """Client-ID/-Secret fehlen, sind Platzhalter oder werden von Spotify
    abgelehnt (OAuth-Fehler 'invalid_client'). Kein invalid_grant: der Token-
    Cache bleibt erhalten, ein Browser-Login wuerde nichts beheben."""


def check_spotify_credentials(client_id, client_secret) -> None:
    """Leere oder Platzhalter-Zugangsdaten VOR jedem Netzzugriff ablehnen —
    mit Nennung des betroffenen Feldes."""
    for label, value in (("Client-ID", client_id), ("Client Secret", client_secret)):
        text = "" if value is None else str(value).strip()
        if not text or text in _PLACEHOLDER_CREDENTIALS:
            raise SpotifyCredentialsError(f"{t(CREDENTIALS_HINT)} [{label}: {t('fehlt oder Platzhalter')}]")


def credentials_error(exc: SpotifyOauthError) -> SpotifyCredentialsError:
    """Spotifys 'invalid_client' in die verstaendliche Meldung uebersetzen
    (Originalgrund in Klammern, kein Secret)."""
    detail = getattr(exc, "error_description", None) or str(exc)
    return SpotifyCredentialsError(f"{t(CREDENTIALS_HINT)} [{detail}]")

# Serialisiert Check/Discard/Rebuild. Die GUI faehrt zwar nur einen Worker zur
# Zeit, aber der Lock verhindert jeden denkbaren Doppel-Discard / Doppel-Browser,
# falls doch einmal zwei Clients gleichzeitig erzeugt werden.
_LOCK = threading.Lock()
# Ein Thread, der mitten in make_spotify abgewuergt wird (QThread.terminate
# im Shutdown-/Sprachwechsel-Pfad, z.B. die Playlist-Vorschau bei haengendem
# Netz), gibt _LOCK nie frei. Ohne Timeout stuende dann jeder spaetere
# Spotify-Lauf fuer immer; mit Timeout kostet es einmal die Wartezeit, danach
# wird das Lock ausgetauscht (_acquire_shared_lock) und alle weiteren Zugriffe
# laufen sofort (Review 22.09./26.09.2026).
_LOCK_TIMEOUT_S = 30.0
# Token-Beschaffung ALLER Clients serialisieren: seit der Playlist-Vorschau
# koennen zwei Clients (Vorschau + Lauf) gleichzeitig auf demselben Token-
# Cache arbeiten — ein Lock pro Client (Audit 2026-08-31) reichte nur fuer
# die Threads EINES Clients. spotipy liest vor jedem Refresh den Cache neu,
# der zweite Client uebernimmt also das frische Token des ersten.
_TOKEN_LOCK = threading.Lock()
# Haengende Halter (abgebrochener Browser-Login, per terminate() gekillter
# Thread) geben ihr Lock nie frei. Statt bei JEDEM spaeteren Zugriff das
# Timeout abzuwarten, wird das Lock-Objekt nach einem Timeout ausgetauscht:
# der tote Halter behaelt sein altes Objekt, alle anderen laufen mit dem
# neuen weiter — eine Wartezeit und eine Logzeile pro Vorfall (Review
# 26.09.2026).
_SWAP = threading.Lock()


def _acquire_shared_lock(name: str, log):
    """Modul-Lock <name> ('_LOCK' / '_TOKEN_LOCK') mit Timeout holen. Beim
    Timeout den haengenden Halter aufgeben (Lock austauschen, EINE Logzeile)
    und das neue Lock holen. Liefert das tatsaechlich gehaltene Lock-Objekt
    (fuer release) oder None."""
    lock = globals()[name]
    if lock.acquire(timeout=_LOCK_TIMEOUT_S):
        return lock
    with _SWAP:
        if globals()[name] is lock:
            globals()[name] = threading.Lock()
            if log:
                log(t("Spotify-Session-Lock nach {s} s nicht frei — fahre ohne Lock fort.").format(
                    s=int(_LOCK_TIMEOUT_S)))
        lock = globals()[name]
    return lock if lock.acquire(timeout=_LOCK_TIMEOUT_S) else None


def discard_cache(cache_path) -> None:
    """Loescht die Token-Cache-Datei. No-op (kein Fehler), wenn sie fehlt."""
    try:
        Path(cache_path).unlink()
    except FileNotFoundError:
        pass


# Erzwungener Browser-Login ("Jetzt anmelden"): so lange wartet der eigene
# Callback-Server auf den Redirect, danach kommt der Knopf mit Meldung zurueck.
LOGIN_TIMEOUT_S = 300.0

# Read-Timeout der eigentlichen Web-API-Calls (spotipy-Default: 5 s). Die
# Follow-Liste des Watchers sind bei einigen hundert Artists mehrere paginierte Requests, und
# Spotify antwortet zu Stosszeiten gern 5-10 s — mit 5 s flogen Watcher- und
# Playlist-Vorschau regelmaessig auf "Read timed out" (25.10.2026). spotipys
# Retry wiederholt Read-Timeouts NICHT (urllib3 Retry read=False), darum
# hilft nur ein grosszuegigeres Timeout. Gilt fuer ALLE Spotify-Clients.
SPOTIFY_REQUEST_TIMEOUT_S = 20

# Hoechstens so lange folgt der Client einem Retry-After (429/503). urllib3
# deckelt erst bei 6 h; mit 3 Versuchen schliefen Finder-Worker bei einer
# Kontingent-Sperre bis zu 18 h, teils unter dem Playlist-Lock, und Stop weckte
# sie nicht (Audit 30.11.2026, spotify_session.py:378). Nach dem letzten
# Versuch kommt SpotifyException(429), der Track zaehlt als Fehler.
SPOTIFY_RETRY_AFTER_MAX_S = 30


class _CappedRetry(Retry):
    """urllib3-Retry, das Retry-After auf SPOTIFY_RETRY_AFTER_MAX_S deckelt
    (parse_retry_after gibt es in urllib3 1.26 und 2.x)."""

    def parse_retry_after(self, retry_after):
        return min(super().parse_retry_after(retry_after), SPOTIFY_RETRY_AFTER_MAX_S)


def _requests_session():
    """Session wie spotipys eigene (_build_session: dieselben Codes, Versuche
    und Backoff, Read-Timeouts nicht wiederholt), nur mit gedeckeltem
    Retry-After."""
    retry = _CappedRetry(
        total=3,
        connect=None,
        read=False,
        allowed_methods=frozenset(["GET", "POST", "PUT", "DELETE"]),
        status=3,
        backoff_factor=0.3,
        status_forcelist=(429, 500, 502, 503, 504))
    adapter = requests.adapters.HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def describe_network_error(exc: BaseException) -> str:
    """Kurzer, lesbarer Text fuer Netz-/Timeout-Fehler der Spotify-API — statt
    "HTTPSConnectionPool(host='api.spotify.com', port=443): Read timed out.
    (read timeout=5)" in der Statuszeile. Andere Fehler: str(exc)."""
    try:
        from requests import exceptions as rex
    except ImportError:  # pragma: no cover
        return str(exc)
    if isinstance(exc, rex.Timeout):
        return t("Spotify antwortet nicht (Zeitüberschreitung)")
    if isinstance(exc, rex.ConnectionError):
        return t("keine Verbindung zu Spotify (Netzwerk/DNS)")
    return str(exc)
# Poll-Takt des Callback-Servers = Reaktionszeit fuer Abbruch (cancel_check,
# z.B. stop_workers beim Schliessen/Sprachwechsel) und Zeitlimit.
_LOGIN_POLL_S = 0.5
# Socket-Timeout pro ANGENOMMENER Verbindung: eine Verbindung, die nichts
# sendet (Browser-Preconnect, halb offener Socket), hielte handle_request()
# sonst ohne Limit in readline() fest — Abbruch und Zeitlimit kaemen nicht
# mehr dran, stop_workers muesste terminate()n, der Port bliebe verwaist
# (Review 21.10.2026).
_LOGIN_CONN_TIMEOUT_S = 2.0


class _CallbackHandler(RequestHandler):
    """spotipys Redirect-Handler (parse_auth_response_url + Statusseite), aber
    mit Socket-Timeout pro Verbindung: StreamRequestHandler.setup() setzt ihn,
    handle_one_request() faengt den TimeoutError und schliesst die Verbindung
    — die Poll-Schleife in request_auth_code laeuft weiter."""
    timeout = _LOGIN_CONN_TIMEOUT_S


class _CallbackServer(HTTPServer):
    """Exklusiv gebundener Callback-Server.

    HTTPServer setzt SO_REUSEADDR. Unter Windows erlaubt das den Bind NEBEN
    einem aktiven Listener (z.B. spotipys haengender Lauf-Login auf 8888),
    und jede Verbindung landet beim ALTEN Socket: der Redirect-Code kaeme
    hier nie an, "Port belegt" wuerde nie gemeldet, der Nutzer bekaeme nach
    dem Zeitlimit eine falsche Meldung (Review 21.10.2026).
    SO_EXCLUSIVEADDRUSE macht den Bind exklusiv (WinError 10048 statt stillem
    Doppel-Bind); ein erneuter Bind direkt nach server_close() klappt
    trotzdem. Andere Plattformen behalten SO_REUSEADDR: dort schuetzt es
    einen aktiven Listener ohnehin und erlaubt den Re-Bind ueber TIME_WAIT."""
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _start_callback_server(port):
    """Wie spotipys start_local_http_server (gleiche Server-Attribute, die
    RequestHandler.do_GET befuellt), nur exklusiv gebunden und mit
    Verbindungs-Timeout. Raises OSError, wenn der Port belegt ist."""
    server = _CallbackServer(("127.0.0.1", port), _CallbackHandler)
    server.auth_code = None
    server.auth_token_form = None
    server.error = None
    server.state = None
    return server


def request_auth_code(auth, *, log=None, cancel_check=None, timeout_s=LOGIN_TIMEOUT_S) -> str:
    """Oeffnet den Spotify-Login im Browser und wartet auf den Redirect-Code —
    mit Zeitlimit und Abbruch-Pruefung auf einem eigenen Callback-Server.

    spotipys _get_auth_response_local_server wartet OHNE Timeout auf genau
    einen Request (Review 21.10.2026): Tab zugemacht oder Dialog stehen
    gelassen = kein Request = der Worker haengt fuer die ganze Sitzung, der
    Knopf bleibt gesperrt, Port 8888 bleibt gebunden (jeder spaetere Browser-
    Login scheitert mit WinError 10048). Nur "Ablehnen" im Dialog kam je als
    Fehler zurueck. Hier: spotipys RequestHandler (parse_auth_response_url)
    auf einem exklusiv gebundenen Server mit Verbindungs-Timeout
    (_CallbackServer/_CallbackHandler), handle_request() im Poll-Takt mit
    Deadline und cancel_check, server_close() im finally. Ein Request ohne
    Code und ohne Fehler (z.B. Favicon) wird ignoriert, nicht als Fehler
    gemeldet.

    Rueckgabe: der Authorization-Code fuer auth.get_access_token(code=...).
    Raises SpotifyOauthError bei Abbruch, Zeitlimit, belegtem Port, nicht-
    lokaler Redirect URI oder Ablehnung im Dialog (error=access_denied);
    SpotifyStateError bei falschem state.
    """
    info = urlparse(auth.redirect_uri)
    host, port = get_host_port(info.netloc)
    if info.scheme != "http" or host not in ("127.0.0.1", "localhost") or not port:
        # spotipys Alternative waere ein stdin-Prompt — im GUI-Worker unbrauchbar.
        raise SpotifyOauthError(t(
            "Spotify-Login im Browser braucht eine lokale Redirect URI (http://127.0.0.1:<Port>/…), nicht: {uri}"
        ).format(uri=auth.redirect_uri))
    try:
        server = _start_callback_server(port)
    except OSError as exc:
        raise SpotifyOauthError(t(
            "Port {port} für den Spotify-Login ist belegt (hängt noch ein früherer Login?) — MusicAutomate neu starten."
        ).format(port=port)) from exc
    server.timeout = _LOGIN_POLL_S  # handle_request() kehrt ohne Request nach dieser Zeit zurueck
    try:
        auth_url = auth.get_authorize_url()
        if log:
            log(t("Öffne Spotify-Login im Browser..."))
            log(t("Falls sich nichts öffnet, diesen Link manuell aufrufen:"))
            log(auth_url)
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass  # Link steht im Log
        deadline = time.monotonic() + timeout_s
        while server.auth_code is None and server.error is None:
            if cancel_check and cancel_check():
                raise SpotifyOauthError(t("Spotify-Login abgebrochen."))
            if time.monotonic() >= deadline:
                raise SpotifyOauthError(t(
                    "Spotify-Login nicht abgeschlossen — Zeitlimit von {minutes} Minuten erreicht; erneut auf „Jetzt anmelden“ klicken."
                ).format(minutes=f"{timeout_s / 60:g}"))
            server.handle_request()
    finally:
        server.server_close()  # Port sofort wieder frei — auch bei Abbruch/Zeitlimit
    if server.error is not None:
        raise server.error
    state = getattr(server, "state", None)
    if auth.state is not None and state != auth.state:
        raise SpotifyStateError(auth.state, state)
    return server.auth_code


def make_spotify(client_id, client_secret, redirect_uri, *,
                 open_browser=True, log=None,
                 cache_path=SPOTIFY_CACHE_FILE, scope=SPOTIFY_SCOPE,
                 force_login=False, cancel_check=None, login_timeout_s=LOGIN_TIMEOUT_S,
                 _build_auth=None):
    """Liefert einen einsatzbereiten spotipy.Spotify-Client mit geteiltem Cache.

    Bei abgelaufenem/ungueltigem Refresh-Token (invalid_grant) wird der Cache
    verworfen und ein frischer Auth-Manager gebaut; der Browser-Login passiert
    dann ueber den bestehenden open_browser-Flow. Leere/Platzhalter-
    Zugangsdaten lehnt check_spotify_credentials vor Lock und Netz ab
    (SpotifyCredentialsError); ein 'invalid_client' von Spotify — beim Bau
    wie beim spaeteren Token-Refresh — wird ebenfalls als
    SpotifyCredentialsError mit Einstellungs-Hinweis gemeldet (Cache bleibt).
    Andere OAuth-Fehler werden durchgereicht (echte Fehler landen im GUI-
    Errorpfad).

    force_login=True (Einstellungen > Spotify API > "Jetzt anmelden"): das
    Cache-Token wird NICHT wiederverwendet. spotipy oeffnet den Browser sonst
    nur, wenn kein gueltiges Token im Cache liegt — 21.10.2026 war ein fuer
    das falsche Spotify-Konto autorisiertes Token voellig gueltig (alle
    Scopes, Refresh ok): der Knopf oeffnete nie einen Browser und scheiterte
    sofort mit 403 'The user is not registered for this application'.
    Stattdessen laeuft sofort ein neuer Browser-Login mit Spotifys Konto-
    Dialog (show_dialog): dort laesst sich das Konto wechseln ("Nicht du?");
    ohne Dialog wuerde Spotify das im Browser angemeldete Konto still erneut
    freigeben. Der Browser-Schritt laeuft ueber request_auth_code (eigener
    Callback-Server mit Zeitlimit login_timeout_s und cancel_check, z.B.
    Worker._is_cancelled fuer stop_workers) statt spotipys endlos wartendem
    Server; nur der Code-Tausch geht durch den Token-Lock. Abbruch, Zeitlimit
    und Ablehnung im Dialog werfen SpotifyOauthError, BEVOR ein Token
    getauscht wird — der alte Cache bleibt dann unangetastet; ein
    erfolgreicher Login ueberschreibt ihn. Braucht open_browser=True.

    _build_auth ist eine Test-Naht (Default = echtes SpotifyOAuth), damit die
    Entscheidungslogik ohne Netz/Browser/echten Cache pruefbar ist.
    """
    if force_login and not open_browser:
        raise ValueError("force_login braucht open_browser=True")

    def _default_build():
        return SpotifyOAuth(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scope=scope,
            cache_path=str(cache_path),
            open_browser=open_browser,
            # Konto-Dialog nur beim erzwungenen Login; Laeufe re-autorisieren still.
            show_dialog=force_login,
            requests_timeout=15,  # Refresh-POST darf nicht ewig haengen (Token-Lock!)
        )

    build = _build_auth or _default_build
    check_spotify_credentials(client_id, client_secret)

    held = _acquire_shared_lock("_LOCK", log)
    try:
        auth = build()
        # Erzwungener Login: Cache-Token weder lesen noch validieren — es
        # koennte gueltig sein (falsches Konto) und wuerde den Browser verhindern.
        token = None if force_login else auth.cache_handler.get_cached_token()
        if token is not None:
            try:
                # Refresht ein abgelaufenes Access-Token; wirft bei totem
                # Refresh-Token SpotifyOauthError(error='invalid_grant').
                auth.validate_token(token)
            except SpotifyOauthError as exc:
                if is_invalid_client(exc):
                    raise credentials_error(exc) from exc
                if not is_invalid_grant(exc):
                    raise
                discard_cache(cache_path)
                if log and open_browser:
                    log(t("Spotify-Login abgelaufen → Browser zum Neu-Anmelden geöffnet"))
                elif log:
                    # Vorschau-Pfade (Playlist, Artist Watcher) oeffnen nie
                    # einen Browser — das darf die Zeile nicht behaupten.
                    log(t("Spotify-Login abgelaufen — Neu-Anmeldung beim nächsten Start eines Laufs."))
                auth = build()
    finally:
        if held is not None:
            held.release()

    # Der Client wird u.a. vom ExtendedFinder an bis zu 32 Worker-Threads
    # durchgereicht. spotipy holt pro Request auth_manager.get_access_token();
    # der darin liegende Refresh + Cache-Write ist NICHT thread-sicher —
    # parallele Refreshes konnten sich Token/Cache-Datei zerschreiben
    # (Audit 2026-08-31). Ein Lock um genau die Token-Beschaffung
    # serialisiert den kritischen Pfad; die API-Requests bleiben parallel.
    orig_get_access_token = getattr(auth, "get_access_token", None)
    if callable(orig_get_access_token):
        def _locked_get_access_token(*args, **kwargs):
            # Timeout wie bei _LOCK: ein im Browser-Login haengender oder
            # abgewuergter Thread darf nicht jeden spaeteren Client blockieren.
            held = _acquire_shared_lock("_TOKEN_LOCK", log)
            try:
                return orig_get_access_token(*args, **kwargs)
            except SpotifyOauthError as exc:
                # Refresh mitten im Lauf (Token ~1 h) oder Code-Tausch nach dem
                # Erst-Login: invalid_client auch hier verstaendlich melden.
                if is_invalid_client(exc):
                    raise credentials_error(exc) from exc
                raise
            finally:
                if held is not None:
                    held.release()

        auth.get_access_token = _locked_get_access_token

    if force_login:
        # Browser-Login JETZT (nicht erst beim ersten API-Call): Code ueber
        # den eigenen, begrenzten Callback-Server holen — ausserhalb der
        # Locks, damit der Nutzer im Browser keinen anderen Spotify-Client
        # (Vorschau, laufender Finder) blockiert. Abbruch/Zeitlimit/Ablehnung
        # werfen hier, der alte Cache bleibt unangetastet. Nur der Code-
        # Tausch geht durch den Lock-Wrapper (check_cache=False: am alten
        # Token vorbei; serialisiert den Cache-Write; invalid_client wird
        # verstaendlich gemeldet) — spotipy schreibt das neue Token in den Cache.
        code = request_auth_code(auth, log=log, cancel_check=cancel_check, timeout_s=login_timeout_s)
        auth.get_access_token(code=code, as_dict=False, check_cache=False)
    return spotipy.Spotify(auth_manager=auth, requests_timeout=SPOTIFY_REQUEST_TIMEOUT_S,
                           requests_session=_requests_session())
