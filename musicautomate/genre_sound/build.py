"""Bau des Klang-Modells: Grundmodell -> Merkmale -> Pruefung -> Training -> Speichern.

Laeuft als abgekoppelter Kindprozess (core.genre_sound_client.start_build) und haelt build.lock,
solange er lebt; ein zweiter Bau endet sofort (EXIT_BUSY), ohne status.json anzufassen. Den
Fortschritt schreibt er nach status.json, seine Ausgaben gehen nach build.log. Die Stopp-Datei
beendet ihn nach dem laufenden Track; fertige Merkmale bleiben, ein neuer Bau rechnet nur Neues.
Waehrend des Baus schlaeft der Rechner nicht ein (SetThreadExecutionState).
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sys
import time
import traceback
from collections.abc import Callable
from datetime import datetime
from typing import Any

import numpy as np

from musicautomate.genre_sound import (CENTERS, EXAMPLES_FORMAT, LAYERS, MODEL_LICENSE, MODEL_REPO,
                                       MODEL_REVISION, features, head, maest)
from musicautomate.genre_sound import device as device_mod
from musicautomate.genre_sound.store import (COUNTS_FILE, DONE, FAILED, HEAD_FILE, META_FILE, PHASES, RUNNING,
                                             STOPPED, BuildLock, LockBusy, StatusWriter, Store, now_text,
                                             write_json_atomic)

EXIT_OK, EXIT_FAILED, EXIT_STOPPED, EXIT_BUSY = 0, 1, 2, 3
FORCED_CPU = "erzwungen"
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
STOP_SLACK_S = 2.0  # Aenderungszeiten sind je nach Platte grob (FAT: 2 s)
UNITS = {"modell": "bytes", "merkmale": "tracks", "pruefung": "teile", "training": "schritte",
         "speichern": "schritte"}


# Saetze fuer status.json "message": fest, damit die App sie per t() uebersetzen kann (EN in core/i18n.py).
MSG_DONE = "Modell fertig"
MSG_STOPPED = "Bau abgebrochen"
MSG_MEMORY = "Arbeitsspeicher reicht nicht"
MSG_DISK = "Kein Speicherplatz mehr frei"
MSG_TOO_FEW = "Zu wenige lesbare Beispiele: mindestens zwei Genres nötig"
MSG_EXAMPLES_UNREADABLE = "Beispieldatei nicht lesbar"
MSG_EXAMPLES_FORMAT = "Beispieldatei hat ein unbekanntes Format"
MSG_CARD_BUSY = "Der Grafikspeicher ist gerade belegt"
MSG_CARD_UNUSABLE = "Die Grafikkarte ist nicht nutzbar"
MSG_CARD_MODEL = "Der Grafikspeicher reicht für das Grundmodell nicht"
MSG_CARD_FULL = "Der Grafikspeicher ist voll – der Bau lässt sich fortsetzen, sobald er frei ist"

_LOG = logging.getLogger("musicautomate.genre_sound")


class BuildFailed(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class Stopped(Exception):
    pass


def run(store: Store, examples_path: str | os.PathLike, *, device: str = "auto",
        readers: int = features.READERS,
        embedder_factory: Callable[[str], Any] | None = None,
        ensure_model: Callable[..., Any] | None = None,
        probe: Callable[[], dict] | None = None, requested_at: float | None = None) -> int:
    lock = BuildLock(store.lock_path)
    try:
        lock.acquire()
    except LockBusy:
        _LOG.info("Es läuft schon ein Bau – dieser endet sofort")
        return EXIT_BUSY
    try:
        return _Build(store, examples_path, device=device, readers=readers,
                      embedder_factory=embedder_factory, ensure_model=ensure_model, probe=probe,
                      requested_at=requested_at).execute()
    finally:
        lock.release()


class _Build:
    def __init__(self, store: Store, examples_path: str | os.PathLike, *, device: str, readers: int,
                 embedder_factory: Callable[[str], Any] | None, ensure_model: Callable[..., Any] | None,
                 probe: Callable[[], dict] | None, requested_at: float | None = None) -> None:
        self.store = store
        self.examples_path = examples_path
        self.requested = device
        self.readers = readers
        self.embedder_factory = embedder_factory or (lambda dev: maest.MaestEmbedder.load(store.maest_dir, dev))
        self.ensure_model = ensure_model or self._download
        self.probe = probe or device_mod.probe
        self.started = time.time()
        self.requested_at = requested_at
        self.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.device: str | None = None
        self.device_problem: str | None = None
        self.metrics: dict | None = None
        self.writer: StatusWriter | None = None

    # ---------------------------------------------------------------- Rahmen

    def execute(self) -> int:
        self._drop_stale_stop()
        self.writer = StatusWriter({
            "state": RUNNING, "run": self.run_id, "pid": os.getpid(), "started_at": now_text(),
            "phase": None, "phase_n": None, "phase_total": len(PHASES), "unit": None, "done": None, "total": None,
            "phase_started_at": None, "eta_s": None, "device": None, "device_problem": None,
            "last": self.store.previous_last(),
        }, path=self.store.status_path)
        self.writer.update(force=True)
        _keep_awake(True)
        _LOG.info(f"Bau {self.run_id} beginnt")
        try:
            version = self._work()
        except (Stopped, maest.DownloadStopped):
            return self._end(STOPPED, None, MSG_STOPPED, EXIT_STOPPED)
        except BuildFailed as exc:
            return self._end(FAILED, exc.reason, str(exc), EXIT_FAILED)
        except maest.DownloadError as exc:
            return self._end(FAILED, exc.reason, str(exc), EXIT_FAILED)
        except MemoryError:
            return self._end(FAILED, "fehler", MSG_MEMORY, EXIT_FAILED)
        except OSError as exc:
            traceback.print_exc()
            if _disk_full(exc):
                return self._end(FAILED, "kein_speicherplatz", MSG_DISK, EXIT_FAILED)
            return self._end(FAILED, "fehler", device_mod.one_line(exc), EXIT_FAILED)
        except Exception as exc:  # noqa: BLE001 - der Ausgang muss in status.json stehen
            traceback.print_exc()
            if device_mod.card_out_of_memory(exc):
                return self._end(FAILED, "karte_voll", MSG_CARD_FULL, EXIT_FAILED)
            return self._end(FAILED, "fehler", device_mod.one_line(exc), EXIT_FAILED)
        finally:
            _keep_awake(False)
            try:
                self.store.stop_path.unlink()
            except OSError:
                pass
        return self._end(DONE, None, MSG_DONE, EXIT_OK, version=version)

    def _end(self, result: str, reason: str | None, message: str, code: int, *, version: str | None = None) -> int:
        last = {"run": self.run_id, "finished_at": now_text(), "result": result, "reason": reason,
                "message": message, "version": version, "activated": False, "device": self.device,
                "device_problem": self.device_problem, "duration_s": round(time.time() - self.started, 1),
                "metrics": self.metrics}
        _LOG.info(f"Bau {self.run_id} endet: {result}" + (f" ({reason}: {message})" if reason else ""))
        self.writer.finish({"state": "beendet", "eta_s": None, "last": last})
        return code

    def _drop_stale_stop(self) -> None:
        # Eine Stopp-Datei von vor dem Klick auf "bauen" gehoert zu keinem lebenden Bau. Gemessen am Klick,
        # nicht am Start dieses Prozesses: ein Abbrechen waehrend des Anlaufs muss gelten.
        if self.requested_at is not None:
            limit = self.requested_at - STOP_SLACK_S
        else:
            limit = self.started
        try:
            if self.store.stop_path.stat().st_mtime < limit:
                self.store.stop_path.unlink()
        except OSError:
            pass

    def _check_stop(self) -> None:
        if self.store.stop_path.exists():
            raise Stopped()

    def _phase(self, phase: str, total: int | None) -> None:
        self.phase_started = time.monotonic()
        self.writer.update(force=True, phase=phase, phase_n=PHASES.index(phase) + 1, unit=UNITS[phase], done=0,
                           total=total, phase_started_at=now_text(), eta_s=None)

    # ---------------------------------------------------------------- Arbeit

    def _work(self) -> str:
        examples = self._read_examples()
        self._decide_device()
        self.writer.update(force=True, device=self.device, device_problem=self.device_problem)

        self._phase("modell", None)
        self.ensure_model(self.store, should_stop=self.store.stop_path.exists,
                          on_progress=lambda done, total: self.writer.update(done=int(done), total=int(total)))
        self._check_stop()
        embedder = self._load_embedder()

        tracks = examples["tracks"]
        self._phase("merkmale", len(tracks))
        X, labels, groups, unreadable = self._features(tracks, embedder)
        close = getattr(embedder, "close", None)
        if close:
            close()
        del embedder

        min_per = int(examples.get("min_per_genre") or 1)
        counts: dict[str, int] = {}
        for g in labels:
            counts[g] = counts.get(g, 0) + 1
        classes = sorted(g for g, n in counts.items() if n >= min_per)
        too_few = [list(x) for x in examples.get("too_few") or []]
        too_few += [[g, n] for g, n in sorted(counts.items()) if n < min_per]
        if len(classes) < 2:
            self.metrics = {"tracks": len(labels), "unreadable": unreadable, "too_few": too_few}
            raise BuildFailed("zu_wenig_beispiele", MSG_TOO_FEW)
        keep = [i for i, g in enumerate(labels) if g in classes]
        index = {g: i for i, g in enumerate(classes)}
        Xk = np.stack([X[i] for i in keep])
        y = np.array([index[labels[i]] for i in keep])
        gk = [groups[i] for i in keep]
        per_genre = examples.get("per_genre") or {}
        natural = np.array([float(per_genre.get(g) or counts[g]) for g in classes])

        self._phase("pruefung", head.FOLDS)

        def fold_done(n: int) -> None:
            self.writer.update(done=n)
            self._check_stop()

        cv = head.cross_validate(Xk, y, gk, len(classes), natural=natural, device=self.device, on_fold=fold_done)
        self.metrics = {
            "tracks": len(keep), "unreadable": unreadable, "top1": round(cv["top1"], 4), "top3": round(cv["top3"], 4),
            "baseline_top1": round(cv["baseline_top1"], 4), "baseline_genre": classes[cv["baseline_class"]],
            "genres": [{"genre": g, "tracks": pc["tracks"], "top1": round(pc["top1"], 4), "top3": round(pc["top3"], 4)}
                       for g, pc in zip(classes, cv["per_class"])],
            "too_few": too_few,
        }
        _LOG.info(f"Prüfung: trifft genau {cv['top1']:.1%}, unter den ersten drei {cv['top3']:.1%}, "
            f"immer {classes[cv['baseline_class']]} {cv['baseline_top1']:.1%}")

        self._phase("training", 1)
        model, used = head.fit_with_fallback(Xk, y, len(classes), device=self.device)
        self.writer.update(done=1)

        self._phase("speichern", 1)
        version = self._save(model, classes, examples, used)
        self.writer.update(force=True, done=1)
        return version

    def _read_examples(self) -> dict:
        try:
            with open(self.examples_path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            _LOG.warning(f"Beispieldatei {self.examples_path}: {type(exc).__name__}")
            raise BuildFailed("fehler", MSG_EXAMPLES_UNREADABLE) from None
        if not isinstance(doc, dict) or doc.get("format") != EXAMPLES_FORMAT or not isinstance(doc.get("tracks"), list):
            raise BuildFailed("fehler", MSG_EXAMPLES_FORMAT)
        return doc

    def _decide_device(self) -> None:
        if self.requested == "cpu":
            self.device, self.device_problem = "cpu", FORCED_CPU
            return
        found = self.probe()
        if found.get("device") == "cuda":
            self.device, self.device_problem = "cuda", None
            return
        problem = found.get("problem")
        self.device_problem = problem
        if problem == device_mod.CARD_FULL:
            self.device = "cuda"
            raise BuildFailed("karte_voll", MSG_CARD_BUSY)
        if self.requested == "cuda" or found.get("device") is None:
            _LOG.warning(f"Gerät: {problem} {found.get('detail') or ''}")
            raise BuildFailed("fehler", MSG_CARD_UNUSABLE)
        self.device = "cpu"

    def _download(self, store: Store, *, should_stop: Callable[[], bool], on_progress: Callable[[int, int], Any]) -> None:
        maest.download(store.maest_dir, should_stop=should_stop, on_progress=on_progress)

    def _load_embedder(self) -> Any:
        try:
            return self.embedder_factory(self.device)
        except RuntimeError as exc:
            if device_mod.card_out_of_memory(exc):
                raise BuildFailed("karte_voll", MSG_CARD_MODEL) from None
            raise

    def _features(self, tracks: list, embedder: Any) -> tuple[list, list, list, int]:
        cache = features.FeatureCache(self.store.features_dir)
        X, labels, groups = [], [], []
        todo: list[tuple[int, str]] = []
        keys: dict[int, str | None] = {}
        done = unreadable = 0
        for i, t in enumerate(tracks):
            path = str(t.get("path") or "")
            key = features.feature_key(path) if path else None
            keys[i] = key
            data = cache.get(key)
            if data is not None:
                X.append(data)
                labels.append(str(t.get("genre")))
                groups.append(head.group_key(str(t.get("artist") or ""), str(t.get("title") or "")))
                done += 1
            else:
                todo.append((i, path))
        self.writer.update(done=done)
        _LOG.info(f"Merkmale: {done} vorhanden, {len(todo)} zu rechnen")
        computed = 0
        first_at: float | None = None
        reader = features.read_ahead(todo, readers=self.readers, should_stop=self.store.stop_path.exists)
        try:
            for index, windows, problem in reader:
                t = tracks[index]
                if windows is None:
                    unreadable += 1
                    _LOG.warning(f"nicht lesbar ({problem}): {t.get('path')}")
                else:
                    try:
                        data = features.compute(windows, embedder)
                    except RuntimeError as exc:
                        if device_mod.card_out_of_memory(exc):
                            raise BuildFailed("karte_voll", MSG_CARD_FULL) from None
                        raise
                    key = keys[index] or features.feature_key(str(t.get("path")))
                    if key:
                        cache.put(key, data)
                    X.append(data)
                    labels.append(str(t.get("genre")))
                    groups.append(head.group_key(str(t.get("artist") or ""), str(t.get("title") or "")))
                done += 1
                computed += 1
                now = time.monotonic()
                if first_at is None:
                    first_at = now
                    eta = None
                else:  # Restzeit nur aus dem laufenden Schritt, ohne den Anlauf des ersten Tracks
                    eta = int((now - first_at) / (computed - 1) * (len(todo) - computed)) if computed > 1 else None
                self.writer.update(done=done, eta_s=eta)
                self._check_stop()
        finally:
            reader.close()
        self._check_stop()
        self.writer.update(force=True, done=done, eta_s=0)
        _LOG.info(f"Merkmale fertig: {len(X)} lesbar, {unreadable} nicht lesbar")
        return X, labels, groups, unreadable

    def _save(self, model: head.Head, classes: list[str], examples: dict, used: str) -> str:
        stamp = datetime.now()
        while True:
            version = f"v-{stamp:%Y%m%d-%H%M%S}"
            if not (self.store.models_dir / version).exists():
                break
            stamp = datetime.fromtimestamp(stamp.timestamp() + 1)
        final = self.store.models_dir / version
        stage = self.store.models_dir / f".{version}.neu"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
        try:
            model.save(stage / HEAD_FILE)
            meta = {
                "version": version, "created": now_text(), "classes": classes, "metrics": self.metrics,
                "device": self.device, "head_device": used, "maest_repo": MODEL_REPO, "maest_revision": MODEL_REVISION,
                "maest_license": MODEL_LICENSE, "layers": list(LAYERS), "windows": list(CENTERS), "l2": head.L2,
                "library_dir": examples.get("library_dir"), "examples": len(examples.get("tracks") or []),
                "per_genre": {g: (examples.get("per_genre") or {}).get(g) for g in classes},
            }
            write_json_atomic(stage / META_FILE, meta)
            counts = examples.get("library_counts")
            if isinstance(counts, dict):
                write_json_atomic(stage / COUNTS_FILE, counts)
            os.replace(stage, final)
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
        _LOG.info(f"Modell {version} gespeichert ({len(classes)} Genres)")
        return version


def _disk_full(exc: OSError) -> bool:
    return exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112)


def _keep_awake(on: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except (AttributeError, OSError):
        return False
