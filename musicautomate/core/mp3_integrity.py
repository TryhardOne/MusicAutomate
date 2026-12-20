"""
MP3-Integritaetspruefung fuer frische Downloads (Zotify-Autofix).

Hintergrund (Vorfall 2026-09-06): zwei Downloads landeten mit exakt der
Groesse eines vollstaendigen Tracks, aber kaputtem Inhalt in der Library —
einmal 90 % Nullbytes hinter den ersten 19 s (Serato: falsche Laufzeit,
nicht abspielbar), einmal 3,5 MB Rohdaten des Ogg-Streams (.tmp) mitten in
der MP3 (Serato: Ausrufezeichen = korrupte Datei). Beide Faelle sind ueber
die reine Dateigroesse NICHT erkennbar, wohl aber ueber die Frame-Kette:
eine intakte MP3 aus ffmpeg ist eine lueckenlose Folge gueltiger MPEG-
Frames vom Ende des ID3v2-Tags bis zum Beginn der Trailer-Tags (APEv2 von
mp3gain, ID3v1, Lyrics3) am Dateiende.

Pruefstufen (billig -> teuer, Abbruch beim ersten Befund):
  1. Frame-Kette: jeder Frame-Header gueltig und konsistent (Version/Layer/
     Samplerate), Kette reicht bis an die Trailer-Tags. Erkennt Nullbloecke,
     Fremddaten und abgeschnittene Dateien. Reines Python, ~50 ms pro Datei.
  2. Laufzeit: aus der Frame-Kette berechnete Audiolaenge gegen die von
     Spotify gemeldete duration_ms (Toleranz DURATION_TOLERANCE_S). Ohne
     Referenz (kein Playlist-Match) entfaellt die Stufe — mit Hinweis.
  3. ffmpeg-Decode (falls ffmpeg vorhanden): NUR der Frame-Bereich wird per
     Pipe dekodiert (-f null). ID3-Tag und eingebettetes Cover bleiben
     draussen — ffmpeg meldet sonst Tag-Parserfehler (BOM/COMM-Frames,
     angeschnittene Cover-JPEGs) auf Error-Level, die nichts mit dem Audio
     zu tun haben (Review 2026-09-06: ~10 % der Library-Dateien).

Die Pruefung ist bewusst "fail-open": kann eine Stufe selbst nicht laufen
(ffmpeg-Timeout, keine Referenz-Laufzeit), wird das als OK mit Hinweis
gewertet — ein Pruef-Problem darf nie einen guten Download loeschen.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from musicautomate.core.i18n import t

# Frame-Kette darf bis zu so vielen Bytes vor den Trailer-Tags enden, ohne
# dass es als Schaden gilt (Encoder-Padding o.ae.).
TAIL_SLACK_BYTES = 16
# Laufzeit-Toleranz gegen Spotify-duration_ms. Spotify rundet, der Encoder
# haengt Delay/Padding an — reale Abweichungen liegen bei < 1 s.
DURATION_TOLERANCE_S = 3.0
# Nullbloecke ab dieser Laenge innerhalb des Audiobereichs sind sicher Schaden
# (in einer gueltigen Frame-Kette liegt alle <= 1441 Bytes ein Header).
ZERO_RUN_BYTES = 4096
# Stimmt die ID3v2-Groesse nicht exakt (Tagger-Bug), wird der Audio-Start in
# diesem Fenster gesucht: erste Stelle mit RESYNC_FRAMES konsistenten Frames.
RESYNC_LIMIT_BYTES = 65536
RESYNC_FRAMES = 3
# Groesster moeglicher MPEG-Frame (Layer I, 448 kbit/s, 32 kHz) — Obergrenze
# fuer einen tolerierten angeschnittenen Schluss-Frame.
MAX_FRAME_BYTES = 2048
# Erlaubte Differenz zwischen Frame-Anzahl laut Info/Xing-Header und der
# gezaehlten Kette (Info-Frame selbst + Encoder-Padding-Frame).
XING_FRAME_TOLERANCE = 2
FFMPEG_TIMEOUT_S = 180

_BITRATES_V1_L1 = (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448, 0)
_BITRATES_V1_L2 = (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 0)
_BITRATES_V1_L3 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_BITRATES_V2_L1 = (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256, 0)
_BITRATES_V2_L23 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_SAMPLE_RATES = {
    3: (44100, 48000, 32000),   # MPEG 1
    2: (22050, 24000, 16000),   # MPEG 2
    0: (11025, 12000, 8000),    # MPEG 2.5
}


@dataclass
class IntegrityResult:
    ok: bool
    reason: str = ""
    frames: int = 0
    audio_seconds: float = 0.0
    audio_start: int = 0
    chain_end: int = 0        # Ende des letzten VOLLSTAENDIGEN Frames
    audio_end: int = 0        # Beginn der Trailer-Tags (bzw. Dateiende)
    size: int = 0
    zero_run_at: int | None = None
    ffmpeg_errors: int | None = None  # None = ffmpeg nicht gelaufen
    check_skipped: str = ""  # Hinweise zu nicht (voll) gelaufenen Stufen

    @property
    def chain_ratio(self) -> float:
        audio_len = self.size - self.audio_start
        if audio_len <= 0:
            return 0.0
        return (self.chain_end - self.audio_start) / audio_len

    def add_hint(self, hint: str) -> None:
        self.check_skipped = f"{self.check_skipped}; {hint}" if self.check_skipped else hint


def _frame_info(b: bytes, off: int):
    """(frame_len, samples_per_frame, sample_rate, signature) fuer den
    MPEG-Frame-Header an `off`, sonst None. signature = (version, layer,
    sample_rate) — muss ueber die ganze Kette konstant bleiben."""
    if off + 4 > len(b):
        return None
    b0, b1, b2 = b[off], b[off + 1], b[off + 2]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return None
    version = (b1 >> 3) & 3          # 3=MPEG1, 2=MPEG2, 0=MPEG2.5, 1=reserved
    layer = (b1 >> 1) & 3            # 1=Layer III, 2=Layer II, 3=Layer I
    br_i = (b2 >> 4) & 0xF
    sr_i = (b2 >> 2) & 3
    pad = (b2 >> 1) & 1
    if version == 1 or layer == 0 or br_i in (0, 15) or sr_i == 3:
        return None
    sr = _SAMPLE_RATES[version][sr_i]
    lsf = version != 3  # MPEG 2 / 2.5 ("low sampling frequency")
    if layer == 1:  # Layer III
        br = (_BITRATES_V2_L23 if lsf else _BITRATES_V1_L3)[br_i] * 1000
        spf = 576 if lsf else 1152
        flen = (72 if lsf else 144) * br // sr + pad
    elif layer == 2:  # Layer II
        br = (_BITRATES_V2_L23 if lsf else _BITRATES_V1_L2)[br_i] * 1000
        spf = 1152
        flen = 144 * br // sr + pad
    else:  # Layer I
        br = (_BITRATES_V2_L1 if lsf else _BITRATES_V1_L1)[br_i] * 1000
        spf = 384
        flen = (12 * br // sr + pad) * 4
    if flen < 4:
        return None
    return flen, spf, sr, (version, layer, sr)


def _id3v2_size(b: bytes) -> int:
    if len(b) < 10 or b[:3] != b"ID3":
        return 0
    s = b[6:10]
    if any(x & 0x80 for x in s):
        return 0
    size = (s[0] << 21) | (s[1] << 14) | (s[2] << 7) | s[3]
    footer = 10 if (b[5] & 0x10) else 0
    return 10 + size + footer


def _audio_end(b: bytes) -> int:
    """Beginn der Trailer-Tags: bekannte Tags werden vom DATEIENDE her
    abgestreift (ID3v1, APEv2 mit oder ohne Header, Lyrics3v2). Jede
    deklarierte Groesse wird gegen die Dateilaenge geprueft — ein
    unplausibler Wert beendet das Abstreifen, statt Fremddaten hinter einer
    abgerissenen Kette als 'Tag' zu schlucken."""
    n = len(b)
    while True:
        if n >= 128 and b[n - 128:n - 125] == b"TAG":
            n -= 128
            continue
        if n >= 32 and b[n - 32:n - 24] == b"APETAGEX":
            size = int.from_bytes(b[n - 20:n - 16], "little")   # Items + Footer
            flags = int.from_bytes(b[n - 12:n - 8], "little")
            total = size + (32 if flags & (1 << 31) else 0)      # Bit 31: Header vorhanden
            if 32 <= size <= n and total <= n:
                n -= total
                continue
            break
        if n >= 15 and b[n - 9:n] == b"LYRICS200":
            try:
                size = int(b[n - 15:n - 9])
            except ValueError:
                break
            if 15 + size <= n:
                n -= 15 + size
                continue
            break
        break
    return n


def _walk(b: bytes, start: int, limit: int, max_frames: int | None = None):
    """Frame-Kette ab `start` bis hoechstens `limit` laufen.
    Returns (frames, seconds, end_of_last_full_frame, partial_tail)."""
    off = start
    frames = 0
    seconds = 0.0
    signature = None
    partial = False
    while off + 4 <= limit:
        info = _frame_info(b, off)
        if info is None:
            break
        flen, spf, sr, sig = info
        if signature is None:
            signature = sig
        elif sig != signature:
            break  # Version/Layer/Samplerate-Wechsel mitten in der Datei = Fremddaten
        if off + flen > limit:
            partial = True
            break
        off += flen
        frames += 1
        seconds += spf / sr
        if max_frames is not None and frames >= max_frames:
            break
    return frames, seconds, off, partial


def _find_sync(b: bytes, start: int, limit: int) -> int | None:
    """Erste Position in [start, start+RESYNC_LIMIT_BYTES) mit RESYNC_FRAMES
    konsistenten Frames — faengt eine um wenige Bytes falsche ID3v2-Groesse ab."""
    end = min(limit, start + RESYNC_LIMIT_BYTES)
    off = start
    while True:
        off = b.find(b"\xff", off, end)
        if off == -1:
            return None
        frames, _, _, _ = _walk(b, off, limit, max_frames=RESYNC_FRAMES)
        if frames >= RESYNC_FRAMES:
            return off
        off += 1


def check_frames(b: bytes) -> IntegrityResult:
    """Stufe 1: Frame-Kette vom ID3v2-Ende bis zu den Trailer-Tags pruefen."""
    size = len(b)
    start = _id3v2_size(b)
    end = _audio_end(b)
    res = IntegrityResult(ok=True, size=size, audio_start=start, chain_end=start, audio_end=end)
    if start >= end:
        res.ok = False
        res.reason = t("kein Audio hinter dem ID3-Tag")
        return res

    if _frame_info(b, start) is None:
        sync = _find_sync(b, start, end)
        if sync is None:
            res.ok = False
            res.reason = t("kein gültiger MPEG-Frame am Audio-Anfang")
            return res
        res.add_hint(t("Audio-Start um {n} Bytes versetzt").format(n=sync - start))
        res.audio_start = start = sync

    frames, seconds, off, partial = _walk(b, start, end)
    res.frames = frames
    res.audio_seconds = seconds
    res.chain_end = off

    zero = b.find(b"\x00" * ZERO_RUN_BYTES, start, end)
    res.zero_run_at = zero if zero != -1 else None

    if frames == 0:
        res.ok = False
        res.reason = t("kein gültiger MPEG-Frame am Audio-Anfang")
        return res

    # Ein ID3v2-Tag direkt hinter der Kette (selten, manche Tagger haengen
    # es ans Ende) zaehlt als Trailer, wenn seine Groesse ins Restfenster passt.
    if b[off:off + 3] == b"ID3":
        sz = _id3v2_size(b[off:])
        if sz and off + sz <= end + TAIL_SLACK_BYTES:
            off += sz

    leftover = end - off
    if partial and leftover <= MAX_FRAME_BYTES:
        # Angeschnittener LETZTER Frame: harmlos (Library-Scan 2026-09-06:
        # eine einzelne Datei, spielt normal). Ein echter Abschnitt faellt
        # ueber die Laufzeitpruefung gegen Spotify auf.
        res.add_hint(t("letzter Frame angeschnitten"))
    elif leftover > TAIL_SLACK_BYTES:
        res.ok = False
        pct = 100.0 * res.chain_ratio
        if res.zero_run_at is not None and res.zero_run_at <= res.chain_end + ZERO_RUN_BYTES:
            res.reason = t("Frame-Kette bricht bei {pct:.1f}% ab, danach Nullbytes ({kb} KB)").format(
                pct=pct, kb=(size - res.zero_run_at) // 1024)
        else:
            res.reason = t("Frame-Kette bricht bei {pct:.1f}% ab ({kb} KB Fremddaten/Rest)").format(
                pct=pct, kb=leftover // 1024)
    return res


def xing_frame_count(b: bytes, start: int) -> int | None:
    """Frame-Anzahl aus dem Xing/Info- bzw. VBRI-Header im ersten Frame.

    ffmpegs MP3-Muxer schreibt IMMER einen Info-Frame und traegt am Ende
    des Encodings die echte Frame-Anzahl nach. Stimmt sie nicht mit der
    gezaehlten Kette ueberein, wurde die Datei nach dem Encoding gekuerzt
    oder der Encoder mittendrin abgebrochen. None = kein solcher Header."""
    info = _frame_info(b, start)
    if info is None:
        return None
    flen = info[0]
    b1, b3 = b[start + 1], b[start + 3]
    version = (b1 >> 3) & 3
    mono = ((b3 >> 6) & 3) == 3
    side = (17 if mono else 32) if version == 3 else (9 if mono else 17)
    off = start + 4 + side
    if off + 8 <= start + flen and b[off:off + 4] in (b"Xing", b"Info"):
        flags = int.from_bytes(b[off + 4:off + 8], "big")
        if flags & 1 and off + 12 <= len(b):
            return int.from_bytes(b[off + 8:off + 12], "big")
        return None
    off = start + 36
    if off + 18 <= start + flen and b[off:off + 4] == b"VBRI":
        return int.from_bytes(b[off + 14:off + 18], "big")
    return None


def ffmpeg_decode_errors(frames: bytes, ffmpeg_exe: str) -> int | None:
    """Stufe 3: kompletter Decode des reinen Frame-Bereichs (per Pipe, ohne
    ID3-Tag/Cover). Returns Anzahl Fehlerzeilen oder None, wenn ffmpeg nicht
    lief (fehlt/Timeout) — der Aufrufer wertet None als 'nicht geprueft',
    nie als Schaden."""
    if not ffmpeg_exe or not os.path.isfile(ffmpeg_exe) or not frames:
        return None
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-v", "error", "-f", "mp3", "-i", "pipe:0", "-vn", "-f", "null", "-"],
            input=frames, capture_output=True, timeout=FFMPEG_TIMEOUT_S, **kwargs,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    stderr = (proc.stderr or b"").decode("utf-8", "replace")
    lines = [ln for ln in stderr.splitlines() if ln.strip()]
    return len(lines)


def check_mp3_integrity(path: str, expected_ms: int | None = None,
                        ffmpeg_exe: str | None = None) -> IntegrityResult:
    """Komplettpruefung einer MP3. Wirft bei Lesefehlern (OSError) — der
    Aufrufer entscheidet, wie er mit einer nicht pruefbaren Datei umgeht."""
    with open(path, "rb") as f:
        b = f.read()
    res = check_frames(b)
    if not res.ok:
        return res

    if expected_ms:
        expected_s = expected_ms / 1000.0
        if abs(res.audio_seconds - expected_s) > DURATION_TOLERANCE_S:
            res.ok = False
            res.reason = t("Laufzeit {have:.1f}s statt erwarteter {want:.1f}s").format(
                have=res.audio_seconds, want=expected_s)
            return res
    else:
        # Ohne Spotify-Referenz (kein Playlist-Match, kein TRACKID-Tag):
        # die Frame-Anzahl aus dem Info/Xing-Header ist die dateiinterne
        # Referenz — ffmpeg traegt sie erst am ENDE des Encodings nach, ein
        # mittendrin gekillter Transcode oder eine nachtraeglich gekuerzte
        # Datei faellt so trotzdem auf.
        declared = xing_frame_count(b, res.audio_start)
        if declared is None:
            res.add_hint(t("keine Referenz-Laufzeit"))
        elif abs(declared - res.frames) > XING_FRAME_TOLERANCE:
            res.ok = False
            res.reason = t("Info-Header nennt {want} Frames, gefunden {have}").format(
                want=declared, have=res.frames)
            return res

    if ffmpeg_exe:
        errors = ffmpeg_decode_errors(b[res.audio_start:res.chain_end], ffmpeg_exe)
        res.ffmpeg_errors = errors
        if errors is None:
            res.add_hint(t("ffmpeg-Decode nicht möglich"))
        elif errors > 0:
            res.ok = False
            res.reason = t("ffmpeg meldet {n} Dekodierfehler").format(n=errors)
    return res
