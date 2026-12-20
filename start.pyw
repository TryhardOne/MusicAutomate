"""MusicAutomate - Alle Tools in einer GUI starten."""

import sys
import os

# Projektroot zum Pfad hinzufügen, damit `musicautomate.*` importierbar ist.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Der gesamte Start liegt in musicautomate.app.main (geteilt mit
# `python -m musicautomate.main`): Windows-Prozess konfigurieren
# (Encoding/AppUserModelID/DPI), Einzelinstanz sichern — laeuft die App schon,
# kommt ihr Fenster nach vorn und dieser Prozess endet —, dann die GUI unter
# run_with_autoinstall starten. Der Import ist stdlib-only: Drittanbieter-
# Pakete zieht erst run_app, damit der Bootstrap ein fehlendes Paket per pip
# nachinstallieren kann.
from musicautomate.app import main


if __name__ == "__main__":
    main()
