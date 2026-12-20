"""
Exporter - sortiert Dateien nach Genre in die Library, kopiert nach Dump, löscht Quellen.
"""

import os
import re
import shutil
import subprocess
import sys

from mutagen import File as MutagenFile
import mutagen.flac
import mutagen.mp3
import mutagen.wave

from musicautomate.core.audio_formats import (
    AUDIO_EXTENSIONS, ID3_CHUNK_EXTENSIONS, open_id3_chunk_file,
)
from musicautomate.core.config import Config, resolve_executable_path
from musicautomate.core.cover_resize import shrink_embedded_cover, DUMP_COVER_MAX_PX
from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.i18n import t


class Exporter:
    SUPPORTED_EXTS = AUDIO_EXTENSIONS  # Quelle: core/audio_formats (inkl. AIFF)

    GENRE_MAP = {
        "techno raw": "Techno",
        "techno peak": "Techno",
        "psy-trance": "Trance",
        "sample": "samples",
    }

    def __init__(self, log=None):
        self._log = log or (lambda msg: None)
        cfg = Config()
        self._base_dir = cfg["music_dir"]
        self._library_dir = cfg["library_dir"]
        self._dump_dir = cfg["dump_dir"]
        # Cover der Dump-Kopien (Handy-Ablage) fuer Android Auto verkleinern.
        # Nur der Dump wird angefasst — die Library-Originale bleiben voll.
        self._reduce_dump_cover = bool(cfg.get("export_reduce_dump_cover", True))
        self._dump_cover_max_px = int(cfg.get("dump_cover_max_px", DUMP_COVER_MAX_PX) or DUMP_COVER_MAX_PX)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    # Windows-Geraetenamen: als Ordnername unbrauchbar, auch mit Endung
    # ("NUL", "con.x"). os.path.commonpath wirft fuer sie ValueError.
    _RESERVED_NAMES = frozenset(
        ["CON", "PRN", "AUX", "NUL"]
        + [f"COM{i}" for i in range(1, 10)]
        + [f"LPT{i}" for i in range(1, 10)]
    )

    @classmethod
    def library_folder(cls, genre: str) -> tuple[str, str | None]:
        """(Genre nach GENRE_MAP, Library-Ordnername dazu). Der Ordnername ist
        None, wenn das Genre als Pfadkomponente nicht taugt (Separatoren,
        Laufwerks-Doppelpunkt, '..', nur Punkte/Leerzeichen, Steuerzeichen,
        Windows-Geraetenamen): solche Tracks exportiert scan() nicht, und die
        Export-Kriterien (core/export_criteria) melden sie als
        'Genre ungültig'."""
        mapped = cls.GENRE_MAP.get(genre.lower(), genre)
        safe = re.sub(r'[\\/:*?"<>|]', "_", mapped).strip(" .")
        if (not safe
                or safe != mapped.strip()
                or any(ord(c) < 32 for c in safe)
                or safe.split(".")[0].strip().upper() in cls._RESERVED_NAMES):
            return mapped, None
        return mapped, safe

    @classmethod
    def collection_folders(cls) -> frozenset[str]:
        """Sammelordner (casefold): Library-Ordner, in die GENRE_MAP ein
        ANDERES Genre legt ("techno peak" -> "Techno") — dort liegen mehrere
        Genres, der Ordnername ist nicht das Genre des Tracks. Abgeleitet aus
        GENRE_MAP, keine zweite Liste (04.12.2026)."""
        return frozenset(
            folder.casefold() for genre, folder in cls.GENRE_MAP.items()
            if genre.casefold() != folder.casefold()
        )

    @classmethod
    def genre_in_folder(cls, tag: str | None, folder: str) -> str:
        """Das Genre fuer die Anzeige einer Datei im Library-Ordner folder:
        der Genre-Tag, wenn er beim Export genau in diesen Ordner fuehrt
        (library_folder), sonst der Ordnername — eine von Hand verschobene
        Datei zeigt nichts Widerspruechliches."""
        tag = (tag or "").strip() if isinstance(tag, str) else ""
        if not tag or not folder:
            return folder
        _mapped, safe = cls.library_folder(tag)
        if safe is not None and safe.casefold() == folder.casefold():
            return tag
        return folder

    def scan(self) -> tuple[list, list]:
        """Scannt Dateien und gibt (planned_actions, errors) zurück."""
        planned_actions = []
        errors = []

        for filename in os.listdir(self._base_dir):
            if not filename.lower().endswith(self.SUPPORTED_EXTS):
                continue

            full_path = os.path.join(self._base_dir, filename)
            genre, artist_tag, title_tag, _confirmed = self._read_tags(full_path)

            if not genre:
                errors.append(t("{filename} -> Kein Genre erkannt").format(filename=filename))
                continue
            # Platzhalter immer ablehnen, auch ohne Export-Kriterium 'Genre':
            # sonst entstuende ein Library-Ordner CONFLICT oder UNUSUAL.
            if GenreDetector.is_placeholder_genre(genre):
                errors.append(t("{filename} -> Genre noch nicht entschieden").format(filename=filename))
                continue

            # Gate statt Tag-Write: Der Exporter schreibt keine Tags mehr — das
            # macht das Genre-Modul aus dem Dateinamen. Weichen Artist-/Titel-
            # Tag vom Dateinamen ab (Datei nach dem Scan umbenannt, Genre von
            # Hand gesetzt, Fremd-Tags, fehlgeschlagener Sync), landete die
            # Kopie sonst 1:1 falsch getaggt in der Library und die Quelle
            # waere geloescht. Also: nicht exportieren, Hinweis auf den Scan.
            expected = GenreDetector.expected_filename_tags(os.path.splitext(filename)[0])
            if expected is not None and (artist_tag, title_tag) != expected:
                errors.append(t(
                    "{filename} -> Artist/Titel-Tag passt nicht zum Dateinamen (erst Genre-Scan ausführen)"
                ).format(filename=filename))
                continue

            mapped_genre, safe_genre = self.library_folder(genre)
            # Genre-Tag ist Fremd-Input und wird Pfadkomponente: Separatoren/
            # Laufwerks-Doppelpunkte ersetzen, '..' & Co. neutralisieren und
            # verifizieren, dass das Ziel IN der Library bleibt — sonst
            # koennte ein manipulierter TCON-Tag ausserhalb schreiben
            # (Audit 2026-08-31).
            target_dir = os.path.join(self._library_dir, safe_genre or "")
            if (safe_genre is None
                    or os.path.commonpath(
                        [os.path.abspath(self._library_dir), os.path.abspath(target_dir)]
                    ) != os.path.abspath(self._library_dir)):
                errors.append(t("{filename} -> Ungültiges Genre als Pfad: {genre}").format(
                    filename=filename, genre=mapped_genre,
                ))
                continue
            target_path = os.path.join(target_dir, filename)
            target_dir_exists = os.path.isdir(target_dir)
            file_exists = os.path.exists(target_path)

            planned_actions.append({
                "filename": filename,
                "src": full_path,
                "dst": target_path,
                # "genre" ist der ORDNER (Pfade, Logzeile "-> Techno/");
                # "tag_genre" das Genre laut Tag ("Techno Peak") — fuer die
                # Genre-Spalten (04.12.2026).
                "genre": mapped_genre,
                "tag_genre": genre,
                "target_dir": target_dir,
                "target_dir_exists": target_dir_exists,
                "exists": file_exists,
            })

        return planned_actions, errors

    def execute(
        self,
        planned_actions: list,
        progress_cb=None,
        copy_to_dump: bool = False,
        skip_filenames: set | None = None,
        cancel_check=None,
        dump_filenames: set | None = None,
        phase_cb=None,
    ) -> dict:
        """Fuehrt Kopieren, Dump und Löschen aus.

        phase_cb: optional Callable(key: str). Meldet Nachphasen, die NACH dem
                  letzten progress_cb-Tick (n/n) noch im selben Lauf arbeiten
                  und keinen eigenen Zaehler haben: "title_adder" direkt vor
                  dem Start von genreTitleNameAdder.pyw (kann auf dem
                  Netzlaufwerk lange dauern) — ohne das stand die Anzeige
                  solange auf "17 / 17", als waere der Export fertig.

        skip_filenames: Dateinamen die NICHT in die Library kopiert werden sollen
                        (z.B. weil der User entschieden hat, vorhandene Dateien
                        nicht zu überschreiben). Diese werden auch NICHT aus dem
                        Quellverzeichnis gelöscht.
        cancel_check: Callable() -> bool. Wird ZWISCHEN den Dateien geprueft
                      (nie mitten in einer Datei). Bei Abbruch werden Dump- und
                      Loesch-Phase komplett uebersprungen — die Quellen bleiben
                      liegen, ein Re-Run ist idempotent. stats["cancelled"]=True.
        dump_filenames: wenn gesetzt, werden NUR diese Dateien gedumpt — die
                        Menge, die die Export-Kriterien geprueft haben. Was
                        erst danach im Quellordner landet (fertiger Download
                        waehrend der Rueckfragen), ist ungeprueft und bleibt
                        bis zum naechsten Export liegen. None = alle
                        Audio-Dateien (keine Kriterien aktiv).
        """
        # "exported": [{"dst", "overwritten"}] je erfolgreich in die Library
        # kopiertem Track (Phase 1) — fuer Auto-Cue (ExportPage -> note_export).
        stats = {"copied": 0, "overwritten": 0, "skipped": 0, "dumped": 0, "deleted": 0, "cover_reduced": 0, "errors": [], "cancelled": False, "exported": []}

        def _abort():
            stats["cancelled"] = True
            self._log(t("Export abgebrochen — {c} kopiert, {d} gelöscht; Rest unangetastet.").format(
                c=stats["copied"] + stats["overwritten"], d=stats["deleted"],
            ))
            _share_history()
            return stats

        history_shared: list[bool] = []

        def _share_history():
            # Verlauf: was dieser Lauf in die Library kopiert hat, in die
            # zwischen den Rechnern geteilte Ablage spiegeln — einmal pro
            # Lauf, nach der Library-Phase bzw. beim Abbruch.
            if stats["exported"] and not history_shared:
                history_shared.append(True)
                self._share_export_history()

        skip_filenames = set(skip_filenames or ())
        n_actions = len(planned_actions)

        # Pillow fuer die Cover-Reduktion sicherstellen BEVOR Dateien angefasst
        # werden. Der Autoinstall-Retry betrifft nur den Import (run_with_autoinstall
        # umwickelt genau das Lambda) — niemals die Kopier-/Loeschlogik unten, also
        # gefahrlos. shrink_embedded_cover faengt ein fehlendes Pillow zusaetzlich
        # graceful ab, damit der Export nie an einem Cover scheitert.
        if copy_to_dump and self._reduce_dump_cover:
            try:
                from musicautomate.bootstrap import run_with_autoinstall
                run_with_autoinstall(lambda: __import__("PIL.Image"))
            except Exception:
                pass

        # Dump-Dateien vorab zaehlen für korrekte Progress-Berechnung.
        # Vergleich mit der geprueften Menge ueber normcase: Windows-Namen
        # sind case-insensitiv — nach einer reinen Gross-/Klein-Umbenennung
        # ist es dieselbe Datei (sie wuerde sonst exportiert + geloescht,
        # fehlte aber im Backup).
        checked_names = (
            None if dump_filenames is None
            else {os.path.normcase(name) for name in dump_filenames}
        )
        dump_files = []
        if copy_to_dump:
            for f in os.listdir(self._base_dir):
                fp = os.path.join(self._base_dir, f)
                if not os.path.isdir(fp) and f.lower().endswith(self.SUPPORTED_EXTS):
                    if checked_names is not None and os.path.normcase(f) not in checked_names:
                        self._log(t("Nicht gedumpt (erst nach der Kriterien-Prüfung dazugekommen): {filename}").format(filename=f))
                        continue
                    dump_files.append(f)

        total_steps = n_actions + len(dump_files) + n_actions
        step = 0

        def _tick():
            # Fortschritt in TRACKS melden, nicht in Arbeitsschritten: jeder
            # Track durchlaeuft bis zu drei Phasen (Library, Dump, Loeschen)
            # — der rohe Schrittzaehler zeigte bei 17 Tracks "51/51" in
            # Hero-Kennzahl und Player-Leiste. Abgerundet: voll (n/n) erst
            # nach dem letzten Schritt.
            nonlocal step
            step += 1
            if progress_cb:
                progress_cb(step * n_actions // total_steps, n_actions)

        # Erfolgreich (oder bewusst) verarbeitete Dateien tracken — nur diese
        # werden anschließend aus dem Quellverzeichnis gelöscht. Geskippte
        # Dateien bleiben sowohl in Quelle als auch unverändert in Library.
        safe_to_delete = set()

        # Phase 1: In Library kopieren / überschreiben / skippen
        for action in planned_actions:
            if cancel_check and cancel_check():
                return _abort()
            filename = action["filename"]
            # Zielordner-Erstellung in den Per-File-Schutz ziehen: schlaegt sie
            # fehl (z.B. transienter Netzlaufwerk-Fehler, ungueltiger Genre-Pfad),
            # darf das NICHT den ganzen Batch abbrechen und einen halb-fertigen
            # Zustand hinterlassen — diesen einen Track ueberspringen, Rest laeuft.
            try:
                os.makedirs(action["target_dir"], exist_ok=True)
            except OSError as e:
                stats["errors"].append(t("{filename}: Zielordner-Fehler: {err}").format(filename=filename, err=e))
                _tick()
                continue
            dst_exists = os.path.exists(action["dst"])

            if filename in skip_filenames:
                stats["skipped"] += 1
                self._log(t("Skip: {filename} (bleibt in Quelle, Library unverändert)").format(filename=filename))
            else:
                try:
                    # Nie direkt aufs Ziel schreiben: erst als .part-Datei im
                    # Zielordner hochladen, dann atomar ersetzen.
                    # shutil.copyfile truncatet das Ziel sofort — ein
                    # Netzabbruch zerstoerte sonst die alte Library-Datei
                    # (Overwrite-Fall, Audit 2026-08-31).
                    # Tags werden hier NICHT angefasst: Artist/Titel aus dem
                    # Dateinamen schreibt das Genre-Modul bereits in newTracks
                    # (GenreDetector._sync_tags_from_filename) — die
                    # Library-Kopie ist ein 1:1-Abbild der Quelle.
                    part = action["dst"] + ".part"
                    try:
                        shutil.copy2(action["src"], part)
                        os.replace(part, action["dst"])
                    finally:
                        if os.path.exists(part):
                            try:
                                os.remove(part)
                            except OSError:
                                pass
                    if dst_exists:
                        stats["overwritten"] += 1
                        self._log(t("Überschrieben: {filename} -> {genre}/").format(filename=filename, genre=action["genre"]))
                    else:
                        stats["copied"] += 1
                        self._log(t("Kopiert: {filename} -> {genre}/").format(filename=filename, genre=action["genre"]))
                    safe_to_delete.add(filename)
                    stats["exported"].append({"dst": os.path.abspath(action["dst"]), "overwritten": dst_exists})
                    self._record_artist_activity(filename)
                    self._record_export_history(action, overwritten=dst_exists)
                except Exception as e:
                    stats["errors"].append(t("{filename}: Kopierfehler: {err}").format(filename=filename, err=e))

            _tick()

        _share_history()

        # Phase 2: Nach Dump kopieren (alle Audio-Dateien als Backup) —
        # geskippte Dateien werden bewusst NICHT gedumpt, damit der Quell-
        # zustand wirklich unverändert bleibt.
        if copy_to_dump:
            os.makedirs(self._dump_dir, exist_ok=True)
            for filename in dump_files:
                if cancel_check and cancel_check():
                    return _abort()
                if filename in skip_filenames:
                    _tick()
                    continue
                src_path = os.path.join(self._base_dir, filename)
                dst_path = os.path.join(self._dump_dir, filename)
                if not os.path.exists(dst_path):
                    try:
                        shutil.copy2(src_path, dst_path)
                        stats["dumped"] += 1
                        # Nur die frisch gedumpte Kopie fuer Android Auto
                        # verkleinern — die Library-Kopie (Phase 1) und die
                        # Quelle bleiben unangetastet. shrink wirft nie.
                        if self._reduce_dump_cover and shrink_embedded_cover(
                            dst_path, self._dump_cover_max_px, self._log
                        ):
                            stats["cover_reduced"] += 1
                    except Exception as e:
                        stats["errors"].append(t("{filename}: Dump-Fehler: {err}").format(filename=filename, err=e))
                _tick()

        # Phase 3: Nur erfolgreich exportierte Quelldateien löschen.
        # Geskippte Dateien bleiben definitiv in der Quelle.
        for action in planned_actions:
            if cancel_check and cancel_check():
                return _abort()
            if action["filename"] in safe_to_delete:
                try:
                    os.remove(action["src"])
                    stats["deleted"] += 1
                except FileNotFoundError:
                    pass
                except Exception as e:
                    stats["errors"].append(t("{filename}: Loeschfehler: {err}").format(filename=action["filename"], err=e))
            _tick()

        # "gedumpt" nur nennen, wenn der Handy Lokal Speicher an ist.
        done = (t("Export fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {dumped} gedumpt, {deleted} gelöscht")
                if copy_to_dump else
                t("Export fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {deleted} gelöscht"))
        self._log(
            done.format(
                copied=stats["copied"], overwritten=stats["overwritten"],
                skipped=stats["skipped"], dumped=stats["dumped"], deleted=stats["deleted"],
            )
        )
        if stats["cover_reduced"]:
            self._log(t("  {n} Cover für Android Auto verkleinert (≤{px}px).").format(
                n=stats["cover_reduced"], px=self._dump_cover_max_px,
            ))
        if stats["errors"]:
            for err in stats["errors"]:
                self._log(t("  FEHLER: {err}").format(err=err))

        # Phase 4: genreTitleNameAdder.pyw nur ausfuehren wenn wirklich
        # Dateien in den Dump-Ordner (Handy-Ablage) kopiert wurden.
        if stats["dumped"] > 0:
            if phase_cb and os.path.isfile(self._title_adder_script()):
                try:
                    phase_cb("title_adder")
                except Exception as e:
                    self._log(t("phase_cb Fehler (ignoriert): {err}").format(err=e))
            self._run_genre_title_name_adder()

        return stats

    def _record_artist_activity(self, filename: str) -> None:
        """Artist-Watcher: jeder exportierte Track ist ein Treffer fuer seine
        Artists (Dateiname) — auch Kaeufe und Dateien vom Laptop, die nie
        durch Downloader/Finder dieses Rechners liefen. Darf den Export nie
        stoeren."""
        try:
            from musicautomate.core.artist_activity import ArtistActivityTracker
            ArtistActivityTracker().record_export(filename)
        except Exception as exc:
            self._log(t("Artist-Watcher-Treffer nicht gespeichert: {filename}: {err}").format(
                filename=filename, err=exc))

    def _record_export_history(self, action: dict, *, overwritten: bool) -> None:
        """Exportliste (core/export_history): welcher Track wann wohin
        exportiert wurde — Grundlage fuer Auto-Cue. Darf den Export nie
        stoeren: ein Fehler wird einmal geloggt, sonst nichts."""
        filename = action.get("filename", "")
        errors: list = []
        try:
            from musicautomate.core import export_history
            export_history.record_export(
                action["dst"],
                filename=filename,
                genre=action.get("genre", ""),
                genre_tag=action.get("tag_genre"),
                src=action.get("src"),
                overwritten=overwritten,
                on_error=errors.append,
            )
        except Exception as exc:
            errors.append(exc)
        if errors:
            try:
                self._log(t("Exportliste nicht gespeichert: {filename}: {err}").format(
                    filename=filename, err=errors[0]))
            except Exception:
                pass

    def _share_export_history(self) -> None:
        """Verlauf (Export-Seite): die Exportliste dieses Rechners in die
        geteilte Ablage spiegeln (export_history.sync_shared), damit PC und
        Laptop denselben Verlauf zeigen. Darf den Export nie stoeren: ein
        Fehler wird einmal geloggt — der naechste Export bzw. das Oeffnen des
        Verlaufs holt das Spiegeln nach."""
        errors: list = []
        try:
            from musicautomate.core import export_history
            export_history.sync_shared(on_error=errors.append)
        except Exception as exc:
            errors.append(exc)
        if errors:
            try:
                self._log(t("Verlauf nicht mit den anderen Rechnern geteilt: {err}").format(err=errors[0]))
            except Exception:
                pass

    def find_duplicates(self, progress_cb=None, cancel_check=None) -> list[tuple[str, str]]:
        """Sucht Duplikate in der Library.

        progress_cb(current, total): optionaler Fortschritts-Callback fuer die
            GUI-Progressbar. cancel_check(): optionale Abbruchpruefung.

        Der teure Teil ist das Tag-Lesen pro Datei (MutagenFile) — auf einem
        Netzlaufwerk dauert das spuerbar. Damit Konsole und Progressbar nicht
        tot aussehen, werden zuerst alle Audio-Dateien gezaehlt (billig, nur
        Pfade) und dann mit Fortschritt + periodischen Lebenszeichen durchlaufen.
        """
        seen = {}
        duplicates = []

        # Phase 1: Audio-Dateien einsammeln (billig — nur Pfade, keine Tags),
        # damit 'total' fuer eine echte Fortschrittsanzeige bekannt ist.
        all_files = []
        for dirpath, _, files in os.walk(self._library_dir):
            for file in files:
                if file.lower().endswith(self.SUPPORTED_EXTS):
                    all_files.append(os.path.join(dirpath, file))

        total = len(all_files)
        self._log(
            t("Duplikat-Check: {n} Dateien in der Library — lese Tags...").format(n=total)
        )

        # Phase 2: Tags lesen und Duplikate sammeln. progress_cb pro Datei +
        # alle 100 Dateien ein Konsolen-Lebenszeichen, damit ein langer Lauf
        # (Netzlaufwerk) sichtbar bleibt statt wie ein Haenger auszusehen.
        for idx, full_path in enumerate(all_files, start=1):
            if cancel_check and cancel_check():
                self._log(t("Duplikat-Check abgebrochen."))
                break

            file = os.path.basename(full_path)
            title, artist, duration = self._get_track_info(full_path)

            if title:
                key = (title.strip().lower(), (artist or "").strip().lower(), round(duration) if duration else -1)
            else:
                key = (os.path.splitext(file)[0].strip().lower(),)

            if key in seen:
                duplicates.append((seen[key], full_path))
            else:
                seen[key] = full_path

            if progress_cb:
                progress_cb(idx, total)
            if idx % 100 == 0:
                self._log(
                    t("Duplikat-Check: {done}/{total} geprüft, {dupes} Duplikate bisher...").format(
                        done=idx, total=total, dupes=len(duplicates),
                    )
                )

        return duplicates

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    @staticmethod
    def _read_tags(
        filepath: str,
    ) -> tuple[str | None, str | None, str | None, str | None]:
        """(Genre, Artist, Titel, bestaetigte Genre-Quelle) in EINEM Parse
        (music_dir liegt ggf. auf einem Cloud-Laufwerk, jeder Read zaehlt) — die Quelle kommt
        ueber GenreDetector._confirmed_source aus demselben Tag-Objekt.
        Leere/fehlende Werte -> None. Lesefehler ODER ungueltiges Audio ->
        (None, None, None, None), was in scan() als 'Kein Genre erkannt'
        landet. Fuer MP3 bewusst mutagen.mp3.MP3 statt nur ID3: eine
        abgeschnittene Datei, die nur aus dem Tag-Block besteht, darf nicht
        exportiert und ihre Quelle geloescht werden (Review 05.09.2026)."""
        ext = os.path.splitext(filepath)[1].lower()

        def _id3_text(tags, key):
            fr = tags.get(key) if tags is not None else None
            if not fr or not fr.text:
                return None
            val = str(fr.text[0]).strip()
            return val or None

        def _vorbis_first(audio, key):
            vals = audio.get(key)
            if not vals:
                return None
            val = str(vals[0]).strip()
            return val or None

        try:
            if ext == ".mp3" or ext in ID3_CHUNK_EXTENSIONS:
                if ext == ".mp3":
                    tags = mutagen.mp3.MP3(filepath).tags  # wirft bei fehlendem MPEG-Frame
                else:
                    # WAV/AIFF: ID3-Chunk im Container (WAVE() auf einer AIFF
                    # wuerde InvalidChunk werfen -> 'Kein Genre erkannt').
                    tags = open_id3_chunk_file(filepath).tags
                genre = _id3_text(tags, "TCON")
                return (
                    genre, _id3_text(tags, "TPE1"), _id3_text(tags, "TIT2"),
                    GenreDetector._confirmed_source(tags, genre),
                )
            if ext == ".flac":
                audio = mutagen.flac.FLAC(filepath)
                genre = _vorbis_first(audio, "genre")
                return (
                    genre, _vorbis_first(audio, "artist"), _vorbis_first(audio, "title"),
                    GenreDetector._confirmed_source(audio, genre),
                )
        except Exception:
            pass
        return None, None, None, None

    @staticmethod
    def _get_track_info(filepath):
        try:
            audio = MutagenFile(filepath, easy=True)
            if audio is None:
                return None, None, None
            title = artist = None
            duration = audio.info.length if hasattr(audio, "info") and hasattr(audio.info, "length") else None
            tags = audio.tags or {}
            for key in ("title", "TIT2"):
                if key in tags:
                    val = tags[key]
                    title = val[0] if isinstance(val, list) else str(val)
                    break
            for key in ("artist", "TPE1"):
                if key in tags:
                    val = tags[key]
                    artist = val[0] if isinstance(val, list) else str(val)
                    break
            return title, artist, duration
        except Exception:
            return None, None, None

    def _title_adder_script(self) -> str:
        """Pfad von genreTitleNameAdder.pyw im Dump-Ordner (muss nicht existieren)."""
        return os.path.join(self._dump_dir, "genreTitleNameAdder.pyw")

    def _run_genre_title_name_adder(self):
        """Startet genreTitleNameAdder.pyw im Dump-Ordner und pipet stdout
        zeilenweise an _log. Wenn das Script nicht existiert, wird ein Hinweis
        geloggt und sonst nichts gemacht.
        """
        script_path = self._title_adder_script()
        if not os.path.isfile(script_path):
            self._log(t("genreTitleNameAdder.pyw nicht gefunden: {path}").format(path=script_path))
            return

        # User-konfigurierter Python-Pfad gewinnt — nuetzlich wenn man eine
        # andere Python-Installation als die fuer MusicAutomate selbst nutzen
        # will. Sonst pythonw.exe -> python.exe mappen, damit stdout-PIPE
        # garantiert ankommt (unter pythonw.exe ist sys.stdout im Subprocess
        # nicht zuverlaessig erreichbar).
        python_exe = resolve_executable_path("python_path") or sys.executable
        if python_exe.lower().endswith("pythonw.exe"):
            cand = python_exe[:-len("pythonw.exe")] + "python.exe"
            if os.path.exists(cand):
                python_exe = cand

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        self._log(t("Starte genreTitleNameAdder.pyw in {dir} ...").format(dir=self._dump_dir))
        # Heads-up mit Dateizahl: das Skript verarbeitet ALLE Audio-Dateien im
        # Dump (Netzlaufwerk!) Datei fuer Datei und gibt waehrend des Laufs
        # nichts Sichtbares aus (Output wird gepuffert) — ohne diesen Hinweis
        # sieht ein langer Lauf aus wie ein Haenger.
        try:
            n_dump = sum(
                1 for f in os.listdir(self._dump_dir)
                if f.lower().endswith(self.SUPPORTED_EXTS)
            )
            self._log(t("  genreTitleNameAdder: {n} Dateien im Dump — kann auf dem Netzlaufwerk dauern.").format(n=n_dump))
        except OSError:
            pass
        try:
            proc = subprocess.Popen(
                [python_exe, script_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=self._dump_dir,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            assert proc.stdout is not None
            # Output puffern statt live zu loggen — sonst spammt das Skript
            # die MusicAutomate-Konsole zu. Nur bei Fehler-Returncode wird
            # der gesammelte Output anschliessend ausgegeben.
            output_lines: list[str] = []
            processed = 0
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    output_lines.append(line)
                    processed += 1
                    # Lebenszeichen alle 50 Zeilen — damit ein langer Lauf
                    # nicht wie ein Haenger aussieht (Output ist sonst gepuffert).
                    if processed % 50 == 0:
                        self._log(t("  genreTitleNameAdder: {n} verarbeitet...").format(n=processed))
            rc = proc.wait()
            if rc == 0:
                self._log(t("genreTitleNameAdder.pyw fertig."))
            else:
                self._log(
                    t("genreTitleNameAdder.pyw beendet mit Returncode {rc} — Output:").format(rc=rc)
                )
                for line in output_lines:
                    self._log(f"  {line}")
        except Exception as e:
            self._log(t("Fehler beim Ausfuehren von genreTitleNameAdder.pyw: {err}").format(err=e))
