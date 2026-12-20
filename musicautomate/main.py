"""
MusicAutomate - Entry Point (Modul-Variante: `python -m musicautomate.main`).

Teilt sich den gesamten Startup mit start.pyw ueber musicautomate.app.main,
damit die beiden Entry-Points nicht auseinanderdriften (frueher fehlte hier
u.a. der keyring-Pre-Install und die DPI-Konfiguration) — inklusive der
Einzelinstanz-Sperre: laeuft die App schon, kommt ihr Fenster nach vorn.
"""

from musicautomate.app import main


if __name__ == "__main__":
    main()
