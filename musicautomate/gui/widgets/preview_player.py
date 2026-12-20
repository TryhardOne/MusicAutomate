"""Vorhoer-Player — Tracks direkt in der App abspielen statt mit der
Standard-Anwendung des Systems (Anforderung vom 01.11.2026).

Leiste ueber der Lauf-Leiste (PlayerBar) im Spotify-Schnitt (Vorlage
01.11.2026): links Cover (ID3 APIC) + Titel + Artist, mittig Zurueck /
Play-Pause (runder Beatport-Button) / Weiter ueber einer Zeitleiste mit
Position und Restzeit, rechts Lautstaerke, das Ausgabegeraet als Dropdown
(QMediaDevices) und Schliessen. Erscheint beim ersten Abspielen. Backend ist QtMultimedia
(QMediaPlayer + QAudioOutput, FFmpeg-Backend in PySide6 6.11); fehlt es,
meldet ``play()`` False und die Pages oeffnen die Datei wie bisher extern.

Warteschlange: ``play(path, queue)`` bekommt von der Page die Pfade ihrer
Tabelle in Ansichts-Reihenfolge — Weiter/Zurueck laufen darin. Am Ende eines
Tracks bleibt der Player auf diesem Track stehen (auf Anfang, Pause); von
selbst spielt er nichts weiter (Anforderung vom 01.12.2026: kein
automatisches Weiterspielen zum naechsten Track).

Lautstaerke (Anforderung vom 22.11.2026: ein kleiner Lautstaerke-Regler
fehlte): Regler 0-100 % rechts neben dem Lautsprecher-Symbol, gemerkt in der
Config (VOLUME_KEY) wie das Ausgabegeraet. Klick aufs Symbol schaltet stumm
(= Regler auf 0) und wieder auf die vorige Stellung (VOLUME_RESTORE_KEY,
ueberlebt auch einen Neustart). Die Reglerstellung geht ueber
QtAudio.convertVolume (logarithmisch -> linear) an QAudioOutput — linear
waere der Regler fast auf der ganzen Strecke gleich laut. Gespeichert wird beim
Loslassen bzw. kurz nach Mausrad/Pfeiltasten (VOLUME_SAVE_DELAY_MS), nicht
bei jedem Pixel eines Drags.

WICHTIG — Datei-Sperre: solange ein Track geladen ist, haelt QMediaPlayer
die Datei offen; Windows verweigert dann rename/delete/move (WinError 32,
verifiziert 01.11.2026). Tag-Writes (mutagen, in place) stoert das nicht —
Lesen teilt die Datei.

Freigegeben wird DATEIGENAU, erst wenn genau diese Datei umbenannt, ersetzt
oder geloescht wird (Anforderung vom 21.11.2026). Bis dahin gab jeder Lauf einer
dateiveraendernden Page beim START pauschal alles frei und sperrte das
Vorhoeren fuer die ganze Laufdauer — der Player ging also auch dann aus, wenn
der Lauf nur bereits verarbeitete Tracks durchsah und keine Datei anfasste.
Jetzt:
  * ``claim_files(paths)`` — wer eine Datei umbenennt/ersetzt/loescht, meldet
    sie unmittelbar vorher an: sie wird gesperrt (der Player laedt sie nicht
    mehr, auch nicht per Auto-Weiter) und, NUR wenn genau sie geladen ist,
    freigegeben. Danach ``unlock_paths(paths)``. Aus dem GUI-Thread (Papierkorb,
    Rename, Export-Plan vor dem Start) wie aus Worker-Threads (Genre-, Cover-,
    MP3Gain-Lauf ueber ``FileClaim``/core.file_claim) nutzbar.
  * Alle anderen Tracks spielen weiter und lassen sich auch waehrend eines
    Laufs vorhoeren.

Modul-API fuer die Pages (kein Import des MainWindow noetig):
    set_active_player(player)         MainWindow registriert seine Instanz
    preview_file(path, queue, start)  abspielen (start: Anteil 0..1 der Dauer,
                                      None = von vorn); False = kein Player/kein Audio
    release_file(path=None)           Datei freigeben (None = alles)
    claim_files(paths, cancel_check)  sperren + freigeben, wenn geladen
    lock_paths / unlock_paths         nur sperren / Sperre aufheben (gezaehlt)
    set_run_guard(fn)                 fn() True = dateiveraendernder Lauf aktiv
"""

import math
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QRect, Qt, QRectF, QSize, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QTextLayout, QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractSlider, QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
    QStyle, QStyleOptionSlider, QToolTip, QVBoxLayout, QWidget,
)

from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.core.library_index import split_artist_title
from musicautomate.gui.icons import get_icon
from musicautomate.gui.styles import BEATPORT_GREEN

_TEAL = "#1ad1d4"
_INK = "#0e0e10"


class _RoundIconButton(QPushButton):
    """Runder Icon-Button, VOLL SELBST GEZEICHNET wie beatport_widgets.
    PlayButton: die globale QPushButton-QSS-Regel (padding 9px 18px,
    min-height) drueckte den Play-Button sonst auf ein 40x22-Rechteck
    (Screenshot 01.11.2026). variant: "primary" (Beatport-Gruen-Verlauf,
    dunkles Glyph), "ghost" (Haarlinie), "plain" (nur Icon)."""

    def __init__(self, icon: str, diam: int, icon_px: int, variant: str = "plain",
                 color: str = "#b3b3b3", parent=None):
        super().__init__(parent)
        self._icon_name = icon
        self._diam = diam
        self._icon_px = icon_px
        self._variant = variant
        self._color = color
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_diameter()

    def _apply_diameter(self) -> None:
        diam = self._diam
        self.setFixedSize(diam, diam)
        # Groesse AUCH per QSS festnageln: die globale QPushButton-Regel
        # (min-height/padding) ueberstimmt sonst setFixedSize im Layout und
        # der Kreis wurde auf 22 px zusammengedrueckt (Screenshot 01.11.2026).
        self.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; "
            f"min-width: {diam}px; max-width: {diam}px; min-height: {diam}px; max-height: {diam}px; }}"
        )

    def set_diameter(self, diam: int, icon_px: int) -> None:
        """Durchmesser und Symbolgroesse wechseln (grosse Ansicht des Players)."""
        if (diam, icon_px) == (self._diam, self._icon_px):
            return
        self._diam = diam
        self._icon_px = icon_px
        self._apply_diameter()
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._diam, self._diam)

    def minimumSizeHint(self) -> QSize:
        return QSize(self._diam, self._diam)

    def set_icon_name(self, name: str):
        if name != self._icon_name:
            self._icon_name = name
            self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        hover = self._hover and enabled
        p.setOpacity(1.0 if enabled else 0.35)
        d = self._diam
        circle = QRectF(0.5, 0.5, d - 1, d - 1)
        if self._variant == "primary":
            grad = QLinearGradient(circle.topLeft(), circle.bottomRight())
            grad.setColorAt(0.0, QColor("#33ffaa" if hover else BEATPORT_GREEN))
            grad.setColorAt(1.0, QColor("#2fe3e6" if hover else _TEAL))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(grad))
            p.drawEllipse(circle)
            glyph_color = _INK
        elif self._variant == "ghost":
            p.setPen(QPen(QColor("#ffffff" if hover else "#333333"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(circle)
            glyph_color = "#ffffff" if hover else self._color
        else:
            if hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#1e1e1e"))
                p.drawEllipse(circle)
            glyph_color = "#ffffff" if hover else self._color
        pix = get_icon(self._icon_name, glyph_color, self._icon_px).pixmap(self._icon_px, self._icon_px)
        x = (d - self._icon_px) / 2
        # Play-Dreieck optisch zentrieren (leicht nach rechts).
        if self._icon_name == "play-filled":
            x += 1.5
        p.drawPixmap(int(round(x)), int(round((d - self._icon_px) / 2)), pix)
        p.end()

# Config-Key: zuletzt gewaehltes Ausgabegeraet (Geraete-ID als Hex-String).
AUDIO_DEVICE_KEY = "preview_audio_device"
# Config-Keys der Lautstaerke: Reglerstellung 0-100 % (0 = stumm) und die
# Stellung, die ein Klick aufs Lautsprecher-Symbol wiederherstellt (letzte
# gespeicherte Stellung ueber 0) — so kommt nach "stumm + Neustart" nicht
# ploetzlich 100 %.
VOLUME_KEY = "preview_volume"
VOLUME_RESTORE_KEY = "preview_volume_restore"
DEFAULT_VOLUME = 100
VOLUME_STEP = 5               # Mausrad-Raste / Pfeiltaste
# Mausrad/Pfeiltasten: erst nach dieser Ruhepause speichern (ein Drag
# speichert beim Loslassen) — keine config.json-Schreibung pro Raste.
VOLUME_SAVE_DELAY_MS = 400

COVER_PX = 48
PLAY_BTN = 40
SKIP_BTN = 32
# Grosse Ansicht (set_expanded, 20.12.2026): Laeuft kein Lauf, nimmt der Player
# den Platz der Lauf-Leiste darunter mit (MainWindow._sync_bottom_bars). Die
# Hauptzeile bleibt dabei oben in ihren 84 px liegen — Play, Lautstaerke,
# Geraeteliste und Schliessen stehen in beiden Ansichten an derselben Stelle.
# Dazu kommen ein grosses Cover ueber die ganze Hoehe und die Zeitleiste
# darunter ueber die ganze Breite.
BAR_H = 84
RUN_BAR_H = 64                # Hoehe der Lauf-Leiste (beatport_widgets.PlayerBar)
EXPANDED_H = BAR_H + RUN_BAR_H
BAR_MARGIN = 16               # Rand links/rechts (und des grossen Covers oben/unten)
COVER_PX_LARGE = EXPANDED_H - 2 * BAR_MARGIN
PLAY_BTN_LARGE = 48
SKIP_BTN_LARGE = 36
COVER_GAP_LARGE = 16          # grosses Cover <-> Titel bzw. Zeitleiste
CONTROLS_SPACING = 18         # Zurueck <-> Play <-> Weiter
TEXT_GAP_LARGE = 24           # Titel <-> Zurueck-Knopf in der grossen Ansicht
TEXT_MIN_W_LARGE = 120
TEXT_TOP_LARGE = 4            # Titelblock: zweizeilig schliesst er oben mit dem Cover ab
TIMELINE_CENTER_Y = 112       # Mitte der Zeitleiste in der grossen Ansicht
MUTE_BTN = 28                 # Lautsprecher-Symbol (Klick = stumm / wieder an)
VOLUME_W = 90                 # Lautstaerke-Regler
VOLUME_GAP = 2                # Symbol <-> Regler (das Symbol hat 6 px Luft im Kreis)
RIGHT_SPACING = 10
# Breite des Reglers samt Symbol, Luecke und Abstand zur Geraeteliste.
VOLUME_CLUSTER_W = MUTE_BTN + VOLUME_GAP + VOLUME_W + RIGHT_SPACING
# Bis 22.11.2026 stand dort nur ein 16-px-Lautsprecher-Label (+ Abstand).
OLD_SPEAKER_W = 16
# Um so viel waechst die rechte Seite netto — _BarRow gibt ihr bei Bedarf genau
# das von der Mitte. Der ganze Cluster (130 px) machte die Geraeteliste 26 px
# breiter als vorher, auf Kosten der Zeitleiste (Review 22.11.2026).
VOLUME_GROWTH_W = VOLUME_CLUSTER_W - (OLD_SPEAKER_W + RIGHT_SPACING)

_ACTIVE: "PreviewPlayer | None" = None
# Laeuft IRGENDWO ein Lauf, der Dateien anfasst (Export verschiebt, Genre-Scan
# benennt um, MP3Gain ersetzt)? MainWindow registriert eine Pruefung ueber
# ALLE Pages — die Seite, von der aus vorgehoert wird, ist nicht unbedingt die
# laufende (Review 01.11.2026). Sperrt seit 21.11.2026 NICHT mehr das
# Vorhoeren (das tun die dateigenauen Sperren unten); die Pages fragen damit
# nur noch "veraendert gerade ein Lauf Dateien?".
_RUN_GUARD = None
# Pfade, die gerade umbenannt/ersetzt/geloescht werden (Papierkorb-Worker,
# Rename-Task, Lauf-Worker, Export-Plan): der Player darf sie bis zum Abschluss
# NICHT (wieder) laden — sonst sperrt ein Auto-Weiter oder Doppelklick die
# Datei mitten im Vorgang (Audit 01.11.2026, WinError 32).
# normalisierter Pfad -> Anzahl Sperren. Gezaehlt, weil sich Sperren seit
# 21.11.2026 ueberlappen koennen (Lauf einer Page + Papierkorb einer anderen):
# das erste unlock darf die Sperre des anderen nicht mit aufheben.
_LOCKED: dict[str, int] = {}
# Schuetzt _LOCKED und die "gehalten?"-Abfrage: claim_files kommt auch aus
# Worker-Threads.
_STATE_LOCK = threading.RLock()
# So lange wartet ein Worker hoechstens darauf, dass der GUI-Thread die
# angemeldete Datei freigibt. Nur ein Sicherheitsnetz (der Normalfall dauert
# einen Event-Loop-Umlauf); muss unter WorkerBase.graceful_wait_ms (3 s)
# bleiben, damit ein wartender Worker beim Abbau nie terminiert wird. Laeuft
# die Frist ab, arbeitet der Worker weiter und die Datei-Operation scheitert
# schlimmstenfalls an der gesperrten Datei — wie vor dem Player.
CLAIM_TIMEOUT_S = 2.0


def _norm(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except (OSError, ValueError):
        return str(path)


def lock_paths(paths) -> None:
    """Pfade fuer den Player sperren (vor rename/delete) — mit unlock_paths
    im finally wieder freigeben. Gezaehlt: jedes lock braucht sein unlock."""
    with _STATE_LOCK:
        for p in paths:
            key = _norm(p)
            _LOCKED[key] = _LOCKED.get(key, 0) + 1


def unlock_paths(paths) -> None:
    with _STATE_LOCK:
        for p in paths:
            key = _norm(p)
            count = _LOCKED.get(key, 0)
            if count <= 1:
                _LOCKED.pop(key, None)
            else:
                _LOCKED[key] = count - 1


def is_locked(path) -> bool:
    with _STATE_LOCK:
        return _norm(path) in _LOCKED


def claim_files(paths, cancel_check=None, holder=None) -> None:
    """Dateien fuer rename/replace/delete beanspruchen: sperren (wie
    lock_paths) und — NUR wenn der Player genau eine davon geladen hat — diese
    freigeben. Alles andere spielt weiter. Danach unlock_paths(paths).

    Aus dem GUI-Thread wird sofort freigegeben. Aus einem Worker-Thread laeuft
    die Freigabe ueber ein Signal im GUI-Thread, und der Worker wartet darauf
    (hoechstens CLAIM_TIMEOUT_S; cancel_check() True bricht das Warten sofort
    ab — stop_workers ruft cancel() vor seinem wait(), so wartet nie der
    GUI-Thread auf einen Worker, der auf den GUI-Thread wartet).

    Die SPERRE steht in jedem Fall. Die FREIGABE ist nur der Normalfall:
    endet das Warten per Abbruch oder Frist, haelt der Player die Datei evtl.
    noch, und die Operation des Aufrufers scheitert dann an der offenen Datei
    — ueber dessen eigene Fehlerpfade, wie vor dem Player. Wer Worker abbricht
    und danach auf sie wartet (Sprachwechsel, Schliessen), gibt den Player
    deshalb vorher selbst frei (MainWindow).

    holder: Liste, an die die gesperrten Pfade im selben Schritt angehaengt
    werden (FileClaim merkt sich so, was es haelt)."""
    paths = [str(p) for p in paths if p]
    if not paths:
        return
    with _STATE_LOCK:
        # Sperren und "haelt der Player sie?" in EINEM Schritt — passend zu
        # PreviewPlayer._load, das unter demselben Lock prueft und uebernimmt.
        lock_paths(paths)
        if holder is not None:
            holder.extend(paths)
        player = _ACTIVE
        held = _held_among(player, paths)
    if not held:
        return
    try:
        if QThread.currentThread() == player.thread():
            for path in held:
                player.release(path)
            return
        done = threading.Event()
        player._release_requested.emit(held, done)
    except RuntimeError:
        return  # Qt-Objekt schon abgebaut (App-Ende) — nichts mehr geladen
    deadline = time.monotonic() + CLAIM_TIMEOUT_S
    while not done.wait(0.05):
        if time.monotonic() >= deadline:
            return
        if cancel_check is not None:
            try:
                if cancel_check():
                    return
            except Exception:
                pass


def _held_among(player, paths: list[str]) -> list[str]:
    """Die Pfade aus paths, die der Player gerade geladen hat oder laedt."""
    if player is None:
        return []
    try:
        loaded = {_norm(p) for p in player._held_paths()}
    except Exception:
        return []
    return [p for p in paths if _norm(p) in loaded]


class FileClaim:
    """Bruecke fuer core.file_claim.exclusive: die Lauf-Worker reichen dem
    Core ein solches Objekt mit; der Core meldet damit jede Datei unmittelbar
    vor rename/replace/delete an (acquire) und danach wieder ab (release)."""

    def __init__(self, cancel_check=None):
        self._cancel_check = cancel_check
        # Angemeldet, noch nicht abgemeldet — fuer abandon().
        self._held: list[str] = []

    def acquire(self, paths) -> None:
        claim_files(paths, self._cancel_check, holder=self._held)

    def release(self, paths) -> None:
        with _STATE_LOCK:
            unlock_paths(paths)
            for path in paths:
                try:
                    self._held.remove(str(path))
                except ValueError:
                    pass

    def abandon(self) -> None:
        """Alles abmelden, was noch angemeldet ist. Fuer den Fall, dass der
        Worker mitten in einer angemeldeten Operation per terminate() beendet
        wurde (BasePage.stop_workers): ein abgewuergter Thread fuehrt sein
        finally nicht mehr aus, die Sperren blieben sonst bis zum App-Ende
        stehen — die Tracks liessen sich kommentarlos nicht mehr vorhoeren."""
        with _STATE_LOCK:
            held, self._held = self._held, []
            unlock_paths(held)


def set_active_player(player) -> None:
    """Registriert den Player, den ``preview_file``/``release_file`` nutzen."""
    global _ACTIVE
    _ACTIVE = player


def active_player():
    return _ACTIVE


def set_run_guard(fn) -> None:
    """fn() -> True, wenn ein dateiveraendernder Lauf aktiv ist. None = keine
    Pruefung. Der Lauf sperrt das Vorhoeren nicht mehr pauschal — gesperrt
    sind nur die Dateien, die er gerade anfasst (claim_files/lock_paths)."""
    global _RUN_GUARD
    _RUN_GUARD = fn


def runs_block_preview() -> bool:
    """True, wenn (laut set_run_guard) irgendwo ein dateiveraendernder Lauf
    aktiv ist. Der Name stammt aus der Zeit der pauschalen Vorhoer-Sperre."""
    guard = _RUN_GUARD
    if guard is None:
        return False
    try:
        return bool(guard())
    except Exception:
        return False


def preview_file(path, queue=None, start=None, release_at_end=False) -> bool:
    """Datei im integrierten Player abspielen. queue: Pfade der Tabelle in
    Ansichts-Reihenfolge (Weiter/Zurueck). start: ab diesem Anteil (0..1) der
    Dauer spielen (Auto-Cue: Klick in die Waveform, 01.12.2026), None = von
    vorn. False, wenn kein Player registriert ist oder Audio nicht
    verfuegbar — der Aufrufer faellt dann auf die Standard-Anwendung zurueck
    (oder, wie Auto-Cue, nur auf eine Logzeile). release_at_end: am
    Track-Ende die Datei freigeben statt zurueckzuspulen (Auto-Cue spielt
    Library-Dateien — ein autocue-Lauf von der Befehlszeile holt sie sich
    nicht ueber claim_files frei)."""
    player = _ACTIVE
    if player is None or is_locked(path):
        return False
    try:
        if release_at_end:
            return bool(player.play(path, queue, start=start, release_at_end=True))
        if start is None:
            return bool(player.play(path, queue))
        return bool(player.play(path, queue, start=start))
    except RuntimeError:
        # Qt-Objekt schon abgebaut (App-Ende) — wie "kein Player".
        return False


def release_file(path=None) -> None:
    """Datei (oder alles bei None) freigeben — VOR rename/delete/move."""
    player = _ACTIVE
    if player is None:
        return
    try:
        player.release(path)
    except RuntimeError:
        pass


def _fmt_ms(ms: int) -> str:
    total = max(0, int(ms or 0)) // 1000
    minutes, seconds = divmod(total, 60)
    return f"{minutes}:{seconds:02d}"


def _fraction(value) -> float:
    """Anteil auf 0..1 klemmen (kaputte Werte: 0)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if value != value:   # NaN
        return 0.0
    return min(1.0, max(0.0, value))


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (OSError, ValueError):
        return a == b


def _qt_backend(parent):
    """Standard-Backend: (QMediaPlayer, QAudioOutput). ImportError/Exception
    -> Audio nicht verfuegbar (PreviewPlayer faengt das)."""
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    player = QMediaPlayer(parent)
    audio = QAudioOutput(parent)
    # Lautstaerke setzt PreviewPlayer._ensure_backend gleich danach aus dem
    # Regler (bis 22.11.2026 hier fest 1.0).
    player.setAudioOutput(audio)
    return player, audio


def output_volume(level) -> float:
    """Reglerstellung (0-100 %) -> lineare Lautstaerke fuer QAudioOutput
    (0.0-1.0). Ein linearer Regler waere fast auf seiner ganzen Strecke
    gefuehlt "laut" und erst ganz links leise; Qt empfiehlt fuer Regler
    QtAudio.convertVolume(logarithmisch -> linear). Lazy importiert (der
    Modul-Import bleibt QtMultimedia-frei); fehlt es, rechnet dieselbe Formel
    wie Qt in Python (qaudio.cpp: v > 0.99 -> 1, sonst -ln(1-v)/ln(100))."""
    try:
        x = float(level) / 100.0
    except (TypeError, ValueError):
        return 1.0
    x = min(1.0, max(0.0, x))
    try:
        try:
            from PySide6.QtMultimedia import QtAudio as audio_ns
        except ImportError:
            from PySide6.QtMultimedia import QAudio as audio_ns   # PySide6 < 6.7
        scale = audio_ns.VolumeScale
        out = float(audio_ns.convertVolume(x, scale.LogarithmicVolumeScale,
                                           scale.LinearVolumeScale))
    except Exception:
        out = 1.0 if x > 0.99 else -math.log(1.0 - x) / math.log(100.0)
    return min(1.0, max(0.0, out))


def volume_icon_name(level: int) -> str:
    """Lautsprecher-Symbol zur Stellung: stumm / unter 50 % / darueber."""
    if level <= 0:
        return "volume-x"
    return "volume-1" if level < 50 else "volume-2"


def volume_text(level: int) -> str:
    """Tooltip des Reglers: "Lautstärke: 70 %" bzw. "Ton aus"."""
    if level <= 0:
        return t("Ton aus")
    return t("Lautstärke: {pct} %").format(pct=int(level))


def _config_level(cfg, key: str, default: int, minimum: int) -> int:
    try:
        value = int(cfg.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(100, value))


def _load_volume() -> tuple[int, int]:
    """(Stellung, Wiederherstellen-Stellung) aus der Config; kaputte Werte ->
    Default, ausserhalb 0-100 -> geklemmt."""
    try:
        cfg = Config()
        level = _config_level(cfg, VOLUME_KEY, DEFAULT_VOLUME, 0)
        restore = _config_level(cfg, VOLUME_RESTORE_KEY, level or DEFAULT_VOLUME, 1)
    except Exception:
        return DEFAULT_VOLUME, DEFAULT_VOLUME
    return level, restore


def _qt_devices():
    """Alle Ausgabegeraete (QAudioDevice-Liste); leer ohne QtMultimedia."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
        return list(QMediaDevices.audioOutputs())
    except Exception:
        return []


def _device_id_hex(device) -> str:
    try:
        return bytes(device.id()).hex()
    except Exception:
        return ""


def read_embedded_cover(path: str) -> bytes | None:
    """Eingebettetes Cover (ID3 APIC / FLAC picture) als Bytes — None ohne.
    Liest nur den Tag-Kopf, kein ganzer Datei-Read."""
    ext = Path(path).suffix.lower()
    if ext in (".mp3", ".wav"):
        # Direkt ueber den ID3-Tag — mutagen.File erkennt eine Datei ohne
        # Audio-Frames (Tests) sonst nicht als MP3.
        try:
            import mutagen.id3
            tags = mutagen.id3.ID3(path)
        except Exception:
            return None
        for key in tags.keys():
            if str(key).startswith("APIC"):
                try:
                    return bytes(tags[key].data)
                except Exception:
                    return None
        return None
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
    except Exception:
        return None
    if audio is None:
        return None
    try:
        pictures = getattr(audio, "pictures", None)
        if pictures:
            return bytes(pictures[0].data)
        tags = getattr(audio, "tags", None)
        if tags is not None:
            for key in tags.keys():
                if str(key).startswith("APIC"):
                    return bytes(tags[key].data)
    except Exception:
        return None
    return None


def _rounded(pixmap: QPixmap, radius: int = 6) -> QPixmap:
    out = QPixmap(pixmap.size())
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, pixmap.width(), pixmap.height(), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return out


class _SeekSlider(QSlider):
    """Seek-Leiste: Linksklick springt DIREKT an die Klickposition (Fusion
    macht aus einem Groove-Klick sonst nur einen 10-ms-PageStep, Review
    01.11.2026) und zieht ab dort weiter. ``jumped`` meldet den Sprung."""

    jumped = Signal(int)

    def _handle_rect(self):
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                      QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                      QStyle.SubControl.SC_SliderHandle, self)
        return opt, groove, handle

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            # Mit der ECHTEN Griff-/Rillen-Geometrie rechnen (Qt-Rezept), sonst
            # sitzt der Griff nach setValue am Rand nicht unter dem Zeiger und
            # Qt wertet den Druck zusaetzlich als PageStep (+10 s, Review
            # 01.11.2026).
            opt, groove, handle = self._handle_rect()
            slider_len = max(1, handle.width())
            slider_min = groove.x()
            slider_max = groove.right() - slider_len + 1
            pos = int(event.position().x()) - slider_len // 2
            value = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), pos - slider_min,
                max(1, slider_max - slider_min), opt.upsideDown,
            )
            self.setValue(value)
            self.jumped.emit(value)
            _opt, _groove, handle = self._handle_rect()
            if not handle.contains(event.position().toPoint()):
                # Rand: Griff bleibt neben dem Zeiger — den Druck NICHT als
                # Rillen-Klick an Qt geben (waere ein PageStep obendrauf).
                event.accept()
                return
        super().mousePressEvent(event)


class _VolumeSlider(_SeekSlider):
    """Lautstaerke-Regler: Klick auf die Rille springt dorthin (wie die
    Zeitleiste), Pfeiltasten ueber singleStep, das Mausrad hier selbst: je
    Raste genau EIN singleStep. QSlider rechnete eine Raste als
    wheelScrollLines (3) x singleStep = 15 % und mit Strg/Umschalt als
    PageStep. Feine Touchpad-Deltas werden bis zu einer Raste gesammelt."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._wheel_rest = 0

    def wheelEvent(self, event):
        delta = event.angleDelta()
        # Wie QAbstractSlider: nach rechts scrollen liefert negative x-Werte.
        step = delta.y() if delta.y() else -delta.x()
        if event.inverted():
            step = -step
        if not step:
            event.ignore()
            return
        self._wheel_rest += step
        notches = int(self._wheel_rest / 120)
        if notches:
            self._wheel_rest -= notches * 120
            self.setValue(self.value() + notches * self.singleStep())
        event.accept()


class _TrackLabel(QLabel):
    """Titel bzw. Artist des Players.

    In der Leiste (eine Zeile, ohne Kuerzen) ein gewoehnliches QLabel wie
    bisher: ein zu langer Text laeuft am Rand aus. In der grossen Ansicht
    (set_lines) bricht der Titel auf bis zu zwei Zeilen um und die letzte
    Zeile endet mit '…' — neben dem grossen Cover ist weniger Breite, dafuer
    Hoehe frei (20.12.2026). Der volle Text steht weiter im Tooltip."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._max_lines = 1
        self._elide = False

    def set_lines(self, max_lines: int, elide: bool) -> None:
        max_lines = max(1, int(max_lines))
        if (max_lines, bool(elide)) == (self._max_lines, self._elide):
            return
        self._max_lines = max_lines
        self._elide = bool(elide)
        self.updateGeometry()
        self.update()

    def _plain(self) -> bool:
        return self._max_lines <= 1 and not self._elide

    def shown_lines(self, width: int | None = None) -> list[str]:
        """Die Zeilen, wie sie bei dieser Breite gezeichnet werden."""
        text = self.text()
        width = self.contentsRect().width() if width is None else int(width)
        if self._plain() or not text:
            return [text]
        metrics = self.fontMetrics()
        if width <= 0:
            return [text]
        if self._max_lines <= 1:
            return [metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)]
        layout = QTextLayout(text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        lines: list[str] = []
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start = line.textStart()
            if len(lines) == self._max_lines - 1:
                # letzte erlaubte Zeile: der ganze Rest, gekuerzt
                lines.append(metrics.elidedText(text[start:].strip(), Qt.TextElideMode.ElideRight, width))
                break
            lines.append(text[start:start + line.textLength()].strip())
        layout.endLayout()
        return lines or [text]

    def hasHeightForWidth(self) -> bool:
        return self._max_lines > 1 or super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:
        if self._max_lines <= 1:
            return super().heightForWidth(width)
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        count = max(1, len(self.shown_lines(inner)))
        return count * self.fontMetrics().lineSpacing() + margins.top() + margins.bottom()

    def minimumSizeHint(self) -> QSize:
        if self._plain():
            return super().minimumSizeHint()
        return QSize(40, self.fontMetrics().lineSpacing())

    def paintEvent(self, event) -> None:
        if self._plain():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        step = self.fontMetrics().lineSpacing()
        lines = self.shown_lines(rect.width())
        y = rect.top() + max(0, (rect.height() - len(lines) * step) // 2)
        for line in lines:
            painter.drawText(QRect(rect.left(), y, rect.width(), step),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            y += step
        painter.end()


class _BarRow(QHBoxLayout):
    """Hauptzeile der Leiste: links (Cover/Titel) | Mitte | rechts.

    Bis 22.11.2026 reine Stretch-Faktoren 1:2:1 (Mitte hoechstens 760 px):
    beide Seiten gleich breit, der Play-Button genau in der Mitte (Spotify).
    Rechts kam der Lautstaerke-Regler dazu. Mit 1:2:1 haette er der
    Geraeteliste (bzw. per Mindestbreite dem Titel) den Platz genommen —
    bei der Mindest-Fensterbreite schon vorher knapp. Jetzt rechnet die
    Zeile die Stretch-Faktoren in Pixeln: beide Seiten behalten ihr
    bisheriges Mass; reicht das rechts nicht fuer Regler + Geraeteliste in
    Wunschbreite + Schliessen, bekommt die rechte Seite hoechstens
    ``right_grant`` px (was der Regler netto dazubringt) von der Mitte dazu — die
    Zeitleiste gibt den Platz ab, Titel und Geraeteliste werden nie
    schmaler als vorher. Breite Fenster mit Luft rechts bleiben symmetrisch.

    Erwartet genau drei Widgets (links, Mitte, rechts); Mindestbreiten und
    die Hoechstbreite der Mitte setzt QBoxLayout wie gehabt durch."""

    def __init__(self, parent=None, right_grant: int = 0):
        super().__init__(parent)
        self._right_grant = max(0, int(right_grant))

    def setGeometry(self, rect):
        self._update_stretch(rect.width())
        super().setGeometry(rect)

    def _update_stretch(self, width: int) -> None:
        if self.count() != 3:
            return
        left, center, right = (self.itemAt(i).widget() for i in range(3))
        if left is None or center is None or right is None:
            return
        margins = self.contentsMargins()
        space = max(0, width - margins.left() - margins.right() - 2 * max(0, self.spacing()))
        # Bisheriges Mass einer Seite: ein Viertel, bzw. bei voller Mitte die
        # Haelfte des Rests.
        side = max(space / 4.0, (space - center.maximumWidth()) / 2.0)
        extra = min(max(0.0, right.sizeHint().width() - side), float(self._right_grant))
        wanted = (side, space - 2 * side - extra, side + extra)
        for i, px in enumerate(wanted):
            stretch = max(1, int(round(px)))
            # Nur bei Aenderung: setStretch invalidiert das Layout (ein
            # weiterer Durchlauf mit denselben Werten aendert nichts mehr).
            if self.stretch(i) != stretch:
                self.setStretch(i, stretch)


class PreviewPlayer(QWidget):
    """Leiste + Wiedergabe-Backend. ``backend_factory(parent)`` liefert
    (player, audio_output) — Tests injizieren einen Fake mit denselben
    Signalen (positionChanged, durationChanged, playbackStateChanged,
    mediaStatusChanged, errorOccurred). ``devices_source()`` liefert die
    Ausgabegeraete (Default QMediaDevices.audioOutputs)."""

    error = Signal(str)              # Meldung fuers Log (Modul "App")
    playback_changed = Signal(bool)  # True = spielt
    track_changed = Signal(str)      # neuer Pfad (auch per Weiter/Zurueck)
    # Abspielposition als Anteil 0..1 der Dauer: (Pfad, Anteil), ("", -1.0)
    # wenn nichts geladen ist. Bei jedem Positions-Tick des Backends, nach
    # einem Sprung sofort (01.12.2026: Positionsbalken der Auto-Cue-Waveform).
    position_changed = Signal(str, float)
    # Leiste eingeblendet (True, erstes Abspielen) / ausgeblendet (False,
    # Freigeben/Schliessen) — MainWindow verteilt danach den Platz unten neu.
    shown_changed = Signal(bool)
    # claim_files aus einem Worker-Thread: (Pfade, threading.Event) — der
    # GUI-Thread gibt die Dateien frei und setzt das Event.
    _release_requested = Signal(object, object)

    def __init__(self, parent=None, backend_factory=None, devices_source=None):
        super().__init__(parent)
        self.setObjectName("previewBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(BAR_H)
        self._expanded = False
        self._shown = False
        self._cover_data: bytes | None = None
        self._cover_px = COVER_PX
        self._backend_factory = backend_factory or _qt_backend
        self._devices_source = devices_source or _qt_devices
        self._player = None
        self._audio = None
        self._available: bool | None = None  # None = noch nicht versucht
        self._path = ""
        # Datei, die _load gerade oeffnet (zwischen Sperr-Pruefung und
        # setSource): zaehlt fuer claim_files schon als "gehalten".
        self._loading = ""
        self._release_requested.connect(self._on_release_requested)
        self._queue: list[str] = []
        # Optionaler Lieferant der aktuellen Tabellen-Reihenfolge (Page-
        # Methode): Weiter/Zurueck folgen so einer spaeteren Umsortierung und
        # neuen Zeilen; faellt er aus (Page abgebaut), gilt der Schnappschuss.
        self._queue_provider = None
        # Am Track-Ende freigeben statt zurueckspulen (play(release_at_end=
        # True), Auto-Cue: Library-Dateien). Gilt fuer die Warteschlange, mit
        # der so gespielt wurde — also auch fuer Weiter/Zurueck darin.
        self._release_at_end = False
        self._playing = False
        self._seeking = False
        self._moved_since_press = False
        self._duration = 0
        # Abspielen ab einem Anteil (play(start=...), seek_fraction), solange
        # die Dauer noch nicht bekannt ist: angewandt in _on_duration.
        self._pending_start: float | None = None
        self._last_ms = 0            # zuletzt bekannte Position (positionChanged/Sprung)
        self._playing_state = None   # QMediaPlayer.PlaybackState.PlayingState (lazy)
        self._end_of_media = None    # QMediaPlayer.MediaStatus.EndOfMedia (lazy)
        self._not_loaded_statuses: tuple = ()   # NoMedia, LoadingMedia (lazy)
        self._devices_watch = None

        # Stretch 1:2:1 nur als Startwert — _BarRow rechnet ihn je Breite neu
        # (Platz fuer den Lautstaerke-Regler kommt aus der Mitte).
        row = _BarRow(self, right_grant=VOLUME_GROWTH_W)
        row.setContentsMargins(BAR_MARGIN, 0, BAR_MARGIN, 0)
        row.setSpacing(12)
        self._row = row

        # -- links: Cover + Titel/Artist ------------------------------------
        left = QWidget()
        self._left_box = left
        left.setObjectName("previewText")
        left_row = QHBoxLayout(left)
        left_row.setContentsMargins(0, 0, 0, 0)
        left_row.setSpacing(12)
        self._left_row = left_row
        self._cover = QLabel()
        self._cover.setObjectName("previewCover")
        self._cover.setFixedSize(COVER_PX, COVER_PX)
        self._cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_row.addWidget(self._cover, 0, Qt.AlignmentFlag.AlignVCenter)
        # Titel/Artist als eigenes Widget: in der grossen Ansicht reicht der
        # Block ueber die linke Spalte hinaus bis kurz vor die Knoepfe.
        self._text_box = QWidget()
        self._text_box.setObjectName("previewText")
        text = QVBoxLayout(self._text_box)
        text.setSpacing(2)
        text.setContentsMargins(0, 0, 0, 0)
        self._title = _TrackLabel("")
        self._title.setObjectName("previewTitle")
        self._sub = _TrackLabel("")
        self._sub.setObjectName("previewSub")
        text.addWidget(self._title)
        text.addWidget(self._sub)
        self._text_col = text
        left_row.addWidget(self._text_box, 1)
        left.setMinimumWidth(220)
        left.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(left, 1)

        # -- Mitte: Zurueck / Play / Weiter + Zeitleiste ----------------------
        center = QWidget()
        center.setObjectName("previewCenter")
        center.setMaximumWidth(760)
        self._center = center
        center_col = QVBoxLayout(center)
        center_col.setContentsMargins(0, 9, 0, 9)
        center_col.setSpacing(2)
        self._center_col = center_col
        controls = QHBoxLayout()
        controls.setSpacing(CONTROLS_SPACING)
        controls.addStretch(1)
        self._prev = _RoundIconButton("skip-back", SKIP_BTN, 18, "plain")
        self._prev.setObjectName("previewSkip")
        self._prev.clicked.connect(lambda: self.previous_track())
        controls.addWidget(self._prev, 0, Qt.AlignmentFlag.AlignVCenter)
        self._toggle = _RoundIconButton("play-filled", PLAY_BTN, 18, "primary")
        self._toggle.setObjectName("previewToggle")
        # lambda: clicked(bool) wuerde 'checked' als Argument durchreichen.
        self._toggle.clicked.connect(lambda: self.toggle())
        controls.addWidget(self._toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self._next = _RoundIconButton("skip-forward", SKIP_BTN, 18, "plain")
        self._next.setObjectName("previewSkip")
        self._next.clicked.connect(lambda: self.next_track())
        controls.addWidget(self._next, 0, Qt.AlignmentFlag.AlignVCenter)
        controls.addStretch(1)
        center_col.addLayout(controls)

        # Zeitleiste als eigenes Widget: in der grossen Ansicht zieht sie aus
        # der Mitte unter die Hauptzeile und laeuft dort ueber die ganze Breite.
        self._timeline = QWidget()
        self._timeline.setObjectName("previewTimeline")
        progress = QHBoxLayout(self._timeline)
        progress.setContentsMargins(0, 0, 0, 0)
        progress.setSpacing(10)
        self._left = QLabel("0:00")
        self._left.setObjectName("previewTime")
        self._left.setMinimumWidth(40)
        self._left.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._seek = _SeekSlider(Qt.Orientation.Horizontal)
        self._seek.setObjectName("previewSeek")
        self._seek.setRange(0, 0)
        self._seek.setSingleStep(1_000)   # Pfeiltasten: 1 s
        self._seek.setPageStep(10_000)    # Bild auf/ab: 10 s
        self._seek.setCursor(Qt.CursorShape.PointingHandCursor)
        self._seek.sliderPressed.connect(self._on_seek_pressed)
        self._seek.sliderReleased.connect(self._on_seek_released)
        self._seek.sliderMoved.connect(self._on_slider_moved)
        self._seek.jumped.connect(self._seek_to)
        # Tastatur/PageStep (actionTriggered) — ohne das aenderte sich nur
        # der Regler, die Wiedergabe sprang nicht mit.
        self._seek.actionTriggered.connect(self._on_seek_action)
        self._right = QLabel("-0:00")  # Restzeit (wie "time remaining")
        self._right.setObjectName("previewTime")
        self._right.setMinimumWidth(44)
        progress.addWidget(self._left, 0, Qt.AlignmentFlag.AlignVCenter)
        progress.addWidget(self._seek, 1)
        progress.addWidget(self._right, 0, Qt.AlignmentFlag.AlignVCenter)
        center_col.addWidget(self._timeline)
        row.addWidget(center, 2)

        # -- rechts: Lautstaerke + Ausgabegeraet + Schliessen ------------------
        right = QWidget()
        right.setObjectName("previewText")
        right_row = QHBoxLayout(right)
        right_row.setContentsMargins(0, 0, 0, 0)
        right_row.setSpacing(RIGHT_SPACING)
        right_row.addStretch(1)
        volume_box = QHBoxLayout()
        volume_box.setContentsMargins(0, 0, 0, 0)
        volume_box.setSpacing(VOLUME_GAP)
        # Lautsprecher-Symbol (bis 22.11.2026 ein reines Label vor der
        # Geraeteliste): Klick schaltet stumm bzw. auf die vorige Stellung.
        self._mute = _RoundIconButton("volume-2", MUTE_BTN, 16, "plain")
        self._mute.setObjectName("previewMute")
        self._mute.clicked.connect(lambda: self.toggle_mute())  # clicked(bool) nicht durchreichen
        volume_box.addWidget(self._mute, 0, Qt.AlignmentFlag.AlignVCenter)
        self._volume = _VolumeSlider(Qt.Orientation.Horizontal)
        self._volume.setObjectName("previewVolume")
        self._volume.setRange(0, 100)
        self._volume.setSingleStep(VOLUME_STEP)
        self._volume.setPageStep(2 * VOLUME_STEP)
        self._volume.setFixedWidth(VOLUME_W)
        self._volume.setCursor(Qt.CursorShape.PointingHandCursor)
        # Gemerkte Stellung VOR dem Verbinden setzen: der Start schreibt nichts.
        level, self._volume_restore = _load_volume()
        self._volume.setValue(level)
        self._volume_saved = (level, self._volume_restore)
        self._volume_save_timer = QTimer(self)
        self._volume_save_timer.setSingleShot(True)
        self._volume_save_timer.setInterval(VOLUME_SAVE_DELAY_MS)
        self._volume_save_timer.timeout.connect(self._commit_volume)
        self._volume.valueChanged.connect(self._on_volume_changed)
        # Drag: live hoerbar, gespeichert erst beim Loslassen.
        self._volume.sliderPressed.connect(self._volume_save_timer.stop)
        self._volume.sliderReleased.connect(self._commit_volume)
        volume_box.addWidget(self._volume, 0, Qt.AlignmentFlag.AlignVCenter)
        right_row.addLayout(volume_box)
        self._device = QComboBox()
        self._device.setObjectName("previewDevice")
        self._device.setMinimumWidth(160)
        self._device.setMaximumWidth(300)
        self._device.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._device.currentIndexChanged.connect(self._on_device_chosen)
        right_row.addWidget(self._device, 0, Qt.AlignmentFlag.AlignVCenter)
        self._close = _RoundIconButton("x", SKIP_BTN, 14, "ghost")
        self._close.setObjectName("previewClose")
        # lambda, NICHT self.release direkt: clicked(bool) reichte 'False' als
        # path durch und release() kehrte sofort um (Review 01.11.2026).
        self._close.clicked.connect(lambda: self.release())
        right_row.addWidget(self._close, 0, Qt.AlignmentFlag.AlignVCenter)
        # Keine feste Mindestbreite mehr (bis 22.11.2026: 220 px, schmaler als
        # der Inhalt): die des Layouts (Regler + Geraeteliste-Minimum +
        # Schliessen) gilt, sonst ueberlappten die Widgets im engen Fenster.
        row.addWidget(right, 1)

        self._set_cover(None)
        self._update_toggle_icon()
        self._update_skip_buttons()
        self._populate_devices()
        # Geraete-Liste schon VOR dem ersten Abspielen aktuell halten
        # (QMediaDevices braucht kein Player-Backend).
        self._watch_devices()
        self.retranslate()
        self.hide()

    # -- Ein-/Ausblenden und grosse Ansicht --------------------------------
    def _set_bar_visible(self, visible: bool) -> None:
        if visible:
            self.show()
        else:
            self.hide()
        if visible != self._shown:
            self._shown = visible
            self.shown_changed.emit(visible)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        """Grosse Ansicht ein/aus (MainWindow: kein Lauf aktiv -> der Player
        nimmt den Platz der Lauf-Leiste mit). Die Hauptzeile bleibt in den
        oberen 84 px; das Cover wird gross und steht ueber die ganze Hoehe,
        die Zeitleiste zieht darunter und laeuft ueber die ganze Breite."""
        expanded = bool(expanded)
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self.setUpdatesEnabled(False)
        try:
            if expanded:
                # Cover, Titelblock und Zeitleiste verlassen ihre Layouts und
                # werden von Hand gesetzt (_place_expanded). Die Hauptzeile
                # (links | Mitte | rechts) rechnet weiter wie in der Leiste:
                # Knoepfe, Lautstaerke, Geraeteliste und Schliessen bleiben
                # waagerecht, wo sie sind.
                self._left_row.removeWidget(self._cover)
                self._left_row.removeWidget(self._text_box)
                self._cover.setParent(self)
                self._text_box.setParent(self)
                self._center_col.removeWidget(self._timeline)
                self._timeline.setParent(self)
                self._row.setContentsMargins(BAR_MARGIN, 0, BAR_MARGIN, RUN_BAR_H)
                self.setFixedHeight(EXPANDED_H)
            else:
                self._left_row.addWidget(self._cover, 0, Qt.AlignmentFlag.AlignVCenter)
                self._left_row.addWidget(self._text_box, 1)
                self._center_col.addWidget(self._timeline)
                self._row.setContentsMargins(BAR_MARGIN, 0, BAR_MARGIN, 0)
                self.setFixedHeight(BAR_H)
            self._cover_px = COVER_PX_LARGE if expanded else COVER_PX
            self._cover.setFixedSize(self._cover_px, self._cover_px)
            # Titel und Artist: in der Leiste je eine halbe Hoehe (Titel auf
            # Hoehe der Knoepfe, Artist auf Hoehe der Zeitleiste); in der
            # grossen Ansicht als Block zusammen, mittig neben den Knoepfen.
            self._text_col.setSpacing(4 if expanded else 2)
            self._title.set_lines(2 if expanded else 1, elide=expanded)
            self._sub.set_lines(1, elide=expanded)
            self._text_col.setAlignment(
                self._title, Qt.AlignmentFlag.AlignBottom if expanded else Qt.AlignmentFlag(0))
            self._text_col.setAlignment(
                self._sub, Qt.AlignmentFlag.AlignTop if expanded else Qt.AlignmentFlag(0))
            self._toggle.set_diameter(*((PLAY_BTN_LARGE, 22) if expanded else (PLAY_BTN, 18)))
            for button in (self._prev, self._next):
                button.set_diameter(*((SKIP_BTN_LARGE, 20) if expanded else (SKIP_BTN, 18)))
            # QSS-Regeln der grossen Ansicht (#previewBar[expanded="true"] ...):
            # Qt wertet sie erst nach erneutem Polieren aus — auch bei den
            # Kindern, deren Regel am Zustand der Leiste haengt.
            self.setProperty("expanded", expanded)
            for widget in (self, self._title, self._sub, self._seek, self._left, self._right):
                widget.style().unpolish(widget)
                widget.style().polish(widget)
            self._set_cover(self._cover_data)     # in der neuen Groesse
            self._cover.show()
            self._text_box.show()
            self._timeline.show()
            self._row.invalidate()
            self._row.activate()
            self._place_expanded()
        finally:
            self.setUpdatesEnabled(True)

    def _place_expanded(self) -> None:
        """Grosse Ansicht: Cover links ueber die ganze Hoehe, Zeitleiste von
        dessen rechter Kante bis zum rechten Rand."""
        if not self._expanded:
            return
        self._cover.setGeometry(BAR_MARGIN, BAR_MARGIN, COVER_PX_LARGE, COVER_PX_LARGE)
        self._cover.raise_()
        x = BAR_MARGIN + COVER_PX_LARGE + COVER_GAP_LARGE
        # Titelblock: rechts vom Cover bis kurz vor den Zurueck-Knopf (die
        # Knoepfe stehen mittig in der mittleren Spalte), ueber die Hoehe der
        # Hauptzeile.
        controls_half = PLAY_BTN_LARGE // 2 + CONTROLS_SPACING + SKIP_BTN_LARGE
        center = self._center.geometry()
        text_right = center.x() + center.width() // 2 - controls_half - TEXT_GAP_LARGE
        self._text_box.setGeometry(x, TEXT_TOP_LARGE, max(TEXT_MIN_W_LARGE, text_right - x), BAR_H)
        self._text_box.raise_()
        height = max(self._timeline.sizeHint().height(), self._timeline.minimumSizeHint().height())
        width = max(0, self.width() - x - BAR_MARGIN)
        self._timeline.setGeometry(x, TIMELINE_CENTER_Y - height // 2, width, height)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_expanded()

    def event(self, event) -> bool:
        handled = super().event(event)
        # Schrift/Theme geaendert: die von Hand gesetzte Zeitleiste folgt
        # ihrer neuen Wunschhoehe.
        if event.type() == QEvent.Type.LayoutRequest:
            self._place_expanded()
        return handled

    # -- Backend ----------------------------------------------------------
    def _ensure_backend(self) -> bool:
        if self._player is not None:
            return True
        if self._available is False:
            return False
        try:
            from PySide6.QtMultimedia import QMediaPlayer
            self._playing_state = QMediaPlayer.PlaybackState.PlayingState
            self._end_of_media = QMediaPlayer.MediaStatus.EndOfMedia
            self._not_loaded_statuses = (QMediaPlayer.MediaStatus.NoMedia,
                                         QMediaPlayer.MediaStatus.LoadingMedia)
            player, audio = self._backend_factory(self)
        except Exception as e:
            self._available = False
            self.error.emit(t("Vorhör-Player: Audio nicht verfügbar ({err}) — Dateien werden extern geöffnet.").format(err=e))
            return False
        self._player, self._audio = player, audio
        self._available = True
        player.positionChanged.connect(self._on_position)
        player.durationChanged.connect(self._on_duration)
        player.playbackStateChanged.connect(self._on_state)
        player.mediaStatusChanged.connect(self._on_media_status)
        player.errorOccurred.connect(self._on_error)
        seekable_changed = getattr(player, "seekableChanged", None)
        if seekable_changed is not None:
            seekable_changed.connect(lambda _seekable: self._apply_pending_start())
        self._apply_selected_device()
        # Reglerstellung (gemerkt oder vor dem ersten Abspielen verstellt).
        self._apply_volume()
        self._watch_devices()
        return True

    @property
    def available(self) -> bool | None:
        return self._available

    # -- Ausgabegeraet ----------------------------------------------------
    def _populate_devices(self) -> None:
        """Dropdown aus devices_source fuellen; Vorauswahl = gemerktes Geraet
        (Config), sonst das System-Default."""
        try:
            devices = list(self._devices_source())
        except Exception:
            devices = []
        wanted = ""
        try:
            wanted = str(Config().get(AUDIO_DEVICE_KEY, "") or "")
        except Exception:
            pass
        self._device.blockSignals(True)
        try:
            self._device.clear()
            saved_idx = default_idx = -1
            for i, dev in enumerate(devices):
                hex_id = _device_id_hex(dev)
                label = dev.description()
                try:
                    if dev.isDefault():
                        label = f"{label} ({t('Standard')})"
                        if default_idx < 0:
                            default_idx = i
                except Exception:
                    pass
                self._device.addItem(label, hex_id)
                self._device.setItemData(i, dev, Qt.ItemDataRole.UserRole + 1)
                if wanted and hex_id == wanted and saved_idx < 0:
                    saved_idx = i
            # Gemerktes Geraet > System-Default > erstes (Audit 01.11.2026:
            # Qt liefert das Default nicht zwingend zuerst — ein abgestecktes
            # gemerktes Geraet landete sonst z.B. auf dem HDMI-Ausgang).
            select = saved_idx if saved_idx >= 0 else default_idx if default_idx >= 0 else (0 if devices else -1)
            if select >= 0:
                self._device.setCurrentIndex(select)
            self._device.setEnabled(bool(devices))
        finally:
            self._device.blockSignals(False)
        self._device.setToolTip(self._device.currentText() or t("Ausgabegerät"))
        # Hot-Plug: Combo und QAudioOutput muessen dasselbe Geraet meinen.
        self._apply_selected_device()

    def _watch_devices(self) -> None:
        """Geraete-Liste aktualisieren, wenn Kopfhoerer/USB-DAC kommen oder gehen."""
        if self._devices_watch is not None:
            return
        try:
            from PySide6.QtMultimedia import QMediaDevices
            self._devices_watch = QMediaDevices(self)
            self._devices_watch.audioOutputsChanged.connect(lambda: self._populate_devices())
        except Exception:
            self._devices_watch = None

    def _selected_device(self):
        idx = self._device.currentIndex()
        if idx < 0:
            return None
        return self._device.itemData(idx, Qt.ItemDataRole.UserRole + 1)

    def _apply_selected_device(self) -> None:
        dev = self._selected_device()
        if dev is None or self._audio is None:
            return
        try:
            self._audio.setDevice(dev)
        except Exception as e:
            self.error.emit(t("Vorhör-Player: Ausgabegerät nicht setzbar: {err}").format(err=e))

    def _on_device_chosen(self, index: int) -> None:
        if index < 0:
            return
        self._apply_selected_device()
        self._device.setToolTip(self._device.itemText(index))
        hex_id = self._device.itemData(index) or ""
        try:
            cfg = Config()
            cfg.set(AUDIO_DEVICE_KEY, hex_id)
            cfg.save()
        except Exception:
            pass

    def current_device_id(self) -> str:
        idx = self._device.currentIndex()
        return str(self._device.itemData(idx) or "") if idx >= 0 else ""

    # -- Lautstaerke ------------------------------------------------------
    def volume(self) -> int:
        """Reglerstellung 0-100 % (0 = stumm)."""
        return self._volume.value()

    def set_volume(self, level: int) -> None:
        """Regler stellen — wirkt sofort, gespeichert nach kurzer Pause."""
        self._volume.setValue(int(level))

    def is_muted(self) -> bool:
        return self._volume.value() <= 0

    def toggle_mute(self) -> None:
        """Klick aufs Lautsprecher-Symbol: stumm (Regler auf 0, die Stellung
        wird gemerkt) bzw. zurueck auf die gemerkte Stellung."""
        level = self._volume.value()
        if level > 0:
            self._volume_restore = level
            self._volume.setValue(0)
        else:
            self._volume.setValue(self._volume_restore or DEFAULT_VOLUME)
        self._commit_volume()   # eindeutige Aktion: sofort speichern

    def _apply_volume(self) -> None:
        if self._audio is None:
            return
        try:
            self._audio.setVolume(output_volume(self._volume.value()))
        except Exception:
            pass  # Backend ohne Lautstaerke (Fake) — Wiedergabe geht trotzdem

    def _on_volume_changed(self, _value: int) -> None:
        self._apply_volume()   # live, auch waehrend eines Drags
        self._update_volume_ui(live=True)
        if not self._volume.isSliderDown():
            # Mausrad, Pfeiltasten, Klick auf die Rille: nach kurzer Ruhe
            # speichern (ein Drag speichert beim Loslassen).
            self._volume_save_timer.start()

    def _commit_volume(self) -> None:
        """Stellung in die Config schreiben (nur bei Aenderung)."""
        self._volume_save_timer.stop()
        level = self._volume.value()
        if level > 0:
            self._volume_restore = level
        state = (level, self._volume_restore)
        if state == self._volume_saved:
            return
        self._volume_saved = state
        try:
            cfg = Config()
            cfg.set(VOLUME_KEY, level)
            cfg.set(VOLUME_RESTORE_KEY, self._volume_restore)
            cfg.save()
        except Exception:
            pass

    def _flush_volume_save(self) -> None:
        """Ausstehende Speicherung sofort erledigen (Schliessen der App:
        MainWindow.closeEvent ruft release())."""
        if self._volume_save_timer.isActive():
            self._commit_volume()

    def _update_volume_ui(self, live: bool = False) -> None:
        level = self._volume.value()
        self._mute.set_icon_name(volume_icon_name(level))
        self._mute.setToolTip(t("Ton an") if level <= 0 else t("Stummschalten"))
        text = volume_text(level)
        self._volume.setToolTip(text)
        if live and self._volume.isVisible() and (
                self._volume.isSliderDown()
                or (QToolTip.isVisible() and self._volume.underMouse())):
            # Beim Ziehen bzw. Mausrad ueber dem Regler den Wert mitzeigen.
            QToolTip.showText(QCursor.pos(), text, self._volume)

    # -- API --------------------------------------------------------------
    def play(self, path, queue=None, start=None, release_at_end=False) -> bool:
        """Datei laden und abspielen — ohne start immer von vorn (Doppelklick
        heisst 'diesen Track hoeren'), mit start ab diesem Anteil 0..1 der
        Dauer (Auto-Cue: Klick in die Waveform, 01.12.2026; ist der Track
        schon geladen, wird nur gesprungen). queue: Pfade der Tabelle fuer
        Weiter/Zurueck (der Track selbst muss nicht drin sein). False = nicht
        moeglich. release_at_end: am Track-Ende die Datei freigeben (Leiste
        weg) statt auf Anfang zu spulen — fuer diesen und die ueber
        Weiter/Zurueck aus derselben Warteschlange gespielten Tracks."""
        path = str(path)
        if not os.path.isfile(path) or is_locked(path):
            return False
        if not self._ensure_backend():
            return False
        self._release_at_end = bool(release_at_end)
        if callable(queue):
            self._queue_provider = queue
            self._queue = self._refresh_queue()
        elif queue is not None:
            self._queue_provider = None
            self._queue = [str(p) for p in queue]
        elif not self._queue or not any(_same_file(p, path) for p in self._queue):
            self._queue_provider = None
            self._queue = [path]
        if not self._load(path, start):
            return False  # inzwischen von einem Lauf beansprucht
        self._set_bar_visible(True)
        self._player.play()
        return True

    def _refresh_queue(self) -> list[str]:
        """Aktuelle Reihenfolge vom Lieferanten; bei Fehler der Schnappschuss."""
        provider = self._queue_provider
        if provider is not None:
            try:
                fresh = provider()
                if fresh is not None:
                    self._queue = [str(p) for p in fresh]
            except Exception:
                self._queue_provider = None
        return self._queue

    def _load(self, path: str, start=None) -> bool:
        """Datei in den Player laden. False: sie ist (inzwischen) gesperrt.
        start: Anteil, ab dem gespielt wird (None = von vorn)."""
        if self._path and _same_file(self._path, path):
            if start is None:
                self._pending_start = None
                self._player.setPosition(0)
                self._last_ms = 0
                self._emit_position()
            else:
                self.seek_fraction(start)
            self._update_skip_buttons()
            return True
        with _STATE_LOCK:
            # Sperr-Pruefung und "ich oeffne sie" in EINEM Schritt: ein
            # claim_files aus einem Worker sieht die Datei danach entweder als
            # gesperrt (wir laden nicht) oder als gehalten (er laesst sie
            # freigeben) — nie dazwischen.
            if is_locked(path):
                return False
            self._loading = path
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(path))
        self._path = path
        self._loading = ""
        self._duration = 0
        self._last_ms = 0
        self._pending_start = None if start is None else _fraction(start)
        self._seek.setRange(0, 0)
        self._left.setText("0:00")
        self._right.setText("-0:00")
        self._set_labels(path)
        self._set_cover(read_embedded_cover(path))
        self._update_skip_buttons()
        self.track_changed.emit(path)
        self._emit_position()
        return True

    def _held_paths(self) -> list[str]:
        """Dateien, die das Backend offen haelt oder gerade oeffnet — auch aus
        Worker-Threads lesbar (claim_files)."""
        return [p for p in (self._path, self._loading) if p]

    def _on_release_requested(self, paths, done) -> None:
        """claim_files aus einem Worker: freigeben, dann den Worker wecken."""
        try:
            for path in paths:
                self.release(path)
        finally:
            done.set()

    def _queue_index(self, refresh: bool = False) -> int:
        queue = self._refresh_queue() if refresh else self._queue
        for i, p in enumerate(queue):
            if _same_file(p, self._path):
                return i
        return -1

    def has_next(self) -> bool:
        i = self._queue_index(refresh=True)
        return 0 <= i < len(self._queue) - 1

    def has_previous(self) -> bool:
        return self._queue_index() > 0

    def _play_from_queue(self, candidate: str) -> bool:
        return self.play(candidate, self._queue_provider or self._queue,
                         release_at_end=self._release_at_end)

    def next_track(self) -> bool:
        """Naechster Track der aktuellen Tabellen-Reihenfolge (fehlende oder
        gerade umbenannte/geloeschte Dateien ueberspringen)."""
        i = self._queue_index(refresh=True)
        for candidate in self._queue[i + 1:] if i >= 0 else []:
            if os.path.isfile(candidate) and not is_locked(candidate):
                return self._play_from_queue(candidate)
        return False

    def previous_track(self) -> bool:
        """Zurueck: nach 3 s Wiedergabe erst an den Anfang (Spotify-Logik),
        sonst der vorige Track."""
        if self._player is not None and self._path and self._seek.value() > 3_000:
            self._seek_to(0)
            return True
        i = self._queue_index(refresh=True)
        for candidate in reversed(self._queue[:i]) if i > 0 else []:
            if os.path.isfile(candidate) and not is_locked(candidate):
                return self._play_from_queue(candidate)
        return False

    def toggle(self):
        if self._player is None or not self._path:
            return
        if self._playing:
            self._player.pause()
        else:
            self._player.play()

    def stop(self):
        if self._player is not None:
            self._player.stop()

    def seek_fraction(self, fraction) -> None:
        """Im geladenen Track an den Anteil 0..1 der Dauer springen. Kann der
        Player noch nicht springen (Dauer unbekannt, noch nicht springbar oder
        noch am Laden), wird der Anteil gemerkt und angewandt, sobald es geht
        (_apply_pending_start)."""
        if self._player is None or not self._path:
            return
        self._pending_start = _fraction(fraction)
        if not self._apply_pending_start():
            self._emit_position()

    def position_fraction(self) -> float:
        """Abspielposition als Anteil 0..1 der Dauer; -1.0 ohne geladenen
        Track. Vor der ersten Dauer-Meldung: der gewuenschte Start-Anteil
        bzw. 0."""
        if not self._path:
            return -1.0
        if self._pending_start is not None:
            return self._pending_start
        if self._duration <= 0:
            return 0.0
        return min(1.0, max(0.0, self._last_ms / self._duration))

    def _emit_position(self) -> None:
        self.position_changed.emit(self._path, self.position_fraction())

    def release(self, path=None):
        """Datei freigeben: stoppen + Quelle leeren + Leiste ausblenden.
        path=None: unabhaengig vom geladenen Track; sonst nur, wenn genau
        diese Datei geladen ist."""
        # Auch ohne geladenen Track: MainWindow.closeEvent ruft release() —
        # eine eben erst per Mausrad verstellte Lautstaerke ginge sonst verloren.
        self._flush_volume_save()
        if self._player is None or not self._path:
            return
        if path is not None and not _same_file(self._path, str(path)):
            return
        self._player.stop()
        self._player.setSource(QUrl())
        self._path = ""
        self._pending_start = None
        self._last_ms = 0
        self._set_playing(False)
        self._set_bar_visible(False)
        self._emit_position()

    def current_path(self) -> str:
        return self._path

    def queue(self) -> list[str]:
        return list(self._queue)

    def is_playing(self) -> bool:
        return self._playing

    def retranslate(self):
        self._toggle.setToolTip(t("Abspielen / Pause"))
        self._prev.setToolTip(t("Vorheriger Track"))
        self._next.setToolTip(t("Nächster Track"))
        self._close.setToolTip(t("Vorhören beenden"))
        self._volume.setAccessibleName(t("Lautstärke"))
        self._update_volume_ui()
        # "(Standard)"-Zusatz in der Geraete-Liste neu uebersetzen (blockSignals
        # in _populate_devices: die Auswahl bleibt, kein Config-Write).
        self._populate_devices()
        if self._path:
            self._set_labels(self._path)

    # -- Darstellung ------------------------------------------------------
    def _set_labels(self, path: str):
        p = Path(path)
        artist, title = split_artist_title(p.stem)
        self._title.setText(title or p.stem)
        self._title.setToolTip(str(p))
        self._sub.setText(artist or p.parent.name)

    def _set_cover(self, data: bytes | None):
        # Rohdaten merken: beim Wechsel der Ansicht (set_expanded) wird das
        # Cover in der anderen Groesse neu gerechnet statt hochskaliert.
        self._cover_data = data
        px = self._cover_px
        large = px != COVER_PX
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            pixmap = pixmap.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            if pixmap.width() != px or pixmap.height() != px:
                x = max(0, (pixmap.width() - px) // 2)
                y = max(0, (pixmap.height() - px) // 2)
                pixmap = pixmap.copy(x, y, px, px)
            self._cover.setPixmap(_rounded(pixmap, 8) if large else _rounded(pixmap))
            self._cover.setProperty("placeholder", False)
        else:
            icon_px = 44 if large else 22
            self._cover.setPixmap(get_icon("music", "#5a5a5a", icon_px).pixmap(icon_px, icon_px))
            self._cover.setProperty("placeholder", True)
        self._cover.style().unpolish(self._cover)
        self._cover.style().polish(self._cover)

    def _set_playing(self, playing: bool):
        if playing == self._playing:
            return
        self._playing = playing
        self._update_toggle_icon()
        self.playback_changed.emit(playing)

    def _update_toggle_icon(self):
        self._toggle.set_icon_name("pause" if self._playing else "play-filled")

    def _update_skip_buttons(self):
        self._prev.setEnabled(bool(self._path))
        self._next.setEnabled(self.has_next())

    def _update_times(self, position: int):
        self._left.setText(_fmt_ms(position))
        remaining = max(0, self._duration - int(position))
        self._right.setText("-" + _fmt_ms(remaining))

    # -- Slots ------------------------------------------------------------
    def _on_position(self, ms: int):
        # Die Position zaehlt auch waehrend eines Drags der Zeitleiste — der
        # Track spielt weiter (Positionsbalken der Auto-Cue-Waveform).
        self._last_ms = max(0, int(ms))
        if self._path:
            self._emit_position()
        if self._seeking:
            return
        self._seek.setValue(int(ms))
        self._update_times(int(ms))

    def _on_duration(self, ms: int):
        self._duration = max(0, int(ms))
        self._seek.setRange(0, self._duration)
        self._right.setToolTip(_fmt_ms(self._duration))
        self._update_times(self._seek.value())
        if not self._apply_pending_start() and self._path:
            self._emit_position()

    def _apply_pending_start(self) -> bool:
        """Start-Anteil (play(start=...)/seek_fraction vor der Dauer) anwenden,
        sobald Dauer bekannt, der Track springbar UND fertig geladen ist —
        genau einmal. QMediaPlayer.setPosition tut nichts, solange isSeekable()
        False ist — und auch nichts, solange der Medienstatus LoadingMedia
        ist, obwohl isSeekable() dann schon True meldet (seekableChanged kommt
        VOR LoadedMedia; am echten FFmpeg-Backend gemessen, 01.12.2026: der
        erste Klick in die Waveform spielte deshalb von vorn, erst der zweite
        ab der Stelle). Darum fragen Dauer, Medienstatus und seekableChanged
        hier nach. True = gesprungen."""
        pending = self._pending_start
        player = self._player
        if pending is None or self._duration <= 0 or player is None or not self._path:
            return False
        seekable = getattr(player, "isSeekable", None)
        status = getattr(player, "mediaStatus", None)
        try:
            if callable(seekable) and not seekable():
                return False
            if callable(status) and status() in self._not_loaded_statuses:
                return False    # laedt noch: der Sprung ginge verloren
        except RuntimeError:
            return False
        self._pending_start = None
        self._seek_to(int(round(pending * self._duration)))
        return True

    def _on_state(self, state):
        self._set_playing(state == self._playing_state)

    def _on_media_status(self, status):
        if status != self._end_of_media:
            self._apply_pending_start()
        if status == self._end_of_media and self._player is not None and self._release_at_end:
            # Auto-Cue (Library-Datei): zu Ende = loslassen. Sonst hielte der
            # Player sie unbegrenzt offen, und ein autocue-Lauf von der
            # Befehlszeile koennte sie unter Windows nicht ersetzen
            # (01.12.2026).
            self.release()
            return
        if status == self._end_of_media and self._player is not None:
            # Zu Ende: auf Anfang und Pause, die Leiste bleibt. Kein
            # automatisches Weiterspielen (Anforderung vom 01.12.2026) — der
            # naechste Track startet nur ueber Weiter oder einen Doppelklick.
            self._player.stop()
            self._seek.setValue(0)
            self._update_times(0)
            self._pending_start = None
            self._last_ms = 0
            self._emit_position()
            # Die Tabelle neu fragen: eine Zeile, die waehrend der Wiedergabe
            # dazukam, schaltet den Weiter-Knopf frei.
            self._update_skip_buttons()

    def _on_error(self, _error, message: str = ""):
        name = Path(self._path).name if self._path else "?"
        self.error.emit(t("Vorhör-Player: Wiedergabe fehlgeschlagen ({name}): {err}").format(
            name=name, err=message or _error))
        self.release()

    def _on_seek_pressed(self):
        self._seeking = True
        self._moved_since_press = False

    def _on_slider_moved(self, value: int):
        self._moved_since_press = True
        self._update_times(value)

    def _on_seek_released(self):
        self._seeking = False
        # Ohne Drag hat der Klick-Sprung (jumped) schon gesucht — kein
        # zweites setPosition auf denselben Wert.
        if self._moved_since_press:
            self._seek_to(self._seek.value())

    def _on_seek_action(self, action):
        # Nur Tastatur-/PageStep-Aktionen; Drag (SliderMove) und Klick-Sprung
        # (jumped) haben eigene Wege. PySide reicht action als int — gegen
        # die Enum-Member verglichen matchte nie und jeder Drag-Schritt
        # seekte (Review 01.11.2026).
        try:
            action = int(action)
        except (TypeError, ValueError):
            return
        if self._seeking or action == QAbstractSlider.SliderAction.SliderNoAction.value:
            return
        if action == QAbstractSlider.SliderAction.SliderMove.value and self._seek.isSliderDown():
            return  # Drag: erst beim Loslassen seeken
        # Tastatur, PageStep und Mausrad (SliderMove ohne Drag) seeken sofort.
        self._seek_to(self._seek.sliderPosition())

    def _seek_to(self, ms: int):
        if self._player is not None and self._path:
            self._player.setPosition(int(ms))
            self._update_times(int(ms))
            # Sofort melden (das Backend meldet die neue Position erst mit
            # seinem naechsten Tick); ein von Hand gewaehlter Punkt ersetzt
            # einen noch offenen Start-Anteil.
            self._pending_start = None
            self._last_ms = max(0, int(ms))
            self._emit_position()
