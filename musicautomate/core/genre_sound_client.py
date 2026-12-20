"""App-Seite des Klang-Modells: Beispiele waehlen, Bau starten, Geraet fragen, Vorhersagen holen.

Ohne Qt und ohne numpy/torch: alles Schwere laeuft im Kindprozess
`python -m musicautomate.genre_sound <device|build|serve>` mit dem Python der App
(autocue_bridge.child_python). Alle Funktionen hier, die einen Prozess starten oder auf ihn warten,
blockieren und gehoeren in einen Worker, nie auf den GUI-Thread.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import math
import os
import queue
import subprocess
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from musicautomate.core.genre_rules import genre_key
from musicautomate.genre_sound import EXAMPLES_FORMAT
from musicautomate.genre_sound.store import Store, default_store

if TYPE_CHECKING:
    from musicautomate.core.library_genres import LibraryTrack

# Gemessen am 15.12.2026 (Stichprobe, neuer als alle Beispiele; genau / unter den ersten drei):
# ab 8 Tracks je Genre 55 / 82 %, ab 15 nur 49 / 66 %, weil neu benutzte Genres dann ganz fehlen.
MIN_PER_GENRE = 8
MIN_GENRES = 2
# Je Genre hoechstens so viele Beispiele, neueste zuerst. Mehr brachte nichts (300: 49 / 80 %, alle:
# 47 / 79 %) und verlaengert nur den Bau.
MAX_PER_GENRE = 100
PACKAGES = ("numpy", "soundfile", "torch", "transformers")
DEVICE_TIMEOUT_S = 180.0  # erster torch-Import auf kalter Platte dauert
CLOSE_GRACE_S = 3.0
POLL_S = 0.1

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODULE = "musicautomate.genre_sound"

# Windows-Prozessflags (winbase.h)
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_IS_WINDOWS = os.name == "nt"
_NO_WINDOW = CREATE_NO_WINDOW if _IS_WINDOWS else 0


def _tr(text: str) -> str:
    """core.i18n.t erst beim Aufruf: i18n zieht PySide6.QtCore, dieses Modul bleibt Qt-frei."""
    try:
        from musicautomate.core.i18n import t
    except Exception:  # noqa: BLE001 - im Zweifel der deutsche Text
        return text
    return t(text)


# --------------------------------------------------------------------------- Beispiele


@dataclasses.dataclass(frozen=True)
class ExampleChoice:
    tracks: tuple          # gewaehlte LibraryTracks, Genre in der Schreibweise der Klasse
    per_genre: dict        # Klasse -> Zahl ALLER ihrer Tracks (natuerliche Verteilung, ungekappt)
    too_few: tuple         # ((Genre, Zahl), ...) unter MIN_PER_GENRE, meiste zuerst
    ready: bool            # mindestens MIN_GENRES Klassen


def _usable_genre(genre: str) -> bool:
    from musicautomate.core.exporter import Exporter
    from musicautomate.core.genre_detector import GenreDetector

    if not genre or GenreDetector.is_placeholder_genre(genre):
        return False
    return Exporter.library_folder(genre)[1] is not None


def _with_genre(track: Any, genre: str) -> Any:
    if track.genre == genre:
        return track
    if dataclasses.is_dataclass(track):
        return dataclasses.replace(track, genre=genre)
    return SimpleNamespace(path=track.path, artist=track.artist, title=track.title, genre=genre,
                           added=getattr(track, "added", None))


def select_examples(tracks: Iterable["LibraryTrack"]) -> ExampleChoice:
    """Klassen = Genres mit mindestens MIN_PER_GENRE Tracks; je Klasse hoechstens MAX_PER_GENRE, neueste zuerst."""
    spellings: dict[str, Counter] = {}
    members: dict[str, list] = {}
    usable: dict[str, bool] = {}
    for track in tracks:
        genre = (getattr(track, "genre", "") or "").strip()
        if genre not in usable:
            usable[genre] = _usable_genre(genre)
        if not usable[genre]:
            continue
        key = genre_key(genre)
        spellings.setdefault(key, Counter())[genre] += 1
        members.setdefault(key, []).append(track)
    canonical = {key: counts.most_common(1)[0][0] for key, counts in spellings.items()}
    sizes = {key: len(items) for key, items in members.items()}
    classes = sorted((k for k, n in sizes.items() if n >= MIN_PER_GENRE), key=lambda k: (-sizes[k], canonical[k]))
    too_few = tuple((canonical[k], sizes[k])
                    for k in sorted((k for k, n in sizes.items() if n < MIN_PER_GENRE),
                                    key=lambda k: (-sizes[k], canonical[k])))
    chosen = []
    for key in classes:
        newest = sorted(members[key], key=lambda t: (getattr(t, "added", None) is None,
                                                     -(getattr(t, "added", None) or 0.0)))
        chosen += [_with_genre(t, canonical[key]) for t in newest[:MAX_PER_GENRE]]
    return ExampleChoice(tracks=tuple(chosen), per_genre={canonical[k]: sizes[k] for k in classes},
                         too_few=too_few, ready=len(classes) >= MIN_GENRES)


def write_examples(path: str | os.PathLike, library_dir: str, choice: ExampleChoice,
                   counts: Mapping | None) -> None:
    """Beispieldatei fuer den Bau (atomar). counts: Artist-Zaehlung der Library, der Bau legt sie zum Modell."""
    doc = {
        "format": EXAMPLES_FORMAT, "library_dir": library_dir, "min_per_genre": MIN_PER_GENRE,
        "per_genre": dict(choice.per_genre), "too_few": [[g, n] for g, n in choice.too_few],
        "tracks": [{"path": str(t.path), "artist": t.artist or "", "title": t.title or "", "genre": t.genre,
                    "added": getattr(t, "added", None)} for t in choice.tracks],
        "library_counts": dict(counts) if counts is not None else None,
    }
    target = os.fspath(path)
    folder = os.path.dirname(os.path.abspath(target))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="examples.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace", newline="\n") as fh:
            json.dump(doc, fh, ensure_ascii=False)  # Surrogat im Pfad -> gueltige \udXXX-Folge
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# --------------------------------------------------------------------------- Prozesse


def child_command(*args: str) -> list[str]:
    from musicautomate.core.autocue_bridge import child_python

    python = child_python()
    if python is None:
        raise OSError(_tr("Kein Python-Interpreter für das Klang-Modell gefunden"))
    return [python, "-m", MODULE, *args]


def child_environment() -> dict[str, str]:
    """Umgebung der App plus Paketordner auf PYTHONPATH und UTF-8 fuer Pfade mit Umlauten."""
    env = dict(os.environ)
    parts = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p and p != REPO_ROOT]
    env["PYTHONPATH"] = os.pathsep.join([REPO_ROOT, *parts])
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def missing_packages() -> tuple[str, ...]:
    """Pakete des Kindprozesses, die im Python der App fehlen (gesucht, nicht importiert)."""
    importlib.invalidate_caches()
    missing = []
    for name in PACKAGES:
        try:
            found = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            found = None
        if found is None:
            missing.append(name)
    return tuple(missing)


def unavailable_reason(cfg: Any, store: Store | None = None, *,
                       installing: bool | Callable[[], bool] = False) -> str | None:
    """Warum ein Genre-Lauf das Klang-Modell nicht nutzt, sonst None.

    "aus" (Einstellung), "installation" (installing meldet eine laufende Installation), "pakete",
    "kein_modell", "bau" (ein Bau belegt Karte und Ablage). Blockiert kurz (Dateizugriffe).
    """
    getter = getattr(cfg, "get", None)
    if not callable(getter) or not getter("genre_sound_enabled", False):
        return "aus"
    if installing() if callable(installing) else installing:
        return "installation"
    if missing_packages():
        return "pakete"
    store = store or default_store()
    if store.active_version() is None:
        return "kein_modell"
    if store.building():
        return "bau"
    return None


def _device_failure(detail: str) -> dict:
    return {"device": None, "problem": "fehler", "detail": detail, "torch": None, "cuda_build": None, "gpu": None}


def _run_device(cmd: list[str]) -> Any:
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=DEVICE_TIMEOUT_S, creationflags=_NO_WINDOW, check=False,
                          cwd=REPO_ROOT, env=child_environment())


def device_info(*, runner: Callable[[list[str]], Any] | None = None) -> dict:
    """Ergebnis von `genre_sound device` (Felder wie autocue_setup.device_info liest). Blockiert bis 3 min."""
    try:
        done = (runner or _run_device)(child_command("device"))
    except subprocess.TimeoutExpired:
        return _device_failure(_tr("Geräteprüfung ohne Antwort (Zeitlimit)"))
    except OSError as exc:
        return _device_failure(_tr("Geräteprüfung startet nicht: {reason}").format(reason=type(exc).__name__))
    for line in reversed((getattr(done, "stdout", "") or "").splitlines()):
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict) and "device" in doc:
            return doc
    return _device_failure(_tr("Geräteprüfung ohne Ergebnis (Code {code})").format(
        code=getattr(done, "returncode", None)))


def _creation_flags(*, breakaway: bool) -> int:
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS
    return flags | CREATE_BREAKAWAY_FROM_JOB if breakaway else flags


def start_build(store: Store, examples_path: str | os.PathLike, *, device: str = "auto",
                requested_at: float | None = None, popen: Callable[..., Any] | None = None) -> None:
    """Bau abgekoppelt starten: laeuft weiter, wenn Fenster oder App zugehen. OSError bei Fehlstart.

    requested_at: Zeit des Klicks (time.time()); eine Stopp-Datei ab dann gilt fuer diesen Bau.

    Ob er laeuft, zeigt danach nur store.status() (build.lock); ein zweiter Bau endet von selbst.
    """
    starter = popen or subprocess.Popen
    cmd = child_command("build", "--store", str(store.root), "--examples", os.fspath(examples_path),
                        "--device", device)
    if requested_at is not None:
        cmd += ["--requested-at", repr(float(requested_at))]
    store.root.mkdir(parents=True, exist_ok=True)
    with open(store.log_path, "ab") as out:
        options: dict[str, Any] = {"cwd": REPO_ROOT, "env": child_environment(), "stdin": subprocess.DEVNULL,
                                   "stdout": out, "stderr": subprocess.STDOUT, "close_fds": True}
        if not _IS_WINDOWS:
            starter(cmd, start_new_session=True, **options)
            return
        try:
            starter(cmd, creationflags=_creation_flags(breakaway=True), **options)
        except OSError:  # ein Job, der das Abkoppeln verbietet
            starter(cmd, creationflags=_creation_flags(breakaway=False), **options)


# --------------------------------------------------------------------------- Vorhersage


_EOF = object()


def _error_text(answer: Mapping) -> str:
    """Fehler-Code des Dienstes (serve.ERR_*) als Text; das technische detail bleibt unuebersetzt."""
    code, detail = answer.get("error"), answer.get("detail")
    text = {"nicht_lesbar": _tr("Datei nicht lesbar"), "anfrage": _tr("Anfrage ungültig")}.get(
        code, str(code or "?"))
    return f"{text}: {str(detail)[:200]}" if detail else text


class GenreSoundClient:
    """Vorhersagen ueber einen `serve`-Prozess, gestartet beim ersten predict, ein Prozess je Lauf.

    Stuerzt er ab oder ueberschreitet ein Zeitlimit, ist der Client tot (dead): kein neuer Versuch in
    diesem Lauf, eine Logzeile, der Lauf geht ohne Klang weiter. close() beendet den Prozessbaum.
    """

    def __init__(self, *, store: Store | None = None, log: Callable[[str], Any] | None = None,
                 popen: Callable[..., Any] | None = None, start_timeout_s: float = 180.0,
                 request_timeout_s: float = 180.0) -> None:
        self._store = store
        self._log = log or (lambda msg: None)
        self._popen = popen or subprocess.Popen
        self.start_timeout_s = start_timeout_s
        self.request_timeout_s = request_timeout_s
        self._proc: Any = None
        self._lines: queue.Queue = queue.Queue()
        self._reader: threading.Thread | None = None
        self._stderr: Any = None
        self._dead = False
        self._next_id = 0
        self.device: str | None = None
        self.version: str | None = None

    @property
    def dead(self) -> bool:
        return self._dead

    def _give_up(self, message: str) -> None:
        if not self._dead:
            self._log(message)
        self._dead = True
        self._terminate()

    # ---------------------------------------------------------------- Start

    def _start(self, cancel_check: Callable[[], bool] | None) -> bool:
        store = self._store or default_store()
        self._store = store
        try:
            cmd = child_command("serve", "--store", str(store.root))
            try:
                store.root.mkdir(parents=True, exist_ok=True)
                self._stderr = open(store.log_path, "ab")
            except OSError:
                self._stderr = None
            self._proc = self._popen(cmd, cwd=REPO_ROOT, env=child_environment(), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     stderr=self._stderr if self._stderr is not None else subprocess.DEVNULL,
                                     creationflags=_NO_WINDOW)
        except OSError as exc:
            self._give_up(_tr("Klang-Modell startet nicht ({reason}) – Lauf geht ohne Klang weiter").format(
                reason=type(exc).__name__))
            return False
        self._reader = threading.Thread(target=self._pump, args=(self._proc.stdout,), name="genre-sound-reader",
                                        daemon=True)
        self._reader.start()
        ready = self._wait(lambda doc: doc.get("ready") is True, self.start_timeout_s, cancel_check)
        if ready is None:
            return False
        self.device = ready.get("device") if isinstance(ready.get("device"), str) else None
        self.version = ready.get("version") if isinstance(ready.get("version"), str) else None
        return True

    def _pump(self, stream: Any) -> None:
        try:
            for raw in iter(stream.readline, b""):
                try:
                    doc = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    continue  # keine Protokollzeile
                if isinstance(doc, dict):
                    self._lines.put(doc)
        except (OSError, ValueError):
            pass
        finally:
            self._lines.put(_EOF)

    def _wait(self, wanted: Callable[[dict], bool], timeout_s: float,
              cancel_check: Callable[[], bool] | None) -> dict | None:
        deadline = time.monotonic() + timeout_s
        while True:
            if cancel_check is not None and cancel_check():
                self._dead = True  # Stopp: Prozess weg, in diesem Lauf kein neuer
                self._terminate()
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._give_up(_tr("Klang-Modell antwortet nicht (Zeitlimit {n} s) – Rest des Laufs ohne Klang")
                              .format(n=int(timeout_s)))
                return None
            try:
                item = self._lines.get(timeout=min(POLL_S, remaining))
            except queue.Empty:
                continue
            if item is _EOF:
                code = self._proc.poll() if self._proc is not None else None
                if code is None and self._proc is not None:
                    try:
                        code = self._proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        code = None
                self._give_up(_tr("Klang-Modell beendet (Code {code}) – Rest des Laufs ohne Klang").format(code=code))
                return None
            if wanted(item):
                return item

    # ---------------------------------------------------------------- Anfragen

    def predict(self, path: str, cancel_check: Callable[[], bool] | None = None) -> dict[str, float] | None:
        """Genre -> Wahrscheinlichkeit; None bei Fehler, Stopp oder totem Prozess. Blockiert."""
        if self._dead:
            return None
        if self._proc is None and not self._start(cancel_check):
            return None
        self._next_id += 1
        rid = self._next_id
        try:
            # backslashreplace: ein einsamer Surrogat im Pfad wird zur gueltigen JSON-Escape-Folge statt zum Absturz
            line = json.dumps({"id": rid, "path": path}, ensure_ascii=False) + "\n"
            self._proc.stdin.write(line.encode("utf-8", "backslashreplace"))
            self._proc.stdin.flush()
        except (OSError, ValueError):
            self._wait(lambda doc: False, 2.0, None)  # holt den Exit-Code fuer die Logzeile
            if not self._dead:
                self._give_up(_tr("Klang-Modell beendet – Rest des Laufs ohne Klang"))
            return None
        answer = self._wait(lambda doc: doc.get("id") == rid, self.request_timeout_s, cancel_check)
        if answer is None:
            return None
        probs = answer.get("probs")
        if not isinstance(probs, dict):
            self._log(_tr("Klang-Modell: {name} nicht auswertbar ({reason})").format(
                name=os.path.basename(path), reason=_error_text(answer)))
            return None
        out: dict[str, float] = {}
        for genre, value in probs.items():
            if (isinstance(genre, str) and isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value)):
                out[genre] = float(value)
        return out

    # ---------------------------------------------------------------- Ende

    def _terminate(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except (OSError, ValueError):
                pass
            if proc.poll() is None:
                from musicautomate.core.autocue_bridge import kill_tree

                kill_tree(proc)
        self._finish_io(proc)

    def _finish_io(self, proc: Any) -> None:
        if self._reader is not None and self._reader is not threading.current_thread():
            self._reader.join(timeout=2.0)
        self._reader = None
        if proc is not None and getattr(proc, "stdout", None):
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        if self._stderr is not None:
            try:
                self._stderr.close()
            except OSError:
                pass
            self._stderr = None

    def close(self) -> None:
        """stdin schliessen (serve endet am Ende der Eingabe); wer nicht geht, wird samt Kindern beendet."""
        proc, self._proc = self._proc, None
        if proc is None:
            self._finish_io(None)
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=CLOSE_GRACE_S)
        except subprocess.TimeoutExpired:
            from musicautomate.core.autocue_bridge import kill_tree

            kill_tree(proc)
        self._finish_io(proc)

    def __enter__(self) -> "GenreSoundClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
