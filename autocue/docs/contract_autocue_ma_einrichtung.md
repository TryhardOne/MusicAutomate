# autocue-ma/1 – Ergänzung: Einrichtung und Lernen

Ergänzt `contract_autocue_ma.md` (bleibt bindend; diese Ergänzung ist rein additiv: neue Befehle,
neue Felder, neue Gründe, ein neuer Exit-Code). Stand 04.12.2026. Verbindlich für autocue und MusicAutomate.
Zahlen in Beispielen sind Beispielwerte.

## 0. Grundregeln für alle neuen Befehle

1. **Kein argparse-Fehler für Aufrufe von MusicAutomate.** Bei `einrichten`, `lernen`, `lernstand`
   ist auf argparse-Ebene nur der Befehlsname Pflicht; jede Option ist dort optional. Fehlt eine
   Pflichtangabe (z. B. `--library`) oder schließen sich Optionen aus, prüft der Handler das NACH dem
   Parsen und schreibt ein Dokument (`aufruffehler`, Exit 2).
   *Begründung:* Die Brücke deutet „Exit 2 ohne Dokument" als „Befehl unbekannt"
   (`nicht_verfuegbar`). Ein argparse-Fehler eines NEUEN autocue sähe
   sonst aus wie ein altes autocue.
2. **`--ergebnis` im Musikordner.** Liegt die `--ergebnis`-Datei in einem geschützten Ordner (`setup.protected`),
   endet schon die argparse-Prüfung (commands/_common.py) mit Exit 2 OHNE Dokument und der Meldung
   „… liegt im Musikordner …". Deshalb darf eine solche Library gar nicht erst eingerichtet
   werden: Abschnitt 3.3 (`library_ungeeignet`). Weil für eine eingerichtete Library nur sie SELBST geschützt
   ist (nicht ihr Elternordner), trifft das nur Libraries, die den Zustandsordner, den Code-Ordner oder den
   Ordner der `--ergebnis`-Datei (den Arbeitsordner der Brücke) ENTHALTEN (z. B. `C:/Users/x` oder `C:/`); `C:/Users/x/Music` ist in Ordnung. Kann einrichtung.json nicht gelesen werden, darf das
   die argparse-Prüfung nie zum Absturz bringen (dann gilt „keine Library").
3. Jeder neue Befehl nimmt `--ergebnis DATEI` und `--json` (add_machine_options). MusicAutomate gibt
   nur `--ergebnis`.
4. Schwere Importe (torch, sklearn, librosa) nur im Handler; `lernstand`, `einrichten` (ohne
   `--pruefen`) und `lernen --abbrechen` importieren sie nie. Hinweis: der CLI-Start selbst braucht
   **numpy und mutagen** (ohne numpy endet `python -m autocue status --ergebnis E` mit
   Exit 1 ohne Dokument: der ImportError kommt schon beim Laden des CLI). Diese beiden
   prüft MusicAutomate selbst, bevor es autocue überhaupt aufruft (Dialog Schritt 2); autocue kann
   ihr Fehlen nicht melden.
5. Ergebnisdokumente der neuen Befehle tragen den Umschlag des Vertrags (`schema`, `format`,
   `reason`, `exit`, `time`, `message`, `host`, `state_dir`) und – wie unten je Befehl – `model`,
   `serato`, `setup`, `features`.

## 1. Neue Umschlagfelder (jedes Dokument, auch von status/vorschlag/zurueck/modell/durchgang)

```json
"features": ["einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1", "geraet/1"],
"setup": {"done": true, "machine": "DJ-LAPTOP", "machine_allowed": true,
          "library_root": "D:/Musik/Library", "library_source": "einrichtung",
          "protected": ["D:/Musik/Library", "C:/Users/owner/Music"], "warning": null}
```

- `features`: Liste der Fähigkeiten dieses autocue, zur Laufzeit aus den erfolgreich
  registrierten Befehlsmodulen gebildet (commands/__init__.py überspringt ein Modul, das nicht
  importiert – dann darf sein Eintrag NICHT erscheinen). Fehlt das Feld: altes autocue.
  Neue Fähigkeiten = neue Einträge; nie umbenennen.
- `setup` (Pflicht ab `setup/1`):
  - `done`: `einrichtung.json` ist lesbar, gültig und gehört zu DIESEM Rechner (`machine` ==
    `state.machine_name()`).
  - `machine`: der Rechnername, wie autocue ihn sieht (`state.machine_name()`).
  - `machine_allowed`: `state.machine_allowed()` (Rechner in ALLOWED_MACHINES ODER `done`; ALLOWED_MACHINES
    kommt aus der Besitzerdatei `besitzer.lokal.json` im Repo-Ordner, ohne sie ist es leer).
  - `library_root`: die WIRKSAME Library-Wurzel (str) oder `null` (keine).
  - `library_source`: `"umgebung"` (AUTOCUE_LIBRARY) | `"einrichtung"` | `"altvorgabe"` (nur
    Rechner aus ALLOWED_MACHINES, nur mit Besitzerdatei) | `null`.
  - `protected`: die Ordner, in denen autocue keine eigenen Dateien anlegt (Ergebnisdateien, Sicherungen),
    Liste von str (Stand 04.12.2026): Stammt die Library aus `einrichtung.json`, ist es die
    Library SELBST (nicht ihr Elternordner); stammt sie aus `AUTOCUE_LIBRARY` oder der Altvorgabe, ist es
    ihr Elternordner. Dazu kommt, wenn es eine Besitzerdatei gibt, der Musikordner der Altvorgabe (Elternordner
    von `DEFAULT_LIBRARY_ROOT`) – auch auf einem nicht eingerichteten Rechner; ohne Besitzerdatei fehlt er. Die Liste ist also nie garantiert leer; Leser werten sie nur zur
    Anzeige aus und setzen weder Länge noch Reihenfolge voraus.
  - `warning`: deutscher Text, wenn `einrichtung.json` vorhanden, aber unbrauchbar ist (kaputt,
    anderer Rechner) – sonst `null`. Eine kaputte Datei ist NIE ein Abbruchgrund: `done=false`.
- **Leser-Regel MusicAutomate:** Fehlt `setup` (altes autocue), gilt „Freigabe unbekannt": kein
  Einrichtungs-Hinweis; Exit 7 eines Schreibversuchs bleibt dann der einzige Hinweis.
  „Nicht eingerichtet" zeigt MusicAutomate NUR bei `setup.machine_allowed == false` (nicht bei
  `done == false`: ein Rechner aus `ALLOWED_MACHINES` der Besitzerdatei ist ohne Einrichtungsdatei freigegeben).
- Exit 7 heißt (so auch im Vertrag): „dieser Rechner ist für autocue nicht eingerichtet
  (freigegeben): keine Schreibvorgänge, kein Ledger, kein Lernen".

### `model` ohne Modell (Änderung der Bedeutung, rückwärtsverträglich)

Gibt es kein brauchbares Modell (kein Werksmodell, kein aktiver Stand), dann überall:
`"model": {"available": false, "version": null, "created": null, "warning": "<deutscher Text>"}`.
`status` und `modell` (anzeigen/liste) enden dabei mit **Exit 0**, nicht 4. Exit 4 bleibt den
Befehlen, die das Modell LADEN (vorschlag, info).

### `model.named` (neu, additiv)
`"model": {…, "named": {"last 32": 400, "last 24": 120, "last 16": 80}}` – wie viele Lernbeispiele je
benannter End-Cue-Klasse das AKTIVE Modell gesehen hat (aus `version.json` des Stands; beim Werksmodell aus
dessen Angaben, sonst weggelassen). Fehlt das Feld oder ist eine Klasse 0, kennt das Modell sie nicht.
MusicAutomate braucht das für den Hinweis „kein »last 32« gesetzt": er erscheint nur, wenn das Modell die Klasse
kennt. Fehlt `named` (altes autocue), gilt: Modellversion beginnt mit `werk-` → kennt „last 32".

### `model.path` in `vorschlag` (additiv)
Nach dem Laden des Modells trägt das `model`-Objekt von `vorschlag` zusätzlich `"path": "<Ordner des geladenen
Modells>"` (absolut). Vor dem Laden bzw. ohne ladbares Modell fehlt das Feld. MusicAutomate liest es nicht.

## 2. Exit-Codes und Gründe – neue Zeilen

| exit | reason | Befehle | Bedeutung |
|---|---|---|---|
| 0 | `ok` | alle | erledigt / gestartet |
| 0 | `nicht_faellig` | lernen --auto | nichts zu tun (ohne Lernstufe immer) |
| 0 | `gpu_belegt` | lernen --auto | (reserviert, wird ohne Lernstufe nicht gesendet) |
| 2 | `aufruffehler` | alle | auch fehlende `--library`, keine/mehrere Aktionen bei `lernen` |
| 5 | `sperre_belegt` | einrichten | ein Schreiblauf hält die Schreibsperre länger als 10 s |
| 5 | `laeuft_schon` | lernen --neu/--auto, einrichten | ein Lernlauf hält train.lock; `pid`, `run` im Dokument |
| 6 | `ledger_fehler` | einrichten, lernen | Zustandsordner nicht beschreibbar / Ledger unbrauchbar |
| 7 | `maschine_nicht_freigegeben` | lernen --neu/--auto | Rechner nicht eingerichtet (Zustandsordner nicht lesbar: `ledger_fehler` 6 mit dem Text von lernstand; ebenso `vorschlag --schreiben` und `zurueck`) |
| **8** | `voraussetzung_fehlt` | lernen --neu | Pakete/ffmpeg fehlen (`missing`) |
| **8** | `nicht_unterstuetzt` | einrichten, lernen --neu | kein Windows (unter pytest übersteuerbar, s. 7) |
| **8** | `library_fehlt` | einrichten, lernen --neu | Ordner existiert nicht / keine Library eingerichtet |
| **8** | `library_ungeeignet` | einrichten | die Library enthält Zustandsordner, Code-Ordner oder `--ergebnis` |
| **8** | `fremd_beschrieben` | einrichten | die Library gehört einem anderen Rechner (3.3, Punkt 4a) |

Exit 8 = „Vorbedingung nicht erfüllt: nichts gestartet, nichts geändert". Begründung:
0–7 sind belegt; 1 hieße „Fehler", 2 ohne Dokument „unbekannt". Ein Leser ohne Kenntnis von 8 hat
das Dokument und nimmt dessen `reason` (Vertrag: Dokument vor Exit-Code). Brücke: EXIT_REASONS[8] =
`voraussetzung_fehlt` (nur für den Fall ohne Dokument).
`nicht_faellig` kommt mit Exit 0 (nichts zu tun ist kein Fehler).
`lernen --abbrechen` meldet NIE `abgebrochen`/`stopdatei` als reason: die Brücke macht daraus ohne
eigenen Abbruch einen Fehler.
`REASONS` in commands/_common.py enthält alle Gründe des Vertrags und dieser Ergänzung (19 Namen).

## 3. `einrichten`

### 3.1 Aufruf
```
autocue einrichten --pruefen --library DIR [--ergebnis E] [--json]
autocue einrichten --library DIR [--ergebnis E] [--json]
```
Ein Format für beide: `"format": "autocue-einrichten/1"`, Feld `"action": "pruefen" | "einrichten"`.

### 3.2 `--pruefen` (nur lesend; geschrieben werden nur Caches im Zustandsordner)
Caches (Stand 04.12.2026): der Scan-Cache (`cache/scan.jsonl`) und – NUR wenn ein Ledger mit
Einträgen vorhanden ist, deren Audio-Prüfsumme noch nicht gespeichert ist – der Prüfsummen-Cache
(`cache/digests.jsonl`). Ohne Ledger entsteht nur der Scan-Cache.
Mit Ledger liest die Prüfung auch die Dateien, auf die das Ledger zeigt – auch außerhalb von `--library` –, nur
lesend: der Durchgang ohne Eintrag (`corrections.run_pass`, `append=False`) vergleicht jede davon mit dem Ledger und
bildet ihre Audio-Prüfsumme (daran erkennt die Auswahl umbenannte Tracks und Kopien von Tracks, die autocue
beschrieben hat); ihre Tag-Daten und Prüfsummen landen in den beiden Caches.
Vorbedingungen: keine (jeder Rechner, auch während eines Lernlaufs, auch wenn Serato läuft).
Fortschritt: zuerst `{"event":"phase","name":"liste"}` (Dateien zählen), dann je MP3
`{"event":"progress","n":i,"total":N,"path":"…"}` (Vertragsform; die Brücke liest nur `n`,`total`),
kein weiteres Ereignis am Ende.
Scan-Cache: alle 500 Dateien und am Ende gespeichert (ein Abbruch durch MusicAutomate
tötet den Prozess – ohne Zwischenspeichern begänne jeder neue Versuch von vorn).

```json
{"schema":"autocue-ma/1","format":"autocue-einrichten/1","action":"pruefen","reason":"ok","exit":0,
 "time":"…","host":"DJ-LAPTOP","state_dir":"C:/Users/x/AppData/Local/autocue",
 "features":["einrichten/1","lernen-neu/1","lernstand/1","setup/1"],
 "setup":{"done":false,"machine":"DJ-LAPTOP","machine_allowed":false,"library_root":null,
          "library_source":null,"protected":["C:/Users/owner/Music"],"warning":null},
 "model":{"available":false,"version":null,"created":null,"warning":"Kein Modell"},
 "serato":{"running":false,"processes":[]},
 "environment":{"python":"3.13.7","platform":"win32","supported":true,"ffmpeg":true,
                "cpus":8,"ram_bytes":17000000000,"free_bytes":123456789,"missing":[]},
 "library":{"root":"D:/Musik/Library","exists":true,"protected":["D:/Musik/Library","C:/Users/owner/Music"],"suitable":true,
            "problem":null,"mp3":5000,"grid":4200,"cued":900,"examples":850,"tool_only":0,
            "excluded":30,"unreadable":3,
            "cues":5400,"cues_reachable":5100,
            "cues_unreachable":{"off_bar":250,"outside":30,"duplicate_bar":20},
            "cues_per_track":6.0,
            "named":{"last 32":400,"last 24":120,"last 16":80},
            "cue_names_top":[["last 32",400],["drop",180]],
            "other_audio":{"flac":120,"m4a":4},
            "folders":{"Techno":600,"House":250}},
 "minimum":{"examples":7,"source":"<deutscher Satz zur Herleitung>"},
 "ready":true,"problems":[],
 "files":[]}
```
- `environment`: OHNE schwere Importe ermittelt. `missing` = Namen der Pakete aus den Abhängigkeiten von
  autocue (pyproject), die `importlib.util.find_spec` nicht findet, plus `"ffmpeg"`, wenn `shutil.which("ffmpeg")`
  nichts findet. Dieselbe Funktion benutzt `lernen --neu` für `voraussetzung_fehlt`. `free_bytes` = freier Platz
  auf dem Laufwerk des Zustandsordners. Ob eine Grafikkarte genutzt wird, steht nie hier (torch wird für die
  Prüfung nicht importiert): Die Frage „würde ein Lernlauf JETZT die Grafikkarte nutzen?" beantwortet der eigene
  Befehl `geraet` (3.4); im laufenden Lernlauf steht es in `learning.device`.
- `environment.ram_bytes`: Arbeitsspeicher des Rechners (int oder `null`, wenn nicht ermittelbar) – reine Angabe,
  keine Schwelle. `missing` nennt genau die Pakete, die autocue WIRKLICH importiert (numpy, scipy, scikit-learn,
  joblib, threadpoolctl, mutagen, torch); librosa gehört nicht dazu (die eine Filterbank, für die es gebraucht
  wurde, liegt als Ressource bei).
- `library` – was die Zahlen bedeuten (autocue lernt NUR aus MP3s und nur, WO auf einem Taktanfang von Seratos
  Raster ein Hot Cue sitzt, plus die Namen „last 32/24/16"):
  - `mp3` MP3-Dateien; `grid` davon mit Serato-Raster; `cued` davon mit mindestens einem Hot Cue; `unreadable`
    nicht lesbare – diese vier zählen ALLE MP3s der Library; `excluded` zählt alle MP3s in ausgeschlossenen Ordnern
    (Genre-Ordner `samples` auf jedem Rechner, die Ordner aus `OWNER_EXCLUDED_FOLDERS` der Besitzerdatei nur auf
    einem Rechner aus `ALLOWED_MACHINES`;
    Groß-/Kleinschreibung, Leerzeichen, „-" und „_" zählen nicht);
  - `cues` Hot Cues der KANDIDATEN (Tracks mit Raster und Cues, nicht ausgeschlossen, nicht `tool_only`);
    `cues_reachable` davon „erreichbar" = auf einem Taktanfang des Rasters (genau die Regel des Trainings:
    `dataset.label_cues`); `cues_unreachable` der Rest nach Grund; auch `named` und `cue_names_top` zählen über die
    Kandidaten;
  - `examples` **Lernbeispiele** = Tracks mit Raster und mindestens EINEM erreichbaren Cue, nicht in einem
    ausgeschlossenen Ordner, nicht „nur Auto-Cues" (`tool_only`: Tracks, deren Cues autocue selbst geschrieben hat
    und die der Nutzer nicht korrigiert hat; vorsichtshalber auch Tracks eines zurückgenommenen Laufs und Tracks mit
    ersetztem Audio – das kostet höchstens Beispiele). Erkannt wird das NUR über das Ledger dieses Rechners: ohne
    Ledger gelten alle Cues als Handarbeit, ebenso Cues fremder Werkzeuge. Dieselbe Funktion (`autocue/trainset.py`)
    wählt später die Tracks des Lernlaufs aus;
  - `cues_per_track` mittlere Zahl erreichbarer Cues je Lernbeispiel (`null`, wenn es keine Lernbeispiele gibt); `cue_names_top` die häufigsten Cue-Namen
    (höchstens 6; daran erkennt der Nutzer Cues fremder Werkzeuge); `other_audio` Dateien anderer Formate nach
    Endung (nur gezählt, nie gelesen) – sie bleiben außen vor.
- `ready` = `environment.supported` ∧ `missing == []` ∧ `library.exists` ∧ `library.suitable` ∧
  `library.examples >= minimum.examples`. `problems`: Liste der Namen, die `ready` verhindern. Zwei Namen
  erscheinen NUR hier (nie als `reason`, weil die Prüfung selbst erfolgreich war): `zu_wenig_beispiele` und –
  genauer, wenn es eigentlich genug Kandidaten gäbe (Tracks mit Raster und Cues, nicht ausgeschlossen, nicht
  `tool_only`, mindestens `minimum.examples`), aber zu wenige davon erreichbare Cues haben – `cues_nicht_auf_takt`.
  Alle Namen, die in `problems` stehen können: `nicht_unterstuetzt` (Plattform), `voraussetzung_fehlt` (Pakete oder
  ffmpeg, Einzelheiten in `environment.missing`), `library_fehlt`, `library_ungeeignet`, `fremd_beschrieben`,
  `zu_wenig_beispiele`, `cues_nicht_auf_takt`.
- Fehlt der Ordner oder ist er ungeeignet (`library_fehlt`, `library_ungeeignet`, `fremd_beschrieben`), wird NICHT
  gescannt: alle Zahlen in `library` sind 0, `cues_per_track` ist `null`, und `zu_wenig_beispiele` erscheint dann
  nicht zusätzlich.
- `reason` ist `ok` (Exit 0), auch wenn `ready=false`. Nur ein Aufruffehler (2) oder ein
  unbrauchbarer Zustandsordner (6) beenden anders.
- `minimum.examples`: 7 (hergeleitet und für 1 bis 40 Tracks nachgemessen: die kleinste Zahl, bei
  der die Aufteilung des Lernlaufs mindestens 2 zurückgehaltene Tracks und Trainingstracks aus mindestens 2 Folds
  ergibt – für EINE Genre-Gruppe mit verschiedenen Songs). Es ist eine technische Untergrenze, keine Aussage über
  Qualität; der Lernlauf prüft seine ECHTE Aufteilung selbst und endet sonst mit `zu_wenig_beispiele`.
  `minimum.source` ist ein deutscher Satz zur Herkunft (nur zur Diagnose; MusicAutomate zeigt ihn nicht an, sondern
  seinen eigenen, übersetzbaren Text).
- Zeitverhalten: nicht gemessen; abhängig von Library-Größe und Laufwerk. MusicAutomate setzt
  KEIN Gesamtzeitlimit, sondern bricht nur auf Wunsch ab (cancel_check; Abwürgen ist sicher: nur
  gelesen, Cache wird atomar ersetzt).

### 3.3 `einrichten --library DIR` (schreibt `<Zustandsordner>/einrichtung.json`, atomar)
Vorbedingungen und Reihenfolge der Prüfungen:
1. `--library` fehlt → `aufruffehler` 2.
2. kein Windows → `nicht_unterstuetzt` 8.
3. Ordner fehlt → `library_fehlt` 8.
4. die Library enthält den Zustandsordner, den Code-Ordner oder die `--ergebnis`-Datei →
   `library_ungeeignet` 8 (Text nennt den Grund). Beispiel: Library `C:/Users/x` enthält
   `%APPDATA%/MusicAutomate/autocue` (Arbeitsordner der Brücke) – danach schlüge jeder Aufruf mit Exit 2 ohne
   Dokument fehl.
4a. die Library gehört einem anderen Rechner → `fremd_beschrieben` 8: auf einem Rechner AUSSERHALB von
   `ALLOWED_MACHINES` ist die Library die Altvorgabe (`DEFAULT_LIBRARY_ROOT`) oder liegt darin; ohne Besitzerdatei
   gibt es keine Altvorgabe und diese Prüfung entfällt. (So bleibt die Altvorgabe
   auf jedem anderen Rechner gesperrt. Je Library darf nur EIN Rechner schreiben,
   weil das Protokoll „welche Cues stammen von autocue" je Rechner geführt wird.) `--pruefen` meldet denselben Fall
   als `library.suitable=false`, `library.problem` = Text, `problems` enthält `fremd_beschrieben`.
5. Lernlauf läuft → `laeuft_schon` 5 (die laufende Library bleibt sonst unklar).
6. Schreibsperre (write.lock) binnen 10 s nicht frei → `sperre_belegt` 5 (ein
   laufendes `vorschlag --schreiben` hat die alte Library schon gelesen).
7. Zustandsordner nicht beschreibbar → `ledger_fehler` 6.
Wirkung: `einrichtung.json` = `{"schema":"autocue-einrichtung/1","machine":…,"library_root":…,
"created":…,"updated":…}`; ein zweiter Aufruf ändert nur `library_root`/`updated`. Modelle, Ledger,
Caches bleiben. Serato darf laufen (keine Musikdatei wird berührt).
Dokument: Umschlag + `action:"einrichten"`, `setup` (NACH dem Schreiben), `changed: bool`,
`previous_library_root: str|null`. Zeitverhalten: unter 1 s plus Sperrwartezeit (≤ 10 s);
MusicAutomate-Zeitlimit LEARNING_TIMEOUT_S (60 s) reicht.

### 3.4 `geraet` (neu, additiv; Fähigkeit `geraet/1`) – „würde ein Lernlauf JETZT die Grafikkarte nutzen?"
Stand 04.12.2026: Training ohne Grafikkarte wird nicht empfohlen; der Einrichtungsdialog
muss das ausdrücklich sagen und deshalb VOR dem Start wissen, womit gerechnet würde.
```
autocue geraet [--ergebnis E] [--json]
```
Nur lesend: schreibt nichts, hält keine Sperre, braucht keine Einrichtung, läuft auf jedem Rechner und Betriebssystem,
auch während eines Lernlaufs und während Serato läuft. Importiert torch (dauert Sekunden; direkt nach einer
Installation kann es deutlich länger dauern) – Zeitlimit der Brücke 180 s, Abwürgen ist unschädlich.
```json
{"schema":"autocue-ma/1","format":"autocue-geraet/1","reason":"ok","exit":0,
 "time":"…","host":"…","state_dir":"…","features":[…],"setup":{…},"model":{…},"serato":{…},
 "device":"cuda","problem":null,"detail":null,
 "torch":"2.15.0+cu132","cuda_build":"13.2",
 "gpu":{"name":"NVIDIA Testkarte 12 GB","memory_bytes":12884901888,"capability":"8.9"}}
```
- `device`: `"cuda"` genau dann, wenn torch importierbar ist, `torch.cuda.is_available()` gilt UND eine winzige
  Rechnung auf der Karte gelingt (kleinen Tensor auf das Gerät legen, eine Matrixmultiplikation, Ergebnis
  zurücklesen – das fängt Karten ab, die die installierte torch-Variante nicht mehr unterstützt); sonst `"cpu"`;
  `null`, wenn torch gar nicht importierbar ist.
- `problem` (`null` genau bei `device == "cuda"`): `torch_fehlt` | `kein_cuda_build` (installiert ist die
  CPU-Variante: `torch.version.cuda is None`) | `keine_karte` (Variante mit Grafikkarten-Unterstützung, aber
  `is_available()` ist falsch: keine NVIDIA-Karte oder Treiber fehlt/zu alt) | `karte_nicht_nutzbar`
  (`is_available()` gilt, die Proberechnung scheitert: Karte zu alt für diese Variante, Treiberfehler) |
  `karte_voll` (die Proberechnung scheitert, weil der Grafikspeicher nicht reicht – erkannt mit
  derselben Prüfung wie der Rückfall im Training, `autocue.device.card_out_of_memory`; z. B. belegt ein anderes
  Programm, etwa ein Spiel, den Speicher gerade: Dann ist die Karte nutzbar, sobald es beendet ist. `device` ist
  `"cpu"`. Nicht zu verwechseln mit `speicher_reicht_nicht` aus Abschnitt 5, das nur ein Lernlauf meldet, der mit
  der Karte rechnet).
  `detail`: die Meldung von torch dazu, eine Zeile, höchstens 300 Zeichen, sonst `null`.
- `torch`: Versionstext oder `null`; `cuda_build`: `torch.version.cuda` oder `null`; `gpu`: `null`, solange
  `is_available()` falsch ist, sonst Name, Speicher in Bytes und Compute Capability („major.minor") der ERSTEN
  Karte (nur sie wird benutzt). `gpu` ist auch bei `karte_voll`
  und `karte_nicht_nutzbar` `null`, wenn schon das Lesen dieser Kartendaten scheitert (es gehört zur Proberechnung);
  bei `device` `"cpu"` darf MusicAutomate `gpu` also nie als gesetzt voraussetzen.
- `reason` ist immer `ok` (Exit 0); nur ein Aufruffehler endet mit 2.
- Beispielwerte (erfunden; als Testdaten, siehe `autocue/tests/test_device.py`): `torch`
  `"2.11.0+cu128"`, `cuda_build` `"12.8"`, `gpu.name` `"NVIDIA Testkarte 16 GB"`, `gpu.capability` `"12.0"`
  (`torch.cuda.get_device_capability(0)` = `(12, 0)`), `gpu.memory_bytes` `17179869184`. Der ganze Aufruf
  (`import torch` + diese Abfragen) dauerte, an einer aktuellen Karte gemessen, gut 1 s bei leerlaufendem
  Rechner; der erste Aufruf nach einem Neustart ist nicht gemessen.
- Gemessen an einer aktuellen Karte (Windows, ohne andere Last; die Grenzen
  setzte ein Prüfprogramm über `torch.cuda.set_per_process_memory_fraction` bzw. ein zweites Programm, das den
  Grafikspeicher füllte; Library 40 Tracks, kein Modell eingeschaltet):
  1. `karte_voll` meldet die Prüfung, wenn der EIGENE Prozess keinen Grafikspeicher bekommt (Grenze 1 MiB:
     `device` `"cpu"`, `problem` `"karte_voll"`, 1,65 s). Füllt dagegen ein ANDERES Programm die Karte (gemessen
     bei etwa drei Vierteln und bei fast ganz belegter Karte; torch meldete zuletzt noch 63 MiB frei), meldet sie
     unter Windows weiter `"cuda"` ohne `problem`, und die Proberechnung gelingt (2,3 s und 2,0 s): eine von einem
     anderen Programm gefüllte Karte erkennt die Prüfung dort NICHT (die Ursache ist nicht untersucht). Wie ein
     Lernlauf auf einer so gefüllten Karte rechnet, ist nicht gemessen.
  2. Rückfall im Training (Abschnitt 5, `speicher_reicht_nicht`): mit Grenze 32 MiB von Anfang an rechneten crnn
     (74 s) und structnet (15 s) je einmal auf der CPU neu; `device` blieb `"cuda"`, der Lauf endete mit
     `"uebernommen"` nach 107 s (ohne Grenze 24 bis 51 s), `last.message` hatte 272 Zeichen (der Wortlaut des
     Beispiels in Abschnitt 5).
  3. Rückfall in der Bewertung: mit Grenze 1 MiB erst ab der Bewertung trat er NICHT ein – die Bewertung brauchte
     keinen neuen Grafikspeicher (torch lehnt nur Anforderungen ab, die einen neuen Block brauchen); der Lauf
     endete nach 30 s mit `device` `"cuda"` ohne `device_problem`. Dieser Weg ist an einer echten Karte unbelegt.
  4. Grenze 1 MiB von Anfang an: `device` `"cpu"`, `device_problem` `"karte_voll"`, 106 s; im laufenden Objekt
     stand während „merkmale“ und am Anfang von „training“ `device: null`, etwa 6 s nach Beginn der Trainingsphase
     `"cpu"`. `last.message` nennt die Karte in diesem Fall nicht (der Grund steht nur in `device_problem`); der
     Prozess hielt trotz Rechnung auf der CPU etwa 430 MiB auf der Karte.
- DIESELBE Funktion entscheidet das Gerät des Lernlaufs (`lernen --neu`); `--cpu` dort übersteuert sie. So können
  Dialog und Lauf nicht auseinanderlaufen. `learning.device_problem` (Abschnitt 5) trägt denselben Wert.

## 4. `lernen`

### 4.1 Aufruf (genau EINE Aktion; keine oder mehrere → `aufruffehler` 2 MIT Dokument)
```
autocue lernen --neu [--cpu] [--ergebnis E] [--json]
autocue lernen --auto [--ergebnis E] [--json]
autocue lernen --abbrechen [--ergebnis E] [--json]
autocue lernen --lauf ID                       (intern: das abgekoppelte Kind)
```
Format `"autocue-lernen/1"`, Feld `"action": "neu"|"auto"|"abbrechen"`.
MusicAutomate gibt `--cpu` hier NICHT (Ausnahme von der Vertragsregel „--cpu bei jedem
Befehl, der das Modell lädt": `lernen` lädt kein Produktionsmodell, und `--cpu` verböte die
Grafikkarte, die der Lernlauf nutzen will).

### 4.2 `lernen --neu`
Prüfungen (Reihenfolge): Aufruf (2) → Plattform (`nicht_unterstuetzt` 8) → Freigabe (7; Zustandsordner nicht lesbar: 6) → Library
eingerichtet und vorhanden (`library_fehlt` 8) → Lernlauf läuft (`laeuft_schon` 5, mit `pid`, `run`
aus `train.lock.info`; das Feld `run` trägt der Lernlauf selbst dort ein – dieselbe Angabe liest `einrichten` für
sein `laeuft_schon`) → Pakete/ffmpeg (`voraussetzung_fehlt` 8 + `missing`) → Start.
Serato wird beim Lernen NICHT geprüft (der Lauf liest nur; eine Datei, die sich gerade nicht lesen lässt, zählt
als übersprungene Datei). `serato_laeuft` gibt es bei `lernen` nicht.
Der Elternprozess scannt die Library NICHT (ein kalter Tag-Scan passt nicht in die 60 s
der Brücke; nicht gemessen, aber proportional zur Library). Die Mindestmenge prüft das Kind als
ersten Schritt; zu wenig → `last.result:"fehler"`, `last.reason:"zu_wenig_beispiele"`. Der Dialog
startet `lernen --neu` ohnehin nur nach `einrichten --pruefen` mit `ready=true`.

Start: Lauf-ID `run` = `JJJJMMTT-HHMMSS` (Elternprozess), Ordner `<Zustandsordner>/train/runs/<run>/`.
Kind: `<python> -P -B -m autocue lernen --lauf <run>`, abgekoppelt. Windows-Flags: `CREATE_NO_WINDOW |
CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS`, dazu `CREATE_BREAKAWAY_FROM_JOB` mit Rückfall ohne, wenn der
Start damit scheitert. AUSDRÜCKLICH NICHT `DETACHED_PROCESS`: damit hätte das Kind gar keine Konsole, und seine
Arbeiter-Prozesse (multiprocessing) öffneten sichtbare Konsolenfenster. `stdin=DEVNULL`, `close_fds=True`,
stdout/stderr → `<run>/lauf.log` (nie die Pipe der Brücke erben), Arbeitsordner = Laufordner
(nie der Code-Ordner), Umgebung = die des Elternprozesses PLUS ausdrücklich
`AUTOCUE_STATE_DIR=<aufgelöster Zustandsordner>` und `PYTHONDONTWRITEBYTECODE=1` (das Kind
darf nie einen anderen Zustandsordner sehen als der Elternprozess).
**`ok` heißt: das Kind hält train.lock.** Der Elternprozess wartet höchstens 20 s, bis
`train/status.json` `run == <run>` und `state == "laeuft"` zeigt (das Kind schreibt das erst NACH
dem Sperren). Kommt es nicht: Kind schon beendet → Grund aus dessen status.json (`fehler` 1);
Sperre von einem anderen Lauf belegt → `laeuft_schon` 5. So startet ein Doppelklick nie zwei Läufe
und `pid` ist die des Kindes.

```json
{"schema":"autocue-ma/1","format":"autocue-lernen/1","action":"neu","reason":"ok","exit":0,
 "time":"…","host":"…","state_dir":"…","features":[…],"setup":{…},"model":{…},
 "serato":{"running":false,"processes":[]},
 "run":"20261204-101500","pid":4242,"log":"C:/…/autocue/train/runs/20261204-101500/lauf.log",
 "missing":[],"learning":{…wie lernstand…},"files":[]}
```
Zeitverhalten: Elternprozess ≤ 20 s + Start (auf einem Testrechner gemessen: CLI-Start 0,4–0,5 s; unter Windows
nicht gemessen). MusicAutomate: Zeitlimit 60 s, kein cancel_check. Der Elternprozess
macht nach dem Start nichts Langsames mehr (ein Zeitlimit-kill_tree /T träfe sonst das Kind).

Kind (`--lauf`): nimmt train.lock mit 10 s Wartezeit (ein gleichzeitiges Sperr-Probing von
`lernstand` darf den Start nicht scheitern lassen); scheitert die Sperre → beendet sich OHNE
status.json anzufassen. Phasen und Ende siehe 5. Der Lauf schreibt AUSSCHLIESSLICH unter
`<Zustandsordner>/train/` (Laufordner, eigener Merkmals-Cache `train/features/`) und `<Zustandsordner>/models/`
(neuer Stand) – nie in die Datenwurzel, nie in die Library, nie ins Ledger. Er braucht deshalb weder die
Schreibsperre noch das Ledger und stört kein laufendes „Cues setzen".

**Aktivieren: NIE von selbst.** Jeder fertig gebaute Stand wird als `accepted` committet und bleibt INAKTIV
(`last.activated = false`, bis dieser Stand einmal eingeschaltet war – Abschnitt 5). Aktiv wird er erst, wenn der Nutzer nach
dem Blick auf die Qualitätszahlen „Modell verwenden" wählt → Befehl `modell --verwenden <version>`
(mit Rechnerfreigabe, Schreibsperre und Ledger-Ereignis). Gründe: (1) ohne Lernstufe gibt es keinen fairen
Vergleich mit einem schon aktiven Modell (ein aktives Modell, etwa das Werksmodell, wäre sonst mit einem Klick ersetzt);
(2) bei kleinen Libraries sind die zurückgehaltenen Tracks zu wenige für eine automatische Entscheidung – eine
Schwelle dafür wäre geraten; (3) ein abgelehnter Stand ließe sich über die Registry nie mehr einschalten.
Ein Modell wird aus 80 % der Lernbeispiele gebaut und auf den übrigen 20 % bewertet; GENAU dieses Modell wird
committet (kein zweiter Fit auf allen Tracks) – die Qualitätszahl gilt also für das ausgelieferte Modell.

### 4.3 `lernen --auto`
Prüfungen: Freigabe (7) → läuft schon (`laeuft_schon` 5) → sonst `nicht_faellig` 0. Startet nie.

### 4.4 `lernen --abbrechen`
Keine Freigabeprüfung (legt nur eine Datei im Zustandsordner an). Läuft ein Lauf: Stoppdatei
`<Zustandsordner>/train/runs/<run>/stop` anlegen (je Lauf, damit eine liegengebliebene
Stoppdatei nie den NÄCHSTEN Lauf beendet), `reason:"ok"`, `stop_requested:true`, `run`, `pid`.
Läuft keiner: `reason:"ok"`, `stop_requested:false`, `message:"Es läuft kein Lernlauf."`.
Das Kind prüft die Stoppdatei zwischen Tracks, zwischen Modell-Komponenten, zwischen den Epochen der beiden
neuronalen Komponenten und vor dem Committen (ein Abbruch soll auch bei einem stundenlangen Lauf ohne
Grafikkarte nach höchstens einer Epoche greifen). Bis zum Halt meldet
`lernstand` `state:"laeuft"` mit `stop_requested:true`.

## 5. `lernstand` und das `learning`-Objekt (auch in `status`, `lernen`)

`autocue lernstand [--ergebnis E] [--json]` → `"format":"autocue-lernstand/1"`, Grund immer `ok`
(Exit 0) außer `ledger_fehler` 6 bei unlesbarem Zustandsordner. Liest nur `train/status.json`,
`train.lock` (Probe ohne `.info` zu schreiben, ohne Wartezeit) und die Registry; kein Scan, kein
torch. Schreibt NIE (auch den toten Lauf nicht: der wird bei jedem Lesen neu erkannt und vom
nächsten Lauf in `last` übernommen). Zeitverhalten: wie status-Start (auf einem Testrechner 0,4–0,5 s gemessen,
unter Windows nicht gemessen); Zeitlimit der Brücke 60 s.
Das Objekt steht unter dem Schlüssel `learning` (wie in status; so liest es
autocue_bridge.learning_of zuerst und so liefert es die Attrappe tests/fake_autocue).

```json
"learning": {
  "state": "laeuft", "auto": false,
  "trusted_new": 0, "threshold": null, "due": false,
  "pid": 4242, "run": "20261204-101500", "stop_requested": false, "device": "cpu",
  "phase": "merkmale", "phase_n": 2, "phase_total": 5, "unit": "tracks",
  "done": 312, "total": 850, "detail": null, "started_at": "2026-12-04T10:15:00+01:00",
  "phase_started_at": "2026-12-04T10:16:10+01:00", "eta_s": null,
  "log": "C:/…/train/runs/20261204-101500/lauf.log",
  "last": {"run": "20261201-200000", "finished_at": "…", "result": "uebernommen",
           "reason": null, "activated": false, "version": "v-20261201-2214",
           "message": "Neues Modell aus 680 Tracks gebaut (noch nicht aktiv).",
           "examples": 850, "trained": 680, "held_out": 170,
           "named": {"last 32": 400, "last 24": 120, "last 16": 80},
           "skipped_files": 3, "device": "cpu", "device_problem": "keine_karte", "duration_s": 5400,
           "phases_s": {"scan": 40, "merkmale": 1900, "training": 3300, "bewertung": 150, "speichern": 10},
           "active_before": {"version": "v-20261120-0915",
                             "quality": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "n_tracks": 150}},
           "quality": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "n_tracks": 170, "n_cues": 1020,
                       "proposed_per_track": 5.1, "cues_per_track": 6.0,
                       "baseline": {"precision": 0.0, "recall": 0.0, "f1": 0.0},
                       "delta_f1": {"value": 0.0, "ci_low": 0.0, "ci_high": 0.0}}}}
```
- `state`: `"laeuft"` (train.lock belegt) | `"bereit"` (sonst). `"fertig"` und
  `"pausiert"` werden in dieser Fassung nicht gesendet (Leser müssen sie weiter verstehen);
  `"fehler"` NUR, wenn der Lernzustand selbst unlesbar ist (status.json kaputt). Der Ausgang eines
  Laufs steht in `last` – sonst stünde die rote Anzeige „Lernen fehlgeschlagen" in MusicAutomate
  dauerhaft da (MusicAutomate zeigt `state == "fehler"` ohne Frist, einen gescheiterten `last` nur 7 Tage).
- Toter Lauf (status.json sagt `laeuft`, Sperre frei): `state:"bereit"`, `last` = dieser Lauf mit
  `result:"fehler"`, `reason:"unterbrochen"`, `message:"Lernlauf wurde unterbrochen"`.
- `auto`: `false` = es gibt keine automatische Lernstufe. Dann `threshold:null`,
  `due:false`, `trusted_new:0`. MusicAutomate zeigt bei `auto:false` KEIN „Lernen: n von 100".
- `device`: `"cuda"` | `"cpu"` | `null` (vor der ersten Trainingsphase unbekannt). `device_problem` (im laufenden
  Objekt und in `last`; optional zu lesen): `null` bei `cuda`, sonst der Grund wie `problem` in 3.4 oder
  `"erzwungen"` (`--cpu`). MusicAutomate zeigt bei `device == "cpu"` immer „ohne Grafikkarte – nicht empfohlen".
  EINE Ausnahme von „`null` bei `cuda`": `"speicher_reicht_nicht"` – der Lauf rechnet mit der Karte, aber für einen
  Teil des Trainings reichte der Grafikspeicher nicht; dieser Teil wurde einmal auf der CPU neu gerechnet (an einer
  Karte nachgemessen am 04.12.2026, siehe 3.4 „Gemessen an einer Karte mit Compute Capability 12.0“). `device` bleibt dann `"cuda"`; der Satz dazu steht im laufenden Objekt in
  `detail` und nach einem Lauf mit `result` `"uebernommen"` in `last.message` (sonst steht dort die Meldung des
  Ausgangs, siehe unten). Leser, die den Wert nicht kennen, zeigen nichts Eigenes (unbekannte Werte dulden).
  `device_problem` kann deshalb WÄHREND eines Laufs von `null` auf `"speicher_reicht_nicht"` wechseln:
  sobald die Komponente ohne Grafikkarte von vorn anfängt, nicht erst an ihrem Ende; `detail` trägt dann den
  Zusatz „neu ohne Grafikkarte" (zuerst „crnn: neu ohne Grafikkarte", danach in jeder Epochen-Zeile dieser
  Komponente, z. B. „crnn: neu ohne Grafikkarte, Teilmodell 1 von 3, Epoche 17 von 50").
  Einmal gesetzt, bleibt der Wert bis `last`, gleich wie der Lauf endet: auch bei `result` `"abgebrochen"` oder
  `"fehler"` (z. B. wenn auch der Versuch auf der CPU scheitert). Den Satz zum Rückfall trägt `last.message` nur bei
  `"uebernommen"`; sonst steht dort die Meldung des Ausgangs.
- Form des Hinweises nach einem Rückfall (an einer Karte nachgemessen am 04.12.2026, siehe 3.4): In `last.message` (nur bei
  `"uebernommen"`), in `detail` am Ende der Trainingsphase und in `notes` von `version.json` steht je Komponente EIN
  Hinweis mit kurzem Grund – dem ersten Satz der Meldung von torch, ohne Schlusspunkt, höchstens 80 Zeichen (länger:
  gekürzt mit „…“); in `last.message` und `detail` ist jeder Hinweis ein Satz mit Schlusspunkt, z. B. „Neues Modell aus
  31 Tracks gebaut (noch nicht aktiv). crnn: Grafikspeicher reicht nicht (CUDA out of memory); die Komponente wurde
  einmal auf der CPU gerechnet. structnet: Grafikspeicher reicht nicht (CUDA out of memory); die Komponente wurde
  einmal auf der CPU gerechnet.“ (in `notes` je Komponente ein Eintrag ohne Schlusspunkt). Der volle Text von torch
  (mit Ratschlag und Adresse) steht nur in `lauf.log`, genau einmal je Rückfall, als Zeile „crnn: Meldung von torch: …“
  direkt hinter der Zeile, die den Neuanfang bzw. den Umzug meldet – in keinem Feld von `status.json`, `last` oder
  `version.json`. Reicht der Grafikspeicher erst in der Bewertung nicht, zieht die Komponente einmal auf die CPU um und
  rechnet dort weiter, ohne neu zu trainieren (das gespeicherte Modell ist dasselbe): `device` bleibt `"cuda"`,
  `device_problem` wird `"speicher_reicht_nicht"` (im laufenden Objekt spätestens mit dem nächsten Fortschritts-Schritt
  der Bewertung; `detail` bekommt keinen Zusatz), der Hinweis heißt „crnn: Grafikspeicher reichte bei der Bewertung
  nicht (CUDA out of memory); die Komponente hat ab da auf der CPU gerechnet“. Scheitert die Vorhersage auch auf der
  CPU, endet der Lauf mit `"fehler"`/`"intern"`. `vorschlag` ohne `--cpu` zieht ebenso um, statt abzubrechen,
  und nennt jeden Umzug nach der Vorhersage GENAU EINMAL (additiv): in der Textausgabe eine Zeile
  auf stderr („Hinweis: <Satz>.“), im Dokument als `model.moved` – je umgezogener Komponente derselbe Satz, als Liste
  (`["Der Grafikspeicher reichte beim Vorschlagen nicht (CUDA out of memory) – der Modellteil crnn hat ab da auf der
  CPU gerechnet"]`; eigener Satz von `vorschlag`, nicht der Hinweis der Komponente aus der Bewertung),
  wie `model.named` nur vorhanden, wenn es etwas zu nennen gibt; ohne
  Umzug ändert sich die Ausgabe um kein Byte, Exit-Code und alle anderen Felder bleiben. Mit `--cpu` (so ruft
  MusicAutomate `vorschlag` immer) gibt es keine Karte und nie einen Hinweis. Der Umzug in der Bewertung und der
  in `vorschlag` sind an einer echten Karte NICHT belegt (siehe 3.4, Punkt 3), nur in Tests.
- `last.phases_s`: gemessene Dauer je Phase dieses Laufs in Sekunden (nur durchlaufene Phasen; optional zu lesen).
- `phase` in dieser Reihenfolge: `scan` (unit `tracks`) → `merkmale` (`tracks`) → `training` (`komponenten`) →
  `bewertung` (`tracks`) → `speichern` (`schritte`); `phase_total` = 5; `done`/`total` zählen innerhalb der Phase.
  `detail`: optionaler deutscher Kurztext zum Stand INNERHALB eines Schritts (z. B. „crnn: Epoche 17 von 50"), den
  MusicAutomate unverändert anzeigt; sonst `null`. `eta_s`: `null`, solange nicht aus dem Fortschritt DIESER Phase
  hochrechenbar; nie aus festen Annahmen.
- `last.result` ∈ `uebernommen` (gebaut und als `accepted` committet; `activated` ist `true`, sobald `last.version`
  schon einmal eingeschaltet war – aktiv, `previous` des Zeigers oder ein `model_switched` im Ledger –, sonst `false`;
  beim Lesen berechnet, nie in `status.json` nachgetragen; Zeiger unlesbar → `false`, Ledger unlesbar → `false`, wo der
  Zeiger nicht entscheidet) | `fehler` (`reason`: `zu_wenig_beispiele` | `unterbrochen` | `voraussetzung_fehlt` | `intern`) |
  `abgebrochen` (Stoppdatei). `abgelehnt` wird in dieser Fassung nicht gesendet (Leser verstehen es weiter).
- Zählfelder in `last` (alle optional zu lesen): `examples` = Lernbeispiele laut Auswahl, dieselbe Zahl wie
  `library.examples` von `einrichten --pruefen` zum selben Zeitpunkt; `skipped_files` = davon im Merkmalsschritt
  ausgefallen (Datei nicht lesbar, seit dem Scan verändert, oder nach dem Dekodieren ohne ein einziges Label – die
  Prüfung zählt mit der Dauer aus den Tags, das Training mit der dekodierten, ein Cue im letzten Takt kann deshalb
  anders zählen); `trained` + `held_out` = `examples` − `skipped_files` (die Tracks, mit denen wirklich gerechnet
  wurde); `named` = erreichbare benannte Cues je Name in diesen Tracks. Eine Anzeige nennt als „gelernt aus"
  `trained`, nie `examples`.
- `last.quality` – gemessen auf den `held_out` zurückgehaltenen Tracks, mit genau dem, was `vorschlag` schreiben
  würde (`predict.propose`, Endregel wie beim Schreiben): `precision`/`recall`/`f1` für „Cue genau auf dem Takt",
  `n_tracks`, `n_cues` (Cues des Nutzers in diesen Tracks), `proposed_per_track` (mittlere Zahl vorgeschlagener
  Cues) neben `cues_per_track` (mittlere Zahl seiner eigenen); `baseline` = dieselbe Messung für die einfache
  Vergleichsregel (`baselines.PriorModel`: Cues dort, wo sie in den Trainingstracks am häufigsten liegen);
  `delta_f1` = Unterschied Modell − Vergleichsregel mit gepaartem 95-%-Bereich (`evaluate.compare_reports`) oder
  `null`, wenn er sich nicht rechnen lässt (zu wenige Tracks). Keine dieser Zahlen entscheidet etwas von selbst.
- `last.active_before`: das Modell, das beim Ende des Laufs aktiv war (`null`, wenn keines): seine Version und
  die bei SEINEM Bau gespeicherte Qualitätszahl (`null`, wenn keine gespeichert ist). Die beiden Zahlen stammen aus
  verschiedenen zurückgehaltenen Tracks und sind deshalb nur ein Anhalt – so muss es jede Anzeige auch sagen.
- `status` liefert dasselbe Objekt (ohne Lockprobe-Unterschied).

## 6. Dateien

| Datei | schreibt | liest |
|---|---|---|
| `<Zustand>/einrichtung.json` | `einrichten` (atomar) | jeder Befehl (setup, Freigabe, Library), je Prozess einmal |
| `<Zustand>/train/status.json` | nur das Kind (atomar; höchstens etwa einmal je Sekunde; ein gescheitertes Ersetzen – unter Windows, wenn gerade jemand liest – wird wiederholt und bricht den Lauf NIE ab) | lernstand, status, lernen (lesen mit kurzer Wiederholung) |
| `<Zustand>/train/features/` | das Kind (eigener Merkmals-Cache des Lernens, bleibt zwischen Läufen erhalten) | das Kind |
| `<Zustand>/locks/train.lock` (+`.info`) | das Kind, ganzer Lauf | lernen (Probe), lernstand (Probe) |
| `<Zustand>/train/runs/<run>/stop` | `lernen --abbrechen` | das Kind |
| `<Zustand>/train/runs/<run>/lauf.log` | das Kind (stdout/stderr) | Mensch; Pfad in `learning.log` |
| `<Zustand>/models/<version>/` | das Kind (stage/commit; NIE `current.json`) | Registry |
| `<Zustand>/models/current.json` | nur `modell --verwenden/--zurueck` | Registry |
| `<Zustand>/cache/scan.jsonl` | einrichten --pruefen, Kind, status | dieselben |
`status.json` ist autocue-intern (Form frei); MusicAutomate liest es nie.

## 7. Tests (Vertragsseite)
Unter pytest übersteuert `AUTOCUE_PLATFORM=win32` die Plattformprüfung (sonst wäre der
Ende-zu-Ende-Test `einrichten → lernen` außerhalb von Windows nicht ausführbar, weil `einrichten` und
`lernen --neu` dort `nicht_unterstuetzt` melden). Die MusicAutomate-Attrappe
(tests/fake_autocue) kennt `einrichten`, `geraet`, `lernen --neu/--auto/--abbrechen`, `lernstand`, die Umschlagfelder `setup`,
`features` und das erweiterte `learning`; ein Vertragstest (tests/test_autocue_contract.py) prüft, dass Attrappe und echtes autocue
dieselben Formatnamen, Gründe und Exit-Codes liefern.

## 8. Zustandsmatrix

Zeilen: N = nicht eingerichtet (`machine_allowed=false`); E = eingerichtet, kein Modell; L = Lernlauf
läuft (Modell ggf. wie E oder M); X = letzter Lauf abgebrochen/gescheitert oder gebaut, aber noch nicht aktiv
(verhält sich wie E, wenn kein Modell aktiv, sonst wie M; `last` zeigt den Ausgang); M = Modell aktiv.
Einträge: reason/Exit.

| Befehl | N | E | L | M |
|---|---|---|---|---|
| status | ok/0, setup.machine_allowed=false, model.available=false, Durchgang nicht gespeichert | ok/0, model.available=false | ok/0, learning.state=laeuft | ok/0 |
| vorschlag (Probelauf) | kein_modell/4 | kein_modell/4 | wie E bzw. M; nutzt das beim Start aktive Modell | ok/0 |
| vorschlag --schreiben | maschine_nicht_freigegeben/7 (vor dem Modell; Zustandsordner nicht lesbar: ledger_fehler/6) | kein_modell/4; hält ein anderer Lauf die Schreibsperre: sperre_belegt/5 (die Sperre wird VOR dem Modell geprüft) | erlaubt wie E bzw. M (der Lernlauf schreibt nichts, was stören könnte) | ok/0 · serato_laeuft/3 · sperre_belegt/5 |
| zurueck | 7 (Zustandsordner nicht lesbar: ledger_fehler/6) | ok/0 bzw. aufruffehler/2 (unbekannter Lauf) | wie M | ok/0 · 3 · 5 |
| modell (anzeigen/liste) | ok/0, current=null, versions=[] | ok/0, versions = committete Stände | ok/0 | ok/0 |
| modell --verwenden/--zurueck | aufruffehler/2 (keine Version) bzw. 7 (Zustandsordner nicht lesbar: ledger_fehler/6 – --verwenden mit dem Text von lernstand; --zurueck: der Zeiger ist nicht lesbar) | 2 (keine Version) bzw. ok/0 | ok/0 (der Lernlauf schaltet nie selbst um) | ok/0 · 5 · 7 |
| einrichten --pruefen | ok/0 (ready t/f) | ok/0 | ok/0 | ok/0 |
| einrichten | ok/0 · 8 · 6 · 5 | ok/0 (Library ändern) | laeuft_schon/5 | ok/0 |
| lernen --neu | 7 | ok/0 · 8 (neuer Stand bleibt inaktiv) | laeuft_schon/5 | ok/0 (neuer Stand bleibt inaktiv) |
| lernen --auto | 7 | nicht_faellig/0 | laeuft_schon/5 | nicht_faellig/0 |
| lernen --abbrechen | ok/0, stop_requested=false | ok/0, false | ok/0, true | ok/0, false |
| lernstand | ok/0, state=bereit | ok/0, bereit (last ggf. gesetzt) | ok/0, laeuft | ok/0, bereit |
| geraet | ok/0 | ok/0 | ok/0 (die Proberechnung belegt wenige MB auf der Karte) | ok/0 |

Querschnitt: **Serato läuft** – status, einrichten (beide), lernstand, geraet, modell, lernen --abbrechen:
unverändert; vorschlag --schreiben, zurueck: 3; lernen (alle Aktionen): unverändert (liest nur).
**Zustandsordner nicht nutzbar auf einem freigegebenen Rechner** (z. B. ohne Rechte, oder eine Datei an seiner
Stelle) – `zurueck`: `ledger_fehler`/6 mit
„Zustandsordner nicht nutzbar (Schreibsperre anlegen): <Grund>", wie `vorschlag --schreiben`; nichts wird
zurückgeschrieben. `status --durchgang`: der Durchgang wird nur angesehen wie auf einem nicht freigegebenen Rechner
(`durchgang.saved=false`, `durchgang.warning` „Zustandsordner nicht nutzbar (Schreibsperre anlegen): <Grund>.
Durchgang nur angesehen, nicht im Ledger vermerkt."); ist das Ledger nicht lesbar, endet er mit `ledger_fehler`/6.
**Ein Schreiblauf hält write.lock** – status: Durchgang nicht gespeichert; einrichten: 5 nach 10 s;
lernen --neu: startet und läuft unabhängig davon. **Altes autocue** (ohne
`features`): einrichten/lernen --neu/--abbrechen → Exit 2 ohne Dokument → Brücke
`nicht_verfuegbar`; MusicAutomate zeigt „dieses autocue kann kein eigenes Modell bauen" und bietet
den Einrichtungs-Knopf gar nicht erst an, wenn ein status-Dokument ohne `features` vorliegt.

## 9. Raster-Prüfung im Ergebnis von `vorschlag` (neu, additiv; Fähigkeit `raster/1` in `features`)

Anlass: Seratos Raster hat EIN festes Tempo; bei manchen Tracks springt das Audio gegenüber dem Raster (Phasensprung)
oder das Tempo ist leicht falsch – Cues auf Taktlinien liegen dann ab einer Stelle hörbar neben dem Schlag. An den Tags
ist das nicht zu sehen, nur am Audio.

Jeder Eintrag in `files` des `vorschlag`-Ergebnisses, für den ein Vorschlag gerechnet wurde (Status `vorschlag`,
`geschrieben`, `nicht_geschrieben`, `kein_vorschlag`), trägt zusätzlich:
```json
"grid_check": {"state": "abweichung", "confidence": "hoch", "from_bar": 122}
```
- `state`: `"ok"` (geprüft, Raster bleibt am Audio) | `"abweichung"` (das Raster liegt ab `from_bar` anhaltend
  mindestens 20 ms neben dem Audio; nur gemeldet bei Sicherheit `hoch` oder `mittel`) | `"unbekannt"` (nicht
  beurteilbar, nur schwache Anzeichen, die Abweichung kehrt später auf den alten Stand zurück – siehe Grenzen –,
  oder die Prüfung scheiterte – NIE ein Abbruchgrund für den Vorschlag).
- `confidence`: `"hoch"` | `"mittel"` bei `abweichung`, sonst `null`.
- `from_bar`: Takt (ab 0, wie `bar` der Cues), ab dem die Abweichung SICHER anhält; sonst `null`. Das Messverfahren
  bestätigt einen Sprung erst nach ein bis zwei Takten: der wirkliche Beginn liegt 0 bis 2 Takte DAVOR (gemessen an
  künstlichem Audio: Sprung an Takt 60/61/62/63 → `from_bar` 62/62/64/64; nie zu früh). Bei langsamem Wegdriften
  (leicht falsches Tempo) ist es der Takt, ab dem 20 ms überschritten sind, nicht der Beginn der Drift. Jede
  Anzeige sagt deshalb „etwa ab Takt …". Nie kleiner als 0: Hält die Abweichung schon vor dem ersten Rastermarker an
  (das Audio beginnt vor dem Raster), steht 0 = „von Anfang an" (in der Mess-Library einer der gemeldeten
  Fälle; das Messverfahren selbst käme dort auf einen negativen Takt).
- Es gibt KEINEN Betrag in Millisekunden (der ist mit dieser Methode nicht verlässlich messbar; Beleg aus der
  Mess-Library: bei einem nachgemessenen Track nannte das Messverfahren 21 ms, wirklich lag jeder Schlag
  rund 200 ms vor der Rasterlinie).
- Die Prüfung ändert nichts daran, WAS vorgeschlagen oder geschrieben wird. Sie ist ein Hinweis.
- Fehlt das Feld (altes autocue oder Status ohne Vorschlag): keine Aussage.
- Grenzen (gehören in jede Anleitung): Schwellen an EINER Library (elektronische Musik) eingestellt und dort
  von Hand nachgeprüft; für andere Musik ungeprüft (auch Musik mit Swing oder Triolen). Ergebnis dort: fast alle
  Meldungen echt, vereinzelt Fehlalarme, vor allem bei vorübergehendem Versatz; die unauffälligen Kontrollen stimmten.
  - Ein „vorübergehender Versatz" (die Abweichung kehrt später auf den alten Stand zurück) war in den nachgemessenen
    Fällen ein Fehlalarm (z. B. lag eine Klangebene in einem leisen Break rund 15 ms spät, das Raster stimmte davor
    und danach). Deshalb meldet das Modul diese Art NICHT (`unbekannt`). Belegt ist das nur an wenigen nachgemessenen Fällen; die übrigen Dateien dieser Art (alle ohnehin `ok`
    oder `unbekannt`) hat niemand nachgemessen. Ein echter Fehler, den das Messverfahren als Rückkehr auf den alten
    Stand einordnet, wird damit auch nicht gemeldet. Echte Fehler, die nur in einem Abschnitt bestehen, ordnet es
    anders ein (Sprung bzw. falsches Tempo) – sie werden weiter gemeldet.
  - Mit dieser Regel: fast alle Dateien `ok`, ein sehr kleiner Teil `abweichung` (`hoch` oder `mittel`), ein etwas
    größerer, ebenfalls kleiner Teil `unbekannt`. Die Regel ändert nur vereinzelte Urteile.
  - `mittel` heißt oft „echt, aber klein": manche echten Fälle lagen nur ein bis zwei Dutzend Takte lang knapp über 20 ms.
  - Dauer: je Datei im Mittel (Median) unter einer Sekunde, wenn nur die Prüfung läuft (8 Prozesse nebeneinander).

  Ein Versatz um einen ganzen Schlag oder Takt, leise Intros und ein Versatz nahe an einem ganzen Sechzehntel können
  unentdeckt bleiben – `ok` heißt „nichts gefunden", nicht „bewiesen richtig". Ein weiterer Fehlalarm ist an
  künstlichem Audio nachgestellt (Sicherheit `mittel`): Setzt mitten im Track ein neues, dominantes Klangelement ein,
  das NEBEN dem Sechzehntel-Raster liegt, während das Schlag-Element des Anfangs fast verschwindet, kann das Urteil
  `abweichung` lauten, obwohl das Raster stimmt. Die Meldung ist deshalb immer eine Aufforderung zum Nachsehen in
  Serato, nie eine Feststellung.
- MusicAutomate zeigt bei `abweichung`: „Raster passt etwa ab Takt {from_bar + 1} nicht zum Audio – in Serato
  prüfen (Cues dort und kurz davor können daneben liegen)."

## 10. Taktnummern
In allen maschinenlesbaren Feldern (JSON `bar`, `from_bar`, CSV-Spalte `Takt`, Ledger) zählen Takte weiter ab 0.
Alles, was ein Mensch liest (Konsolenausgabe von autocue, jede Anzeige in MusicAutomate), zählt ab 1.

