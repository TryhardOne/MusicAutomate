"""Klang-Modell einrichten: Qt-freie Regeln fuer den Assistenten, mit dem
jeder Nutzer aus SEINER Library ein Klang-Modell fuer die Genre-Vorschlaege
baut (15.12.2026).

Gleicher Aufbau wie core/autocue_setup.py, dessen Bausteine hier
mitbenutzt werden (Karten, torch_plan, zweistufige Installation, Pflichtsatz):
nur Paketliste, Mindest-Python und die Texte sind eigene. Texte laufen lazy
ueber autocue_bridge._tr. Library-Zaehlung (core/library_genres) und
Beispielauswahl (core/genre_sound_client) kommen erst beim Aufruf dazu —
torch und Co. nie (die laufen nur im Kindprozess musicautomate.genre_sound).

Nichts hier laeuft im GUI-Thread, was Dateien der Library liest:
check_library und check_environment ruft der Dialog im Pool.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from musicautomate.core import autocue_setup as rules
from musicautomate.core.autocue_bridge import _tr

# Pakete des Klang-Prozesses (musicautomate/genre_sound); Mindest-Python wie
# die App. Werden nur ueber diesen Assistenten installiert, nie ueber die
# Bootstrap-Allowlist.
MIN_PYTHON = (3, 11)
REQUIREMENTS = ("numpy>=2.0", "soundfile>=0.12", "torch>=2.5", "transformers>=5.0", "mutagen>=1.47")

# Messwerte: Einstiegs-Grafikkarte (NVIDIA, 4 GB):
# Merkmale eines Tracks (drei 30-s-Fenster durch MAEST) ohne das Lesen der
# Datei; Grafikspeicher waehrend der Merkmals-Berechnung.
SEC_PER_TRACK_GPU = 0.15
SEC_PER_TRACK_CPU = 5.5
GPU_MEMORY_GB = 0.6
MAEST_MB = 347
# Ganzer Bau mit derselben Grafikkarte (gerundet): fast alles davon ist Lesen; langsamer Speicher verlaengert es.
MEASURED_TRACKS = 1500
MEASURED_MINUTES = 30

# Einstiege (MainWindow.open_genre_setup, Signal genre_setup_requested)
STEP_LIBRARY = "library"
STEP_BUILD = "build"
STEP_RESULT = "result"

# Fremde torch-Nutzer fuer die Installationssperre des AutoCueService
# (AutoCueService.set_install_guard).
GUARD_BUILD = "genre_bau"
GUARD_RUN = "genre_lauf"
GUARD_DEVICE = "genre_geraet"

# Warum ein Klang-Bau bzw. Klang-Prozess JETZT nicht startet.
REFUSE_AUTOCUE = "autocue_baut"
REFUSE_INSTALL = "installation"
REFUSE_IN_USE = GUARD_RUN
REFUSE_RUNNING = "laeuft_schon"
REFUSE_DEVICE = "geraet"
REFUSE_STOPPED = "beendet"
# Ein Genre-Lauf darf den Klang-Prozess nicht starten (sound_blocker).
BLOCK_BUILD = "bau"


def _dec(value: float) -> str:
    from musicautomate.core.i18n import get_language
    text = f"{value:g}"
    return text if get_language() == "en" else text.replace(".", ",")


# --------------------------------------------------------------------------- Voraussetzungen


def check_environment(cfg: Any = None, **kw) -> rules.Environment:
    """Python, Pakete, Grafikkarte fuer den Klang-Prozess (ohne torch zu
    importieren). Schritt 2 liest nur und braucht keine Pakete
    (start_packages leer)."""
    return rules.check_environment(cfg or {}, requirements=REQUIREMENTS, min_python=MIN_PYTHON,
                                   start_packages=(), **kw)


def install_specs(env: rules.Environment, plan: rules.TorchPlan) -> list[str]:
    return rules.install_specs(env, plan, REQUIREMENTS)


def install_failure_text(result: rules.InstallResult) -> str:
    return rules.install_failure_text(result, min_python=MIN_PYTHON)


def _minimum() -> str:
    return "{}.{}".format(*MIN_PYTHON)


def python_text(env: rules.Environment) -> str:
    version = ".".join(str(v) for v in env.python[:3])
    if env.python_ok:
        return _tr("Python {version}").format(version=version)
    return _tr("Python {version} – das Klang-Modell braucht Python {minimum} oder neuer.").format(
        version=version, minimum=_minimum())


def device_text(env: rules.Environment | None, info: rules.DeviceInfo | None, *, checked: bool) -> str:
    if env is not None and not env.python_ok:
        return _tr("nicht prüfbar – das Klang-Modell braucht Python {minimum} oder neuer").format(
            minimum=_minimum())
    return rules.device_text(env, info, checked=checked)


def intro_text() -> str:
    return _tr("Das Klang-Modell lernt aus den Genres DEINER Library, wie deine Genres klingen. Bei Tracks, "
               "bei denen sich Beatport, Spotify und deine Library nicht einig sind, ordnet es die "
               "Genre-Vorschläge – selbst gesetzt wird dadurch nie ein Genre. Der Bau läuft im Hintergrund "
               "weiter, auch wenn dieses Fenster oder die App zu ist.")


def gpu_sentence() -> str:
    """Pflichtsatz, woertlich und immer sichtbar in Schritt 1."""
    return rules.gpu_sentence()


def cpu_consent_text() -> str:
    return rules.cpu_consent_text()


def gpu_reason() -> str:
    return _tr("Der Bau hört sich jeden Track an (drei Ausschnitte zu 30 s) und rechnet dafür ein großes "
               "Grundmodell. Gemessen auf einer Einstiegs-Laptop-Grafikkarte von NVIDIA mit 4 GB: rund {gpu} s je "
               "Track mit der Grafikkarte, rund {cpu} s nur mit dem Prozessor – dazu kommt jeweils das Lesen "
               "der Datei. Eine kleine Karte reicht: der Bau belegt rund {mem} GB Grafikspeicher. Gemeint ist "
               "eine NVIDIA-Karte – andere Grafikkarten kann der Bau nicht nutzen.").format(
        gpu=_dec(SEC_PER_TRACK_GPU), cpu=_dec(SEC_PER_TRACK_CPU), mem=_dec(GPU_MEMORY_GB))


def no_restart_text() -> str:
    return _tr("Kein Neustart der App nötig: das Klang-Modell läuft jedes Mal in einem eigenen Prozess.")


def sound_busy_text() -> str:
    """Hinweis beider Einrichtungsdialoge: ein Klang-Prozess nutzt torch."""
    return _tr("Während das Klang-Modell der Genre-Erkennung rechnet (Bau, Geräteprüfung oder Genre-Lauf), "
               "wird nichts installiert – danach erneut versuchen.")


# --------------------------------------------------------------------------- Library pruefen


class CheckCancelled(Exception):
    """Die Library-Pruefung wurde abgebrochen (Fenster zu)."""


def _pairs(value: Any) -> list[tuple[str, int]]:
    """Genre -> Zahl aus einer Zuordnung oder einer Liste von Paaren."""
    items = value.items() if isinstance(value, Mapping) else (value or ())
    found = []
    for item in items:
        try:
            name, count = item
        except (TypeError, ValueError):
            continue
        if isinstance(name, str) and isinstance(count, int) and not isinstance(count, bool):
            found.append((name, count))
    return found


@dataclass(frozen=True)
class LibraryCheck:
    """Ergebnis von Schritt 2. source "serato" | "tags"; tracks: Tracks mit
    Genre; choice: genre_sound_client.ExampleChoice; counts: Artist-Zaehlung
    (ArtistGenres.to_counts) fuer den Bau."""

    library_dir: str
    source: str
    tracks: int
    choice: Any
    counts: Mapping = field(default_factory=dict)
    min_per_genre: int = 8
    min_genres: int = 2
    max_per_genre: int = 100

    @property
    def per_genre(self) -> list[tuple[str, int]]:
        return _pairs(getattr(self.choice, "per_genre", None))

    @property
    def too_few(self) -> list[tuple[str, int]]:
        return _pairs(getattr(self.choice, "too_few", None))

    @property
    def examples(self) -> int:
        return len(getattr(self.choice, "tracks", None) or ())

    @property
    def ready(self) -> bool:
        return bool(getattr(self.choice, "ready", False))


def _library_module():
    from musicautomate.core import library_genres
    return library_genres


def _client_module():
    from musicautomate.core import genre_sound_client
    return genre_sound_client


def check_library(library_dir: str, *, on_progress: Callable | None = None,
                  cancel_check: Callable[[], bool] | None = None) -> LibraryCheck:
    """Genres der Library zaehlen (nur lesend; im Pool): die Serato-Datenbank,
    sonst die Tags der Dateien. Wirft CheckCancelled nach einem Abbruch."""
    lib, client = _library_module(), _client_module()
    tracks: list = []
    source = ""
    database = lib.serato_database(library_dir)
    if database is not None:
        tracks = list(lib.read_serato(database, library_dir))
        source = "serato"
    if not tracks:
        tracks = list(lib.read_tags(library_dir, on_progress=on_progress, cancel_check=cancel_check))
        source = "tags"
    if cancel_check is not None and cancel_check():
        raise CheckCancelled()
    with_genre = [tr for tr in tracks if str(getattr(tr, "genre", "") or "").strip()]
    counts = lib.ArtistGenres.from_tracks(tracks).to_counts()
    choice = client.select_examples(tracks)
    return LibraryCheck(library_dir=library_dir, source=source, tracks=len(with_genre), choice=choice,
                        counts=counts, min_per_genre=getattr(client, "MIN_PER_GENRE", 8),
                        min_genres=getattr(client, "MIN_GENRES", 2),
                        max_per_genre=getattr(client, "MAX_PER_GENRE", 100))


def library_lines(check: LibraryCheck) -> list[str]:
    if check.source == "serato":
        lines = [_tr("Genres aus der Serato-Datenbank: {n} Tracks mit Genre").format(n=check.tracks)]
    else:
        lines = [_tr("Genres aus den Tags der Dateien: {n} Tracks mit Genre").format(n=check.tracks)]
    if check.per_genre:
        lines.append(_tr("Genres mit genug Tracks (für den Bau höchstens {max} je Genre, die neuesten zuerst):").format(
            max=check.max_per_genre))
        lines.extend(_tr("{genre}: {n} Tracks").format(genre=genre, n=n) for genre, n in check.per_genre)
    if check.too_few:
        lines.append(_tr("Zu wenige Tracks (mindestens {min}), nicht gelernt: {list}").format(
            min=check.min_per_genre, list=", ".join(f"{genre} {n}" for genre, n in check.too_few)))
    return lines


def verdict_text(check: LibraryCheck) -> str:
    if check.ready:
        return _tr("Die Library ist bereit: {n} Tracks in {k} Genres.").format(
            n=check.examples, k=len(check.per_genre))
    return _tr("Zu wenige Genres: {n} mit mindestens {min} Tracks, nötig sind mindestens {genres}. Gib mehr "
               "Tracks ein Genre (in Serato oder im Modul Genre) und prüfe erneut.").format(
        n=len(check.per_genre), min=check.min_per_genre, genres=check.min_genres)


def build_text(check: LibraryCheck) -> str:
    return _tr("Gebaut wird aus {n} Tracks in {k} Genres (höchstens {max} je Genre, die neuesten zuerst).").format(
        n=check.examples, k=len(check.per_genre), max=check.max_per_genre)


# --------------------------------------------------------------------------- Bau


def download_text() -> str:
    return _tr("Beim ersten Bau wird das Grundmodell MAEST geladen ({mb} MB von Hugging Face, einmalig). MAEST "
               "stammt von der Music Technology Group der Universitat Pompeu Fabra (Barcelona) und steht unter "
               "der Lizenz CC BY-NC-SA 4.0: Nutzung nur nicht kommerziell. Das gebaute Modell und die Merkmale "
               "bleiben auf diesem Rechner.").format(mb=MAEST_MB)


def _time(seconds: float) -> str:
    if seconds < 60:
        return _tr("unter einer Minute")
    return _tr("rund {time}").format(time=rules._duration(round(seconds / 60) * 60))


def estimate_text(n: int, info: rules.DeviceInfo | None) -> str:
    """Rechenzeit als Messwert-Rechnung je Track (kein Versprechen: das Lesen
    der Dateien kommt dazu und haengt am Laufwerk)."""
    gpu, cpu = _time(n * SEC_PER_TRACK_GPU), _time(n * SEC_PER_TRACK_CPU)
    if info is not None and info.device == rules.DEVICE_CUDA:
        text = _tr("Rechenzeit für {n} Tracks: {time} mit Grafikkarte (gemessen rund {per} s je Track auf einer "
                   "Einstiegs-Laptop-Grafikkarte).").format(n=n, time=gpu, per=_dec(SEC_PER_TRACK_GPU))
    elif info is not None and info.device == rules.DEVICE_CPU:
        text = _tr("Rechenzeit für {n} Tracks: {time} ohne Grafikkarte (gemessen rund {per} s je Track auf dem "
                   "Prozessor eines Laptops).").format(n=n, time=cpu, per=_dec(SEC_PER_TRACK_CPU))
    else:
        text = _tr("Rechenzeit für {n} Tracks: {gpu} mit Grafikkarte oder {cpu} ohne (gemessen rund {g} s bzw. "
                   "{c} s je Track auf einem Laptop mit Einstiegs-Grafikkarte).").format(
            n=n, gpu=gpu, cpu=cpu, g=_dec(SEC_PER_TRACK_GPU), c=_dec(SEC_PER_TRACK_CPU))
    return text + " " + _tr("Dazu kommt das Lesen der Dateien, von einem Netzlaufwerk länger als das Rechnen "
                            "(gemessen: rund {tracks} Tracks von einem Netzlaufwerk mit Grafikkarte zusammen knapp "
                            "{min} min). Schon berechnete Tracks rechnet ein neuer Bau nicht noch einmal.").format(
        tracks=MEASURED_TRACKS, min=MEASURED_MINUTES)


def refusal_text(code: str | None) -> str:
    if code == REFUSE_AUTOCUE:
        return _tr("Auto-Cue baut gerade ein Modell – der Klang-Bau startet erst danach.")
    if code == REFUSE_INSTALL:
        return _tr("Während in einem Einrichtungsfenster etwas installiert wird, startet kein Bau – danach "
                   "erneut versuchen.")
    if code == REFUSE_IN_USE:
        return _tr("Während ein Genre-Lauf das Klang-Modell nutzt, startet kein Bau – danach erneut versuchen.")
    if code == REFUSE_RUNNING:
        return _tr("Es läuft schon ein Bau – sein Fortschritt wird angezeigt.")
    if code == REFUSE_DEVICE:
        return _tr("Während das Gerät geprüft wird, startet kein Bau – danach erneut versuchen.")
    if code == REFUSE_STOPPED:
        return _tr("Die App wird beendet – es startet kein neuer Bau.")
    return code or ""


def building(status: Mapping[str, Any] | None) -> bool:
    return isinstance(status, Mapping) and status.get("state") == "laeuft"


_PHASE_TEXTS = {
    "modell": "Grundmodell laden",
    "merkmale": "Merkmale berechnen",
    "pruefung": "Modell prüfen",
    "training": "Modell trainieren",
    "speichern": "Modell speichern",
}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def parse_time(value: Any) -> datetime | None:
    """started_at als ISO-Text oder Sekunden seit 1970."""
    number = _num(value)
    if number is not None:
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return rules._parse_time(value)


def progress_lines(status: Mapping[str, Any], *, now: datetime | None = None) -> list[str]:
    """Fortschritt eines laufenden Baus: Schritt n von m, done/total,
    Laufzeit, Restzeit (nur wenn geliefert), Geraet."""
    lines = []
    phase = status.get("phase")
    n, total_phases = _int(status.get("phase_n")), _int(status.get("phase_total"))
    if isinstance(phase, str) and phase and n and total_phases:
        name = _tr(_PHASE_TEXTS[phase]) if phase in _PHASE_TEXTS else phase
        text = _tr("Schritt {n} von {total}: {phase}").format(n=n, total=total_phases, phase=name)
        done, total = _int(status.get("done")), _int(status.get("total"))
        if done is not None and total:
            text += f" ({done}/{total})"
        lines.append(text)
    else:
        lines.append(_tr("Der Bau startet …"))
    started = parse_time(status.get("started_at"))
    times = []
    if started is not None:
        current = now or datetime.now(started.tzinfo)
        if current.tzinfo is None and started.tzinfo is not None:
            current = current.replace(tzinfo=started.tzinfo)
        elif current.tzinfo is not None and started.tzinfo is None:
            started = started.replace(tzinfo=current.tzinfo)
        times.append(_tr("läuft seit {time}").format(time=rules._duration((current - started).total_seconds())))
    eta = _num(status.get("eta_s"))
    if eta is not None and eta >= 0:
        times.append(_tr("noch etwa {time}").format(time=rules._duration(eta)))
    if times:
        lines.append(", ".join(times))
    if status.get("device") == rules.DEVICE_CUDA and not status.get("device_problem"):
        lines.append(_tr("mit Grafikkarte"))
    note = rules.device_note(status)
    if note:
        lines.append(note)
    if status.get("stop_requested") is True:
        lines.append(_tr("wird nach dem laufenden Track beendet …"))
    return lines


# --------------------------------------------------------------------------- Ergebnis


def _per100(value: Any) -> int | None:
    number = _num(value)
    if number is None:
        return None
    return int(round(number if number > 1 else number * 100))


def use_advised(last: Mapping[str, Any] | None) -> bool:
    """Rat zum Verwenden: nur fuer einen fertigen Bau, der oefter trifft als
    "immer das haeufigste Genre" (abraten, nicht verbieten)."""
    if not isinstance(last, Mapping) or last.get("result") != "fertig":
        return False
    metrics = last.get("metrics") if isinstance(last.get("metrics"), Mapping) else {}
    top1, base = _num(metrics.get("top1")), _num(metrics.get("baseline_top1"))
    if top1 is None or base is None:
        return True
    return top1 > base


def advice_text() -> str:
    return _tr("Verwenden wird nicht empfohlen – das Modell trifft nicht öfter als die Vergleichsregel.")


def _metric_lines(metrics: Mapping[str, Any]) -> list[str]:
    lines = []
    tracks, unreadable = _int(metrics.get("tracks")), _int(metrics.get("unreadable"))
    if tracks is not None and unreadable:
        lines.append(_tr("Gebaut aus {n} Tracks; {u} konnten nicht gelesen werden.").format(n=tracks, u=unreadable))
    elif tracks is not None:
        lines.append(_tr("Gebaut aus {n} Tracks.").format(n=tracks))
    top1, top3 = _per100(metrics.get("top1")), _per100(metrics.get("top3"))
    if top1 is not None and top3 is not None:
        lines.append(_tr("Geprüft per fünffacher Kreuzprüfung (jeder Track von einem Modell, das ihn nicht "
                         "kannte): trifft genau bei {top1} von 100 Tracks; das richtige Genre ist bei {top3} von "
                         "100 unter den ersten drei Vorschlägen.").format(top1=top1, top3=top3))
    else:
        lines.append(_tr("Qualität konnte nicht gemessen werden."))
    base = _per100(metrics.get("baseline_top1"))
    genre = metrics.get("baseline_genre") if isinstance(metrics.get("baseline_genre"), str) else ""
    if base is not None:
        lines.append(_tr("Zum Vergleich die Regel „immer das häufigste Genre“ ({genre}): {b} von 100.").format(
            genre=genre or "–", b=base))
    genres = [g for g in metrics.get("genres") or () if isinstance(g, Mapping) and isinstance(g.get("genre"), str)]
    if genres:
        lines.append(_tr("Je Genre, von 100 Tracks:"))
        for item in genres:
            lines.append(_tr("{genre} ({n} Tracks): {top1} genau, {top3} unter den ersten drei").format(
                genre=item["genre"], n=_int(item.get("tracks")) or 0, top1=_per100(item.get("top1")) or 0,
                top3=_per100(item.get("top3")) or 0))
    too_few = _pairs(metrics.get("too_few"))
    if too_few:
        lines.append(_tr("Nicht gelernt (zu wenige Tracks): {list}").format(
            list=", ".join(f"{genre} {n}" for genre, n in too_few)))
    return lines


def result_lines(last: Mapping[str, Any], *, log_path: Any = None) -> list[str]:
    """Ergebnis des letzten Baus (Schritt 4). Die rohe message steht nie da
    (Einzelheiten in build.log)."""
    result = last.get("result")
    lines: list[str] = []
    if result == "fertig":
        version = last.get("version") if isinstance(last.get("version"), str) else ""
        if version:
            lines.append(_tr("Neues Modell {version}").format(version=version))
        metrics = last.get("metrics") if isinstance(last.get("metrics"), Mapping) else {}
        lines.extend(_metric_lines(metrics))
        lines.append(_tr("Das Modell setzt nie selbst ein Genre – es ordnet nur die Vorschläge."))
    elif result == "abgebrochen":
        lines.append(_tr("Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet; fertig berechnete Merkmale "
                         "bleiben für den nächsten Bau."))
    elif result == "fehler":
        reason = last.get("reason")
        if reason == "karte_voll":
            lines.append(_tr("Der Grafikspeicher war voll (ein anderes Programm belegt ihn). Schließe es und starte "
                             "den Bau neu – er macht mit den fertigen Merkmalen weiter."))
        elif reason == "unterbrochen":
            lines.append(_tr("Der Bau wurde unterbrochen (z. B. Rechner neu gestartet) – bitte neu starten; fertig "
                             "berechnete Merkmale bleiben."))
        elif reason == "kein_speicherplatz":
            lines.append(_tr("Kein Speicherplatz mehr frei – Platz schaffen und den Bau neu starten."))
        elif reason == "netz":
            lines.append(_tr("Das Grundmodell konnte nicht geladen werden – Internetverbindung prüfen und neu "
                             "starten."))
        elif reason == "pruefsumme":
            lines.append(_tr("Das geladene Grundmodell war beschädigt (Prüfsumme falsch) und wurde verworfen – neu "
                             "starten."))
        elif reason == "zu_wenig_beispiele":
            lines.append(_tr("Nach dem Einlesen blieben zu wenige lesbare Tracks je Genre – mehr Tracks mit Genre "
                             "sammeln und neu bauen."))
            # Viele nicht lesbare Tracks: eher fehlt das Laufwerk als Beispiele
            metrics = last.get("metrics") if isinstance(last.get("metrics"), Mapping) else {}
            unreadable = _int(metrics.get("unreadable"))
            if unreadable:
                lines.append(_tr("{n} Tracks waren nicht lesbar – ist das Laufwerk mit der Library erreichbar?")
                             .format(n=unreadable))
        else:
            lines.append(_tr("Der Bau ist fehlgeschlagen."))
            lines.append(_tr("Einzelheiten stehen in {path}.").format(path=str(log_path or "build.log")))
    duration = _num(last.get("duration_s"))
    if duration is not None and result == "fertig":
        lines.append(_tr("Dauer: {time}").format(time=rules._duration(duration)))
    note = rules.finished_device_note(last)
    if note:
        lines.append(note)
    return lines


def next_steps_text() -> str:
    return _tr("Das Klang-Modell ist eingeschaltet. Es wirkt beim nächsten Lauf im Modul Genre: Tracks, bei denen "
               "sich die Quellen nicht einig sind, bekommen Vorschläge, die auch nach dem Klang geordnet sind. "
               "Ausschalten in den Einstellungen unter Genre-Erkennung.")


def finished_unused(last: Mapping[str, Any] | None, active: str | None) -> bool:
    """Ein fertiger Bau, dessen Modell noch nicht verwendet wird."""
    if not isinstance(last, Mapping) or last.get("result") != "fertig":
        return False
    version = last.get("version")
    return isinstance(version, str) and bool(version) and version != active and last.get("activated") is not True
