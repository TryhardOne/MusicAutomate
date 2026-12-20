"""Reine Reauth-Hilfslogik ohne Seiteneffekte (testbar, importierbar).

Package-Kopie einer eigenstaendigen Vorlage ausserhalb des Repos,
hier genutzt von core/spotify_session.py; is_invalid_client gibt es nur in
dieser Kopie (26.09.2026). Enthaelt KEIN Logging, keine Netz- oder Datei-
Zugriffe - nur Klassifikation und Fristberechnung.
"""
from spotipy.oauth2 import SpotifyOauthError

# Spotify (ab 20.07.2026): Refresh-Token laeuft 6 Monate nach Ausstellung ab,
# Nutzung verlaengert die Lebensdauer NICHT. Absolute Frist.
LIFETIME_DAYS = 180
WARN_DAYS = 14
_DAY = 86400


def is_invalid_grant(exc) -> bool:
    """True, wenn die Exception ein abgelaufenes/ungueltiges Refresh-Token
    signalisiert (Spotify-Fehlercode 'invalid_grant')."""
    if not isinstance(exc, SpotifyOauthError):
        return False
    if getattr(exc, "error", None) == "invalid_grant":
        return True
    # Defensiv: aeltere/abweichende Pfade tragen den Code nur im Text.
    return "invalid_grant" in str(exc).lower()


def is_invalid_client(exc) -> bool:
    """True, wenn Spotify die Client-Zugangsdaten ablehnt (OAuth-Fehlercode
    'invalid_client', z.B. 'Invalid client secret'). Kein invalid_grant: der
    Refresh-Token ist in Ordnung, ein Neu-Login wuerde nichts beheben."""
    if not isinstance(exc, SpotifyOauthError):
        return False
    if getattr(exc, "error", None) == "invalid_client":
        return True
    return "invalid_client" in str(exc).lower()


def reauth_warning(issued_at, now, lifetime_days=LIFETIME_DAYS, warn_days=WARN_DAYS):
    """Berechnet die Reauth-Frist relativ zum Ausstellungszeitpunkt.

    issued_at / now: Epoch-Sekunden. Gibt deadline (Epoch), days_left (float),
    warn (bool: innerhalb Vorwarnfenster oder schon abgelaufen) und expired
    (bool) zurueck.
    """
    deadline = issued_at + lifetime_days * _DAY
    days_left = (deadline - now) / _DAY
    return {
        "deadline": deadline,
        "days_left": days_left,
        "warn": days_left <= warn_days,
        "expired": days_left <= 0,
    }
