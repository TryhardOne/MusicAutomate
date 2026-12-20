"""Exklusiver Zugriff auf eine Audiodatei, bevor ein Lauf sie veraendert.

Der Vorhoer-Player (gui/widgets/preview_player) haelt die geladene Datei
unter Windows offen; rename, os.replace und delete auf GENAU diese Datei
scheitern dann (WinError 32). Bis 21.11.2026 gab darum jede dateiveraendernde
Page beim START ihres Laufs pauschal den Player frei — auch wenn der Lauf nur
bereits verarbeitete Tracks durchsah und keine Datei anfasste.

Jetzt meldet der Core eine Datei unmittelbar VOR der Operation an und danach
wieder ab::

    with exclusive(self.file_claim, path):
        os.replace(tmp, path)

Der Core kennt die GUI nicht: `claim` ist ein Objekt mit acquire(paths) und
release(paths), das der Lauf-Worker mitgibt (preview_player.FileClaim —
sperrt die Dateien fuer den Player und laesst sie freigeben, falls eine davon
gerade geladen ist). None = niemand haelt Dateien (Tests, Tag-Tasks, CLI);
die Klassen tragen `file_claim = None` als Klassenattribut, damit auch per
__new__ gebaute Instanzen es haben.

Angemeldet wird, was ein LAUF an einer Datei veraendert: rename, os.replace
und delete (scheitern an einer geoeffneten Datei) ebenso wie Tag-Writes — die
laufen zwar in place, koennen aber die Audio-Bytes der ganzen Datei
verschieben, waehrend der Player sie abspielt. Immer erst an der Stelle, an
der wirklich geschrieben wird: eine bereits verarbeitete Datei liest der Lauf
nur, sie wird nie angemeldet und spielt weiter.

Nicht angemeldet werden die Einzel-Schreibvorgaenge, die der Nutzer selbst
ausloest (Genre/Artist in der Tabelle bestaetigen, Export-Dialog): er hoert
den Track dabei gerade — diese Wege laufen ohne claim (GenreDetector.bare()).
"""

from contextlib import contextmanager


@contextmanager
def exclusive(claim, *paths):
    """Kontext um eine Datei-Operation: paths anmelden, danach abmelden —
    auch wenn die Operation scheitert. Ein Fehler im claim selbst haelt die
    Operation nie auf: sie hat ihre eigenen Fehlerpfade."""
    names = [str(p) for p in paths if p]
    if claim is None or not names:
        yield
        return
    try:
        claim.acquire(names)
    except Exception:
        pass
    try:
        yield
    finally:
        try:
            claim.release(names)
        except Exception:
            pass
