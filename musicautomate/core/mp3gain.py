"""
MP3Gain - Maximale Lautstärke-Anhebung ohne Clipping via mp3gain CLI.

Strategie (entspricht mp3gain GUI "Maximize no-clip gain for each file"):
  Apply: /r /k /d 30  -> Ziel 119 dB, /k zwingt mp3gain, das Maximum
                         anzuwenden, das nicht clippt. Faktisch: max Boost.
  Analyze: /o /d 0    -> liefert dB-Differenz zur 89 dB Referenz, daraus
                         leiten wir die Vorher-Lautstärke ab.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from musicautomate.core.config import (
    Config, resolve_executable_path, MP3GAIN_ANALYZED_FILE, MP3GAIN_RESULTS_FILE,
)
from musicautomate.core.file_claim import exclusive
from musicautomate.core.i18n import t


# mp3gain Standard-Referenz: 89 dB. /d N verschiebt das Ziel um N dB.
MP3GAIN_BASE_DB = 89.0

# Sehr hohes Apply-Ziel, damit /k bei jedem Track die Clipping-Grenze
# zur effektiven Obergrenze macht -> "max no-clip gain".
APPLY_TARGET_OFFSET = 30  # /d 30 -> 119 dB Ziel

# mp3gain rundet auf ganzzahlige Gain-Units (MP3 global_gain), je ~1.5 dB.
DB_PER_GAIN_UNIT = 1.5


# Windows: subprocess ohne sichtbares CMD-Fenster.
_SUBPROCESS_KWARGS: dict = {}
if sys.platform == "win32":
    _si = subprocess.STARTUPINFO()
    _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _SUBPROCESS_KWARGS["startupinfo"] = _si
    _SUBPROCESS_KWARGS["creationflags"] = subprocess.CREATE_NO_WINDOW


def _is_ansi_safe(path: str) -> bool:
    """True wenn der Pfad in der ANSI-Codepage darstellbar ist (mp3gain.exe
    ist ein ANSI-Programm; Zeichen ausserhalb der Codepage kommen als '?' an)."""
    if sys.platform != "win32":
        return True
    try:
        path.encode("mbcs")
        return True
    except UnicodeEncodeError:
        return False


def _short_path(path: str) -> str | None:
    """8.3-Kurzpfad via GetShortPathNameW, None wenn nicht verfuegbar
    (z.B. Cloud-Laufwerke erzeugen keine 8.3-Aliase)."""
    if sys.platform != "win32":
        return None
    import ctypes

    get_short = ctypes.windll.kernel32.GetShortPathNameW
    needed = get_short(path, None, 0)
    if not needed:
        return None
    buf = ctypes.create_unicode_buffer(needed)
    if not get_short(path, buf, needed):
        return None
    return buf.value


@contextlib.contextmanager
def ansi_safe_path(filepath: str):
    """
    Liefert einen Pfad zur selben Audiodatei, den ANSI-Programme oeffnen
    koennen:

      1) Pfad ist ANSI-darstellbar -> unveraendert.
      2) 8.3-Kurzpfad, falls das Volume einen fuehrt (NTFS) -> gleiche Datei.
      3) Temp-Kopie mit ASCII-Namen; Aenderungen werden beim Verlassen des
         Kontexts auf das Original zurueckkopiert (noetig auf einem Cloud-Laufwerk, das
         keine 8.3-Aliase kennt).
    """
    if _is_ansi_safe(filepath):
        yield filepath
        return

    short = _short_path(filepath)
    if short and short != filepath and _is_ansi_safe(short):
        yield short
        return

    tmpdir = tempfile.mkdtemp(prefix="mp3gain_")
    tmp = os.path.join(tmpdir, "track" + Path(filepath).suffix.lower())
    try:
        shutil.copy2(filepath, tmp)
        yield tmp
        # Nur bei normalem Verlauf zurueckschreiben — nach einer Exception
        # (Timeout, Abbruch) koennte die Kopie halb geschrieben sein.
        # NICHT direkt auf das Original: erst als Nachbar-Datei im selben
        # Verzeichnis hochladen, dann atomar ersetzen. Ein Cloud-Abbruch
        # mitten in copy2 hinterliess sonst eine halbe Ruine, und das
        # finally loeschte die einzige heile Kopie (Audit 2026-08-30).
        back = filepath + ".mp3gain.tmp"
        try:
            shutil.copy2(tmp, back)
            os.replace(back, filepath)
        finally:
            if os.path.exists(back):
                try:
                    os.remove(back)
                except OSError:
                    pass
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _write_json_atomic(path, data) -> None:
    """Temp-Datei im selben Ordner + os.replace — ein Abbruch mitten im
    Schreiben (Worker-terminate beim Fenster-Schliessen) liesse sonst eine
    leere/halbe Datei zurueck, und der naechste Load (ValueError -> {})
    verloere ALLE Eintraege (Repo-Konvention, s. config.py). OSError wird
    geschluckt: die Gedaechtnis-Dateien sind Komfort, kein Muss."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


class MP3Gain:
    """Normalisiert MP3-Lautstärke via mp3gain CLI."""

    MP3GAIN_DEFAULT = r"C:\Program Files (x86)\MP3Gain\mp3gain.exe"

    # Anmeldung beim Vorhoer-Player, bevor mp3gain eine Datei bearbeitet
    # (core.file_claim). Der MP3GainWorker setzt sie; None = niemand haelt
    # Dateien.
    file_claim = None

    def __init__(self, log: Callable[[str], None] | None = None):
        self._log = log or (lambda msg: None)
        # resolve_executable_path() prueft Config + Auto-Detection. Wenn
        # nichts gefunden, fallen wir auf den klassischen Default-Pfad
        # zurueck, damit is_available() einen aussagekraeftigen Pfad in der
        # Fehlermeldung anzeigt.
        self._mp3gain_path = resolve_executable_path("mp3gain_path") or self.MP3GAIN_DEFAULT

    def is_available(self) -> bool:
        """Prüft ob mp3gain.exe gefunden wird."""
        return os.path.isfile(self._mp3gain_path)

    # ------------------------------------------------------------------
    # Analyse-Gedaechtnis: pro Datei merken, ob bereits normalisiert.
    # Speicher = kompaktes JSON {abspath: "size:mtime_ns"} (MP3GAIN_ANALYZED_FILE).
    # Der Groesse+mtime-Fingerprint invalidiert sich selbst, sobald die Datei
    # sich aendert (Re-Download, externe Bearbeitung) -> dann neu analysiert.
    # ------------------------------------------------------------------

    @staticmethod
    def _fingerprint(filepath: str) -> str | None:
        try:
            st = os.stat(filepath)
            return f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return None

    @staticmethod
    def _load_analyzed() -> dict:
        try:
            with open(MP3GAIN_ANALYZED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            # ValueError deckt kaputtes JSON UND ungueltiges UTF-8 ab
            # (UnicodeDecodeError) — eine beschaedigte Index-Datei darf die
            # Export-Kriterien nicht dauerhaft blockieren.
            return {}

    @staticmethod
    def _save_analyzed(index: dict) -> None:
        # Stale-Eintraege (Datei existiert nicht mehr, z.B. nach Export+Loeschen)
        # rauswerfen, damit der Index kompakt bleibt.
        pruned = {p: fp for p, fp in index.items() if os.path.isfile(p)}
        _write_json_atomic(MP3GAIN_ANALYZED_FILE, pruned)

    # ------------------------------------------------------------------
    # Messwerte: Vorher/Nachher/Anpassung des letzten Laufs je Datei, damit
    # die Tabelle sie nach dem Neustart wieder zeigt (bisher stand nach
    # einem Neustart nur "Bereits analysiert", Stand 01.11.2026). Eigene
    # Datei (MP3GAIN_RESULTS_FILE), Key = abspath wie im Analyse-Index.
    # ------------------------------------------------------------------
    RESULT_KEYS = ("before_db", "after_db", "applied_db", "status")

    @staticmethod
    def _load_results() -> dict:
        try:
            with open(MP3GAIN_RESULTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _save_results(store: dict) -> None:
        pruned = {p: r for p, r in store.items() if os.path.isfile(p)}
        _write_json_atomic(MP3GAIN_RESULTS_FILE, pruned)

    @classmethod
    def _remember_result(cls, store: dict, filepath: str, track_result: dict) -> None:
        """Nur erfolgreiche Laeufe (ok/skipped) — ein Fehler ueberschreibt
        keinen frueheren Messwert."""
        if track_result.get("status") not in ("ok", "skipped"):
            return
        store[os.path.abspath(filepath)] = {
            k: track_result.get(k) for k in cls.RESULT_KEYS if track_result.get(k) is not None
        }

    @classmethod
    def _stored_result(cls, store: dict, filepath: str) -> dict:
        """Gemerkte Messwerte (before_db/after_db/applied_db/status) oder {}."""
        entry = store.get(os.path.abspath(filepath))
        if not isinstance(entry, dict):
            return {}
        return {k: entry[k] for k in cls.RESULT_KEYS if k in entry}

    # ------------------------------------------------------------------
    # Datei-Marker: "Bereits analysiert" reist MIT der Datei. Das Gedaechtnis
    # oben gilt nur auf diesem Rechner; die Tracks koennen aber auf einem Cloud-Laufwerk
    # liegen und von mehreren PCs aus verarbeitet werden (13.10.2026: ohne Marker galten
    # Tracks, die ein anderer PC schon normalisiert hatte, hier als "Ausstehend" und
    # liefen erneut durch mp3gain, Ergebnis "Keine Änderung"). Deshalb schreibt jeder
    # erfolgreiche Lauf einen eigenen APEv2-Eintrag NEBEN mp3gains Tags:
    # Version + aktueller MP3GAIN_UNDO-Stand. Aendert ein fremder mp3gain-Lauf
    # den Gain, passt der Stand nicht mehr -> erneut analysieren. mp3gain-Tags
    # OHNE Marker zaehlen bewusst nicht (fremder Lauf auf ein anderes Ziel).
    # ------------------------------------------------------------------
    MARKER_KEY = "MUSICAUTOMATE_MP3GAIN"
    MARKER_VERSION = "1"

    @staticmethod
    def _read_ape(filepath: str):
        """APEv2-Tags der Datei oder None (kein Tag / nicht lesbar)."""
        try:
            from mutagen.apev2 import APEv2
            return APEv2(filepath)
        except Exception:
            return None

    @classmethod
    def _marker_for(cls, tags) -> str:
        undo = str(tags.get("MP3GAIN_UNDO", "")) if tags is not None else ""
        if undo == "+000,+000,N":  # fremdes Apply+Undo: kein Netto-Gain
            undo = ""
        return f"{cls.MARKER_VERSION}:{undo}"

    @classmethod
    def _has_marker(cls, filepath: str) -> bool:
        tags = cls._read_ape(filepath)
        if tags is None or cls.MARKER_KEY not in tags:
            return False
        return str(tags[cls.MARKER_KEY]) == cls._marker_for(tags)

    @staticmethod
    def _ape_tail(filepath: str):
        """(ape_start, trailer), wenn die Datei mit einem APEv2-Tag endet —
        direkt am Ende (trailer b"") oder gefolgt von einem ID3v1-Tag
        (mp3gain-Layout "Audio | APEv2 | ID3v1", trailer = die 128 Bytes).
        Sonst None: kein APE-Tag, Lyrics3, APE am Dateianfang ... — dann
        wird KEIN Marker geschrieben und die Datei nicht angefasst.

        Blosses "TAG" bei -128 reicht nicht: ein 131-Byte-APE-Tag beginnt
        bei -131, die letzten 128 Bytes starten dann in dessen "APETAGEX"."""
        import struct
        try:
            with open(filepath, "rb") as f:
                f.seek(0, os.SEEK_END)
                end = f.tell()
                f.seek(max(0, end - 160))
                tail = f.read()
                if len(tail) >= 32 and tail[-32:-24] == b"APETAGEX":
                    trailer = b""  # APE-Footer direkt am Ende (Vorrang vor "TAG")
                elif len(tail) >= 160 and tail[-128:-125] == b"TAG" and tail[-160:-152] == b"APETAGEX":
                    trailer = tail[-128:]  # mp3gain-Layout: APE-Footer, dann ID3v1
                else:
                    return None
                footer = tail[len(tail) - len(trailer) - 32:len(tail) - len(trailer)]
                version, size, _items, flags = struct.unpack("<4I", footer[8:24])
                if version not in (1000, 2000) or size < 32:
                    return None  # kein plausibler APE-Footer (Zufallstreffer)
                if flags & (1 << 29):  # IS_HEADER: Tag am Dateianfang
                    return None
                has_header = bool(flags & (1 << 31))
                ape_start = end - len(trailer) - size - (32 if has_header else 0)
                if ape_start < 0:
                    return None
                if has_header:
                    f.seek(ape_start)
                    if f.read(8) != b"APETAGEX":
                        return None
        except OSError:
            return None
        return ape_start, trailer

    def _write_marker(self, filepath: str) -> bool:
        """Marker in die Datei schreiben (nach mp3gain, VOR dem Fingerprint).
        Fehlschlag (z.B. Cloud-Aussetzer) ist kein Lauf-Fehler: dann bleibt
        nur das lokale Gedaechtnis — wie vor dem Marker.

        NICHT mutagens APEv2.save(filepath): das kappt die Datei ab APE-Start
        (inkl. ID3v1/Lyrics3 dahinter) und haengt das Tag neu an — bei einem
        Cloud-Aussetzer dazwischen waeren mp3gains UNDO/REPLAYGAIN weg.
        Stattdessen: Tag-Layout pruefen (_ape_tail), neues Tag in einen
        Puffer rendern und Tag + Trailer in EINEM Schreibzugriff an der
        alten Stelle ersetzen. Die Audiodaten davor werden nie angefasst,
        das Layout bleibt exakt erhalten (Review 13.10.2026)."""
        try:
            import io
            from mutagen.apev2 import APEv2
            layout = self._ape_tail(filepath)
            if layout is None:
                self._log(t("{filename}: kein APEv2-Tag am Dateiende — MP3Gain-Marker nicht geschrieben, nur lokal gemerkt").format(
                    filename=Path(filepath).name,
                ))
                return False
            ape_start, trailer = layout
            tags = APEv2(filepath)
            tags[self.MARKER_KEY] = self._marker_for(tags)
            buf = io.BytesIO()
            tags.save(buf)
            st = os.stat(filepath)
            with open(filepath, "r+b") as f:
                f.seek(ape_start)
                f.write(buf.getvalue() + trailer)
                f.truncate()
            try:
                # mp3gain laeuft mit /p (Zeitstempel erhalten) — der Marker
                # soll das nicht aushebeln. Fingerprint = Groesse:mtime bleibt
                # trotzdem eindeutig (Groesse aendert sich).
                os.utime(filepath, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass
            return True
        except Exception as e:
            self._log(t("{filename}: MP3Gain-Marker konnte nicht in die Datei geschrieben werden ({err}) — nur lokal gemerkt").format(
                filename=Path(filepath).name, err=e,
            ))
            return False

    @classmethod
    def _is_analyzed(cls, filepath: str, index: dict) -> bool:
        """Unveraendert im lokalen Gedaechtnis (schnell, kein Dateizugriff)
        ODER Marker in der Datei (anderer Rechner / Tag-Edit danach)."""
        fp = cls._fingerprint(filepath)
        if fp is None:
            return False
        if index.get(os.path.abspath(filepath)) == fp:
            return True
        return cls._has_marker(filepath)

    @staticmethod
    def _has_mp3gain_tag(filepath: str) -> bool:
        """True, wenn die Datei mp3gains APEv2-Tags traegt. MP3GAIN_MINMAX
        schreibt jeder Lauf (auch 'Keine Änderung'), MP3GAIN_UNDO zusaetzlich
        ein angewendeter Gain (mit mp3gain.exe nachgestellt, 30.09.2026)."""
        try:
            from mutagen.apev2 import APEv2
            tags = APEv2(filepath)
            return "MP3GAIN_MINMAX" in tags or "MP3GAIN_UNDO" in tags
        except Exception:
            return False

    @classmethod
    def gain_applied(cls, filepath: str, index: dict) -> bool:
        """True, wenn das MP3Gain-Modul den Track verarbeitet hat
        (Export-Kriterium). index = _load_analyzed().

        1. Der Track steht unveraendert im Analyse-Gedaechtnis ODER traegt
           den MusicAutomate-Marker (MARKER_KEY, auch von einem anderen
           Rechner) — derselbe Stand, den die MP3Gain-Page als 'Bereits
           analysiert' zeigt.
        2. Der Fingerprint passt nicht mehr, der PFAD ist im Gedaechtnis aber
           bekannt und die Datei traegt mp3gains Tags noch: nach MP3Gain wurde
           nur ein Tag geaendert (Genre korrigiert). Der Gain steckt weiter in
           der Datei, ein zweiter MP3Gain-Lauf waere reine Formsache.

        Bewusst KEIN Nachweis sind die Tags allein: ein Download kann sie
        schon mitbringen (fremder mp3gain-Lauf auf ein anderes Ziel). Nach
        einer Umbenennung ist der neue Pfad unbekannt — dann MP3Gain erneut
        starten (laeuft schnell durch: 'Keine Änderung')."""
        if cls._is_analyzed(filepath, index):
            return True
        return os.path.abspath(filepath) in index and cls._has_mp3gain_tag(filepath)

    def _mark_analyzed(self, index: dict, filepath: str) -> None:
        fp = self._fingerprint(filepath)
        if fp is not None:
            index[os.path.abspath(filepath)] = fp

    def scan(self, directory: str) -> list[dict]:
        """Findet alle MP3-Dateien im Verzeichnis (nicht rekursiv)."""
        results = []
        dirpath = Path(directory)
        if not dirpath.is_dir():
            self._log(t("Verzeichnis nicht gefunden: {dir}").format(dir=directory))
            return results

        index = self._load_analyzed()
        store = self._load_results()
        for f in sorted(dirpath.iterdir()):
            if f.suffix.lower() == ".mp3" and f.is_file():
                size_mb = f.stat().st_size / (1024 * 1024)
                analyzed = self._is_analyzed(str(f), index)
                entry = {
                    "filepath": str(f),
                    "filename": f.name,
                    "size_mb": round(size_mb, 1),
                    "analyzed": analyzed,
                }
                if analyzed:
                    # Messwerte des letzten Laufs (Vorher/Nachher/Anpassung)
                    # fuer die Tabelle — leer, wenn der Lauf vor dieser
                    # Persistenz lag oder die Datei umbenannt wurde.
                    stored = self._stored_result(store, str(f))
                    if stored:
                        entry["last_result"] = stored
                results.append(entry)

        self._log(t("{count} MP3-Dateien gefunden in {dir}").format(count=len(results), dir=directory))
        return results

    def process(
        self,
        files: list[dict],
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        result_cb: Callable[[dict], None] | None = None,
    ) -> dict:
        """
        Hebt jede Datei auf max. Lautstärke ohne Clipping an
        (mp3gain /r /k /d 30 /p).

        result_cb (optional) wird sofort nach jedem Track mit dessen
        Result-Dict aufgerufen — fuer Live-Updates in der GUI, statt erst
        am Ende den gesamten results-Block durchzureichen.

        progress_cb(current, total) zaehlt ERLEDIGTE Dateien: (0, total) vor
        der ersten, danach ein Tick nach jeder Datei.

        Returns dict mit:
          processed: Anzahl erfolgreich verarbeitet
          skipped: Anzahl ohne Headroom (kein Boost mehr moeglich)
          errors: Liste der Fehlermeldungen
          results: Liste mit Detail-Ergebnis pro Datei
          aborted: True, wenn cancel_check den Lauf vorzeitig beendet hat
        """
        if not self.is_available():
            raise FileNotFoundError(
                t("mp3gain.exe nicht gefunden: {path}\nBitte in den Einstellungen den Pfad konfigurieren.").format(
                    path=self._mp3gain_path,
                )
            )

        index = self._load_analyzed()
        store = self._load_results()
        total = len(files)
        processed = 0
        skipped = 0
        already = 0
        errors = []
        results = []
        aborted = False

        # Der Zaehler meldet FERTIGE Tracks: 0/N vor dem ersten, +1 NACH
        # jedem. Bis 10.11.2026 tickte er vor der Arbeit — waehrend der letzte
        # Track noch durch den 2-Pass-Subprozess lief, stand schon "N / N"
        # mit voller Leiste da.
        if progress_cb and total:
            progress_cb(0, total)

        for i, entry in enumerate(files):
            if cancel_check and cancel_check():
                self._log(t("Abgebrochen."))
                aborted = True
                break

            filepath = entry["filepath"]
            filename = entry["filename"]

            # Schon analysiert (Datei seither unveraendert) -> den 2-Pass-
            # mp3gain-Subprozess KOMPLETT ueberspringen. Das ist der
            # Effizienzgewinn bei Re-Runs.
            if self._is_analyzed(filepath, index):
                already += 1
                # Steht der Track NUR im lokalen Gedaechtnis (vor dem Marker
                # normalisiert), Marker nachtragen — sonst bliebe er auf dem
                # einem anderen PC fuer immer "Ausstehend" (Review 13.10.2026).
                # Danach Fingerprint auffrischen; das deckt auch den Fall
                # "per Marker von einem anderen PC erkannt" ab, damit der naechste
                # Scan den schnellen Gedaechtnis-Pfad nimmt.
                if not self._has_marker(filepath):
                    self._write_marker(filepath)
                self._mark_analyzed(index, filepath)
                track_result = {
                    "filepath": filepath,
                    "filename": filename,
                    "status": "already",
                }
                # Gemerkte Messwerte mitgeben (Status bleibt "already") —
                # die Tabelle zeigt dann wieder Vorher/Nachher/Anpassung.
                for k, v in self._stored_result(store, filepath).items():
                    if k != "status":
                        track_result[k] = v
                results.append(track_result)
                self._log(t("{filename}: bereits analysiert — übersprungen").format(filename=filename))
                if result_cb:
                    try:
                        result_cb(track_result)
                    except Exception as cb_err:
                        self._log(t("result_cb Fehler (ignoriert): {err}").format(err=cb_err))
                if progress_cb:
                    progress_cb(i + 1, total)
                continue

            track_result: dict
            try:
                # Erst HIER anmelden — ein schon analysierter Track (oben)
                # wird nicht angefasst und darf im Player weiterlaufen.
                # mp3gain schreibt die Datei um bzw. sie wird per os.replace
                # ersetzt (ansi_safe_path): beides vertraegt keinen Player,
                # der sie offen haelt.
                with exclusive(self.file_claim, filepath):
                    track_result = self._run_mp3gain(filepath)
                results.append(track_result)

                if track_result["status"] == "ok":
                    processed += 1
                    before = track_result.get("before_db")
                    after = track_result.get("after_db")
                    applied = track_result.get("applied_db", 0.0)
                    if before is not None and after is not None:
                        self._log(
                            t("{filename}: {before:.1f} dB -> {after:.1f} dB ({applied:+.1f} dB)").format(
                                filename=filename, before=before, after=after, applied=applied,
                            )
                        )
                    else:
                        self._log(
                            t("{filename}: Gain {applied:+.1f} dB angewendet").format(
                                filename=filename, applied=applied,
                            )
                        )
                elif track_result["status"] == "skipped":
                    skipped += 1
                    self._log(t("{filename}: Keine Änderung noetig").format(filename=filename))
                else:
                    err = track_result.get("error", t("Unbekannter Fehler"))
                    errors.append(f"{filename}: {err}")
                    self._log(t("{filename}: FEHLER - {err}").format(filename=filename, err=track_result.get("error", "?")))

            except Exception as e:
                errors.append(f"{filename}: {e}")
                self._log(t("{filename}: FEHLER - {err}").format(filename=filename, err=e))
                track_result = {
                    "filepath": filepath,
                    "filename": filename,
                    "status": "error",
                    "error": str(e),
                }
                results.append(track_result)

            # Erfolgreich analysiert (Gain angewendet ODER schon am Limit) ->
            # Marker in die Datei (reist mit ihr auf andere Rechner) und
            # merken, damit der naechste Lauf den Track ueberspringt. Der
            # Fingerprint wird NACH Apply + Marker gelesen (beides aendert
            # die Datei). Fehler werden NICHT gemerkt -> naechstes Mal
            # erneut versucht.
            if track_result.get("status") in ("ok", "skipped"):
                self._write_marker(filepath)
                self._mark_analyzed(index, filepath)
                self._remember_result(store, filepath, track_result)
                # Pro Track sichern (winzige JSONs): Fenster-Schliessen
                # terminiert den Worker nach 3 s — ohne das waeren alle
                # Messwerte und Analyse-Marker des Laufs weg (Review
                # 01.11.2026).
                self._save_analyzed(index)
                self._save_results(store)

            if result_cb:
                try:
                    result_cb(track_result)
                except Exception as cb_err:
                    self._log(t("result_cb Fehler (ignoriert): {err}").format(err=cb_err))
            if progress_cb:
                progress_cb(i + 1, total)

        self._save_analyzed(index)
        self._save_results(store)
        return {
            "processed": processed,
            "skipped": skipped,
            "already": already,
            "errors": errors,
            "total": total,
            "results": results,
            # True, wenn der Lauf per Stop endete, bevor alle Dateien dran waren.
            "aborted": aborted,
        }

    def _run_mp3gain(self, filepath: str) -> dict:
        """
        Fuehrt mp3gain pro Datei in zwei Pässen aus:

          1) Analyse mit /o /d 0 (Referenz 89 dB, ohne /r):
             liefert dB gain (Empfehlung Richtung 89 dB) -> Vorher-Lautstärke
             und Max Amplitude (Headroom).
          2) Apply mit /r /k /d 30 /p:
             /d 30 = 119 dB Ziel, durch /k limitiert mp3gain auf das Maximum
             ohne Clipping -> entspricht GUI-Option "max no-clip gain".
        """
        result = {
            "filepath": filepath,
            "filename": Path(filepath).name,
        }

        # mp3gain.exe ist ein ANSI-Programm: Dateinamen mit Zeichen ausserhalb
        # der System-Codepage (z.B. japanisch) kommen als '?' an -> "Can't
        # open ... for reading". Deshalb beide Paesse ueber ansi_safe_path.
        with ansi_safe_path(filepath) as safe_path:
            # --- 1) Analyse-Pass: /o ohne /r, Referenz 89 dB ---
            analyze_cmd = [
                self._mp3gain_path,
                "/c",
                "/o",            # tab-delimited Output
                "/d", "0",       # Ziel = 89 dB Referenz -> dB gain liefert reine Differenz
                safe_path,
            ]
            before_db: float | None = None
            max_amplitude: float | None = None
            try:
                analyze_proc = subprocess.run(
                    analyze_cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=120,
                    **_SUBPROCESS_KWARGS,
                )
                db_gain_to_89, _units, max_amplitude = self._parse_o_output(
                    analyze_proc.stdout
                )
                if db_gain_to_89 is not None:
                    # 89 dB = vorher + db_gain  ->  vorher = 89 - db_gain
                    before_db = MP3GAIN_BASE_DB - db_gain_to_89
            except Exception:
                pass

            # --- 2) Apply-Pass: /r /k mit hohem Ziel -> max no-clip ---
            apply_cmd = [
                self._mp3gain_path,
                "/c",
                "/r",
                "/k",
                "/d", str(APPLY_TARGET_OFFSET),
                "/p",
                safe_path,
            ]
            proc = subprocess.run(
                apply_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                **_SUBPROCESS_KWARGS,
            )

        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()

        if proc.returncode != 0 and proc.returncode != 2:
            # returncode 2 = clipping would occur (but /k limits gain)
            result["status"] = "error"
            result["error"] = stderr or stdout or f"Exit code {proc.returncode}"
            return result

        applied_units = self._parse_applying(stdout)

        if applied_units is None:
            # Apply-Output nicht parsebar -> NICHT mit dem echten No-Op (0)
            # verwechseln. Als Fehler markieren, damit process() es NICHT cached
            # und der Track beim naechsten Lauf erneut versucht wird.
            result["status"] = "error"
            result["error"] = t("mp3gain Apply-Output nicht parsebar")
            return result

        if applied_units == 0:
            # Kein Headroom mehr -> Track ist schon am Limit
            result["status"] = "skipped"
            result["gain_change"] = 0
            result["applied_db"] = 0.0
            result["before_db"] = before_db
            result["after_db"] = before_db
        else:
            applied_db = applied_units * DB_PER_GAIN_UNIT
            result["status"] = "ok"
            result["gain_change"] = applied_units
            result["applied_db"] = applied_db
            result["before_db"] = before_db
            result["after_db"] = (
                before_db + applied_db if before_db is not None else None
            )

        result["max_amplitude"] = max_amplitude
        result["output"] = stdout
        return result

    _RE_APPLYING = re.compile(
        r"applying[^\n]*gain change of\s*(-?\d+)",
        re.IGNORECASE,
    )

    @classmethod
    def _parse_applying(cls, output: str) -> int | None:
        """
        Parst 'Applying mp3 gain change of N to file.mp3...' aus Apply-Output.
        Returns None wenn keine 'Applying'-Zeile gefunden, 0 bei 'No changes...'.
        """
        no_change = False
        for line in output.splitlines():
            lower = line.strip().lower()
            if "no changes" in lower and "necessary" in lower:
                no_change = True
                continue
            m = cls._RE_APPLYING.search(line)
            if m:
                try:
                    return int(m.group(1))
                except ValueError:
                    return 0
        if no_change:
            return 0
        return None

    @staticmethod
    def _parse_o_output(
        output: str,
    ) -> tuple[float | None, int | None, float | None]:
        """
        Parst mp3gain /o tab-delimited Output:
          File\tMP3 gain\tdB gain\tMax Amplitude\tMax global_gain\tMin global_gain
          "path"\t-2\t-3.045\t32767.000000\t152\t78

        Returns (db_gain, mp3_gain_units, max_amplitude).
        Header-Zeile wird uebersprungen.
        """
        for line in output.splitlines():
            line = line.strip()
            if not line or "\t" not in line:
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            if parts[0].strip().lower() == "file":
                continue
            try:
                mp3_units = int(parts[1].strip())
                db_gain = float(parts[2].strip())
                max_amp = (
                    float(parts[3].strip()) if len(parts) > 3 else None
                )
                return db_gain, mp3_units, max_amp
            except (ValueError, IndexError):
                continue
        return None, None, None
