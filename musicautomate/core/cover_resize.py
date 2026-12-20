"""
Verkleinert eingebettetes Cover Art einer Audiodatei.

Hintergrund: Spotify zeigt das Cover lokaler Dateien auf dem Android-Auto-
Display nur an, wenn das eingebettete Bild ~300x300 px NICHT ueberschreitet.
Der Handy-Player (und die meisten Desktop-Player) haben dieses Limit nicht —
darum sind grosse Cover dort sichtbar, auf Android Auto aber nicht.

Diese Funktion wird beim Export ausschliesslich auf die Kopie in der Handy-Ablage
(Dump) angewendet. Die Library-Originale bleiben in voller Aufloesung — der
Aufrufer (exporter.py) ruft das bewusst nur in der Dump-Phase auf.

Verkleinert auf max. `max_px` (Seitenverhaeltnis bleibt erhalten), re-encodet
als Baseline-JPEG (kein Progressive, RGB) und schreibt ein einzelnes
Front-Cover zurueck: bei MP3 als APIC type=3 in ID3v2.3 (wie der Rest des
Projekts), bei FLAC als Picture type=3. Andere Formate: no-op.

Robust by design: wirft NIE nach oben. Jeder Fehler (auch ein fehlendes
Pillow) wird geloggt und als "nicht reduziert" behandelt — ein Cover-Problem
darf den Export (der echte Musikdateien kopiert/loescht) niemals abbrechen.
Darum auch der Lazy-Import von Pillow erst hier in der Funktion.
"""

from __future__ import annotations

import io
import os

from musicautomate.core.i18n import t

# Spotify-Limit fuer Cover lokaler Dateien auf Android Auto. Default fuer den
# Export; ueber Config-Key 'dump_cover_max_px' anpassbar.
DUMP_COVER_MAX_PX = 300

# JPEG-Qualitaet fuers Re-Encoding. 88 ist auf einem Auto-Display optisch
# verlustfrei und haelt die Datei klein.
_JPEG_QUALITY = 88


def shrink_embedded_cover(filepath: str, max_px: int = DUMP_COVER_MAX_PX, log=None) -> bool:
    """Verkleinert das eingebettete Cover in `filepath` in-place auf <= max_px.

    Returns True wenn das Cover tatsaechlich neu geschrieben wurde, sonst False
    (kein Cover vorhanden, bereits klein genug, Format nicht unterstuetzt oder
    Fehler). Wirft nie.
    """
    _log = log or (lambda _m: None)
    ext = os.path.splitext(filepath)[1].lower()

    try:
        from PIL import Image
    except ImportError:
        _log(t("Pillow nicht installiert — Cover-Reduktion uebersprungen (pip install pillow)"))
        return False

    try:
        if ext == ".mp3":
            return _shrink_mp3(filepath, max_px, Image)
        if ext == ".flac":
            return _shrink_flac(filepath, max_px, Image)
        return False
    except Exception as e:  # darf den Export nie abbrechen
        _log(t("Cover-Reduktion fehlgeschlagen ({name}): {err}").format(
            name=os.path.basename(filepath), err=e,
        ))
        return False


def _lanczos(Image):
    """LANCZOS-Filter Pillow-versionsunabhaengig (>=9.1 Image.Resampling)."""
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _shrink_to_jpeg(data: bytes, max_px: int, Image) -> bytes | None:
    """Gibt Baseline-JPEG-Bytes <= max_px zurueck, oder None wenn das Bild
    bereits ein simples JPEG <= max_px ist (dann lohnt das Neuschreiben nicht).
    """
    im = Image.open(io.BytesIO(data))
    too_big = max(im.size) > max_px
    needs_reencode = im.format != "JPEG" or im.mode not in ("RGB", "L")
    if not (too_big or needs_reencode):
        return None
    if im.mode != "RGB":
        im = im.convert("RGB")
    if max(im.size) > max_px:
        im.thumbnail((max_px, max_px), _lanczos(Image))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=_JPEG_QUALITY, optimize=True, progressive=False)
    return buf.getvalue()


def _shrink_mp3(filepath: str, max_px: int, Image) -> bool:
    from mutagen.id3 import ID3, APIC, ID3NoHeaderError
    try:
        tags = ID3(filepath)
    except ID3NoHeaderError:
        return False
    apics = tags.getall("APIC")
    if not apics:
        return False
    # Front-Cover bevorzugen, sonst das groesste eingebettete Bild.
    front = next((a for a in apics if int(a.type) == 3), None)
    if front is None:
        front = max(apics, key=lambda a: len(a.data))
    new_data = _shrink_to_jpeg(front.data, max_px, Image)
    if new_data is None:
        return False
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=new_data))
    tags.update_to_v23()
    tags.save(filepath, v2_version=3)
    return True


def _shrink_flac(filepath: str, max_px: int, Image) -> bool:
    from mutagen.flac import FLAC, Picture
    audio = FLAC(filepath)
    if not audio.pictures:
        return False
    front = next((p for p in audio.pictures if p.type == 3), None)
    if front is None:
        front = max(audio.pictures, key=lambda p: len(p.data))
    new_data = _shrink_to_jpeg(front.data, max_px, Image)
    if new_data is None:
        return False
    audio.clear_pictures()
    pic = Picture()
    pic.type = 3
    pic.mime = "image/jpeg"
    pic.desc = "Cover"
    pic.data = new_data
    audio.add_picture(pic)
    audio.save()
    return True
