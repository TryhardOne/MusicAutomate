# autocue

Lernt den persönlichen Hot-Cue-Stil aus der Serato-Bibliothek und schlägt für neue Tracks
Cues vor, die exakt auf Taktlinien des Serato-Beatgrids liegen.

## Für Nutzer (über MusicAutomate)

autocue liegt MusicAutomate bei (dieser Ordner) und wird über MusicAutomate eingerichtet und
bedient. Von Hand zu starten ist nur in drei Fällen etwas, die die README von MusicAutomate
beschreibt: zurück zum vorherigen Modell (`modell --zurueck`), einen Rechner ohne neuen Bau
einrichten (`einrichten --library`) und neu vorschlagen lassen nach einer Raster-Berichtigung in
Serato (`vorschlag … --ersetzen`). In MusicAutomate: Einstellungen ▸ Auto-Cue ▸ „Auto-Cue
einrichten …“ (oder der Knopf im Modul Auto-Cue). Der Dialog prüft die Voraussetzungen (Python 3.13
oder neuer, die Pakete aus `pyproject.toml`, ffmpeg, eine NVIDIA-Grafikkarte – Training ohne
Grafikkarte wird nicht empfohlen) und installiert, was fehlt, prüft die Library, baut auf deinem
Rechner aus deinen von Hand gesetzten Cues ein eigenes Modell und schaltet es erst ein, wenn du
„Modell verwenden“ wählst. Die Anleitung steht in der README von MusicAutomate (`../README.md`,
englisch, Abschnitt „Auto-Cue: set it up on your computer“) – dort auch, was gemessen ist und was
noch nicht.

- Wo alles liegt: im Zustandsordner `%LOCALAPPDATA%\autocue` dieses Rechners (nicht
  synchronisiert): die Einrichtung (`einrichtung.json`: Rechner und Library), die Modellversionen
  (`models\`; welche aktiv ist, steht in `models\current.json`), das Protokoll, welche Cues von
  autocue stammen (Ledger, `ledger\ledger.jsonl`), die Lernläufe mit ihrem Log
  (`train\runs\<Lauf>\lauf.log`), Zwischenspeicher (`cache\`, `train\features\`) und die
  Sicherungen der Schreibläufe. Beim Wechsel auf einen neuen Rechner diesen Ordner mitnehmen
  (README von MusicAutomate, „New or second computer“): ohne ihn hält ein neuer Bau die alten
  Auto-Cues für Handarbeit und lernt aus ihnen.
- Je Library schreibt nur EIN Rechner Cues (das Protokoll liegt je Rechner).
- Was nie angefasst wird: Die Prüfung der Library und der Bau des Modells lesen die Library nur
  und schreiben ausschließlich in den Zustandsordner. In die Musikdateien schreibt autocue allein
  beim Setzen und Zurücknehmen der Cues, und dann nur die Cues (mit Sicherung): Loops,
  Trackfarbe, BPM-Lock, andere Tags und die Audiodaten bleiben. Ergebnisdateien, CSVs und
  Sicherungen legt autocue nie im Musikordner an, und in den Code-Ordner schreibt es nichts. Ein
  gebautes Modell schaltet autocue nie selbst ein. Cues, die du in Serato geändert hast, bleiben
  beim Zurücknehmen, wie sie sind.

## Für Entwickler

Alles ab hier richtet sich an Entwickler und an die Kommandozeile; was nur mit Besitzerdatei gilt, ist jeweils genannt.

**Besitzerdatei.** Die Werte einer Installation, die älter ist als die eingebaute Einrichtung (`ALLOWED_MACHINES`, `LEGACY_ROOT`, `DEFAULT_LIBRARY_ROOT`,
`OWNER_EXCLUDED_FOLDERS`), stehen nicht im Code, sondern in `besitzer.lokal.json` im Repo-Ordner (neben
`autocue/`; nie eingecheckt, `.gitignore`; Vorlage `besitzer.beispiel.json`). MusicAutomate liest dieselbe Datei.
Sie muss neben dem autocue-Ordner liegen, der läuft; ein autocue an einem dritten Ort findet sie nicht und
bleibt aus.
Ohne Datei ist kein Rechner ohne Einrichtung freigegeben, es gibt keinen alten Projektordner, keine
Altvorgabe und keine zusätzlich ausgenommenen Ordner. Ist die Datei unbrauchbar, endet jeder Befehl mit Exit 6; fehlt sie auf einem
Rechner mit einem alten autocue-Ordner (`<Benutzerordner>/Tools/autocue`), ebenso (lieber aus als falsch).
Tests lesen sie nie (`AUTOCUE_OWNER_FILE`, siehe `tests/conftest.py`).
Referenzzahlen einer Bibliothek für einen Teil der `library`-Tests liegen ebenso lokal in `besitzer.lokal.referenz.json`
daneben (nie eingecheckt); ohne sie werden diese Tests übersprungen.

- Bibliothek indizieren (nur lesend): `python -m autocue.library`
- Audio-Features cachen (nur lesend, fortsetzbar): `python -m autocue.features`
- Folds anzeigen: `python -m autocue.folds` (`--force` erzeugt sie bewusst neu und macht alte Vergleiche ungültig)
- Baselines über die Kreuzvalidierung: `python -m autocue.baselines prior|novelty` (Bericht in `data/reports`, `--neu` rechnet alles neu)
- Wahrscheinlichkeiten eines Experiments zu Cues dekodieren und auswerten: `python -m autocue.decode <name>` (liest `experiments/<name>/probs/fold*.npz`)
- Beliebige Out-of-Fold-Vorhersagen auswerten: `python -m autocue.evaluate experiments/<name>/oof.jsonl`
- Tests: `python -m pytest` (Tests mit Marker `library` lesen eine lokale Bibliothek aus `AUTOCUE_LIBRARY`, nur lesend; ohne sie werden sie übersprungen). Unter pytest ist `AUTOCUE_STATE_DIR` Pflicht (`tests/conftest.py` setzt es): kein Test erreicht den echten Zustandsordner, ein Schreiblauf nimmt dort nie die echten Sicherungen, und in den echten Musikordner schreibt `tagwrite` unter pytest nicht.
- Laufzeitdaten (Index, Cache, Logs, Folds, Berichte, Sicherungen) liegen unter `data/`, Vorhersagen unter `experiments/`, das Werksmodell unter `models/production/` – alles in der **Datenwurzel**, nie im Code-Ordner: auf einem Rechner aus `ALLOWED_MACHINES` (mit Standard-Zustandsordner) der alte Projektordner `LEGACY_ROOT` (Besitzerdatei; fehlt er, endet jeder Befehl mit Exit 6), sonst der Zustandsordner `%LOCALAPPDATA%/autocue`; für Entwickler und Tests `AUTOCUE_DATA_DIR`. Eine Datenwurzel innerhalb des Code-Ordners gilt ebenfalls als Fehler (Exit 6).
- Pfade zentral in `autocue/paths.py` (beim Import einmal aufgelöst); Bibliothek: `AUTOCUE_LIBRARY`, sonst `einrichtung.json` im Zustandsordner, sonst auf einem Rechner aus `ALLOWED_MACHINES` die Altvorgabe `DEFAULT_LIBRARY_ROOT` (Besitzerdatei), sonst keine.
- `einrichten --pruefen --library DIR` zählt, woraus autocue lernen könnte (dieselbe Auswahl wie der Lernlauf: `autocue/trainset.py`); `einrichten --library DIR` richtet einen Windows-Rechner ein. Pakete: `pyproject.toml` (`dependencies` = was das Paket importiert); librosa ist optional (Extra `librosa`), ohne librosa kommt die Mel-Filterbank aus `autocue/resources/mel_filterbank.npy`.
- Eigenes Modell (Vertrag `docs/contract_autocue_ma_einrichtung.md`, Abschnitte 3.4–5): `geraet` sagt, ob ein
  Lernlauf jetzt die Grafikkarte nutzen würde; `lernen --neu` startet den Lernlauf abgekoppelt im Hintergrund
  (`autocue/train.py`: Scan → Merkmale → Training auf 80 % der Lernbeispiele → Bewertung auf den übrigen 20 % →
  Speichern als inaktive Modellversion), `lernstand` zeigt Fortschritt und Ausgang, `lernen --abbrechen` hält ihn
  an. Aktiv wird ein gebautes Modell nur über `modell --verwenden <version>`. Der Lauf schreibt nur unter
  `<Zustandsordner>/train/`, `<Zustandsordner>/models/` und in die Scan-Caches von `<Zustandsordner>/cache/`.
  Dauer, Arbeitsspeicher und Platzbedarf bei echten Libraries: siehe README von MusicAutomate
  (`../README.md`, „Auto-Cue: set it up on your computer“ – dort steht, was gemessen ist und was
  noch nicht).
- Indizieren, Features, Training und Tests lesen die Musikbibliothek nur (Tests schreiben nur in
  Kopien). In ihre Dateien schreiben allein `vorschlag --schreiben` und `zurueck` (nur die Cues,
  mit Sicherung); Dateien legt autocue im Musikordner nie an (`--csv`, `--sicherung` und
  `--ergebnis` dorthin werden abgelehnt).
- `data/index.jsonl`, `data/folds.json` und `models/production/` gehören zum Werksmodell
  (werk-20261116) in der Datenwurzel; sie werden nicht mitgeliefert (`.gitignore`), jeder
  baut sein Modell selbst (`lernen --neu`). Wo es sie gibt: nicht neu erzeugen und nicht löschen (`info`
  zeigt, ob sie unverändert sind).
  Für neue Tracks ist das auch nicht nötig: `vorschlag` liest die Tags selbst und rechnet fehlende
  Features aus dem Audio.

### Modelle und Ensemble (Kreuzvalidierung)

Jeder Befehl rechnet die Out-of-Fold-Wahrscheinlichkeiten nach `experiments/<name>/probs/`,
dekodiert sie mit kreuzangepassten Decoder-Parametern, schreibt den Bericht nach
`data/reports/<name>_cv.{json,txt}` und das Log nach `data/logs/<name>.log`. Fertige Folds werden
übernommen (`--neu` rechnet alles neu), `--folds 0 1` rechnet nur diese Folds; das Testset bleibt
dabei immer gesperrt.

- Gradient Boosting (CPU): `python -m autocue.models.gbm [--name gbm] [--folds …] [--neu]`
- CRNN (GPU, falls vorhanden): `python -m autocue.models.crnn [--name crnn] [--folds …] [--neu] [--set KEY=WERT …] [--seed N]`
  – `--set` ändert Einstellungen der Konfiguration, z. B. `--set aux_weight=0.5`
- StructNet (Transformer, GPU falls vorhanden): `python -m autocue.models.structnet [--name structnet] [--folds …] [--neu]`
- Spezialist für „last 32/24/16“: `python -m autocue.models.endcue [--name endcue] [--folds …] [--neu]`
- Ensemble (das Produktionsrezept `RECIPE` in `autocue/ensemble.py`): `python -m autocue.ensemble`
  – baut `experiments/ensemble` aus den vorhandenen Fold-Dateien von gbm, crnn, structnet und
  endcue neu (ohne Training), dekodiert, wertet aus und vergleicht gepaart mit den Einzelmodellen.
  Vorher müssen die vier Experimente vollständig sein.
- Nur neu dekodieren: `python -m autocue.decode <name>`
- CPU-Threads der Boosting-Modelle: Umgebungsvariable `AUTOCUE_THREADS` (sonst `OMP_NUM_THREADS`,
  sonst 8). Ein Lernlauf (`lernen`) nimmt für die Prozesse, die die Tracks einlesen, und für die
  Rechen-Threads von torch alle logischen Kerne bis auf ein Viertel, mindestens zwei
  (`features.cpu_rule()`); `AUTOCUE_THREADS` senkt beides auf höchstens seinen Wert, erhöhen kann
  es die Regel nicht. `OMP_NUM_THREADS` allein begrenzt diese beiden nicht.

CV-Ergebnisse des Werksmodells (exakter F1 über die Kreuzvalidierung; Berichte in `data/reports/` der Datenwurzel, nicht mitgeliefert): Ensemble 0,7940;
Gradient Boosting 0,7765; StructNet 0,7755; CRNN 0,7654; zum Vergleich gbm_quick 0,7449, Novelty
0,437, Prior 0,397. Ein Produktionsfit des Ensembles auf allen CV-Tracks dauert auf einer aktuellen
Grafikkarte etwa 11 Minuten (6 CPU-Threads).

### Benutzung

Vorschläge kommen vom aktiven Modell (Befehl `modell`; ohne Umschalten das Werksmodell
werk-20261116 in `models/production/` der Datenwurzel, das nicht mitgeliefert wird – wer autocue neu
einrichtet, baut sein Modell selbst und schaltet es mit `modell --verwenden` ein). Fehlt es, meldet autocue „noch nicht trainiert“ und endet
mit Exit-Code 4. Cues werden **nur mit `--schreiben`** in die Dateien geschrieben; ohne diese
Option ist jeder Lauf ein Probelauf, der nichts verändert.

Aufruf von überall (cmd oder PowerShell, ohne `pip install`) über den Starter im Ordner `autocue` von MusicAutomate:

    <MusicAutomate-Ordner>\autocue\autocue.cmd BEFEHL …

`autocue.cmd` setzt `PYTHONPATH` nur für diesen einen Aufruf auf seinen eigenen Ordner, reicht alle
Angaben unverändert an `python -m autocue` weiter und gibt dessen Exit-Code zurück. Relative Pfade
gelten wie gewohnt ab dem aktuellen Ordner; Leerzeichen und Umlaute in Pfaden sind kein Problem
(Pfade mit Leerzeichen in Anführungszeichen setzen). In diesem Ordner geht auch `python -m autocue …`.
Ausnahme: Ein Pfad mit `&` (oder `|`, `<`, `>`, `^`), aber ohne Leerzeichen wird von cmd zerlegt,
bevor der Starter läuft; in PowerShell dann zusätzlich doppelte Anführungszeichen setzen:
`'"A&B.mp3"'`. Einen Ordner in Anführungszeichen ohne abschließenden `\` angeben
(`"C:\Musik"`, nicht `"C:\Musik\"`), sonst hängt Windows die folgenden Angaben an den Pfad an
(autocue meldet dann „Nicht gefunden“ mit diesem Hinweis).

Nur wenn Sicherungen aus einer älteren autocue-Fassung (von vor dem Ledger) in `data\backups` der Datenwurzel
liegen: diese Schreibläufe einmal übernehmen, `autocue.cmd ledger-import --trocken` ansehen, dann
`autocue.cmd ledger-import`. Solange solche Sicherungen nicht im Ledger stehen, verweigern `vorschlag --schreiben`
und `zurueck` die Arbeit (Exit-Code 6). Wer autocue neu einrichtet, hat keine solchen Sicherungen.

Die drei typischen Schritte:

1. Vorschläge für alle Tracks ohne Cues ansehen (Probelauf, ändert nichts):
   `<MusicAutomate-Ordner>\autocue\autocue.cmd vorschlag "C:\Users\Studio\Music\Library"`
   – mit `--csv C:\Users\Studio\Desktop\vorschlaege.csv` zusätzlich als Tabelle für Excel (die CSV
   darf überall liegen, nur nicht im Musikordner).
2. Dieselben Vorschläge schreiben (vorher Serato beenden):
   `<MusicAutomate-Ordner>\autocue\autocue.cmd vorschlag "C:\Users\Studio\Music\Library" --schreiben`
3. Rückgängig machen: die letzte Zeile des Schreiblaufs („Rückgängig machen: …“) nennt den Befehl
   mit dem Namen des Laufs (= Name seines Sicherungsordners), z. B.
   `<MusicAutomate-Ordner>\autocue\autocue.cmd zurueck --lauf 20261116-120000`

Befehle:
- `vorschlag PFAD [PFAD ...]` – schlägt für MP3-Dateien oder ganze Ordner (rekursiv) Cues vor und
  zeigt sie an (Cue-Nummer wie in Serato, Takt, Zeit, Name, Score). Tracks ohne Beatgrid werden
  übersprungen („erst in Serato analysieren“), Tracks mit Cues nur mit `--ersetzen` bearbeitet,
  schon bearbeitete Tracks gar nicht (siehe „Nie zweimal“).
  Dateien im Ordner `samples` (keine Musik) der Bibliothek werden auf keinem Rechner bearbeitet,
  auch nicht mit `--ersetzen`, und stehen nur als Anzahl „ausgeschlossen“ in der Zusammenfassung
  (`--alle` führt sie einzeln auf). Auf einem Rechner aus `ALLOWED_MACHINES` der Besitzerdatei (siehe „Besitzerdatei“)
  gilt dasselbe zusätzlich für die Ordner, die die Besitzerdatei unter `OWNER_EXCLUDED_FOLDERS` nennt;
  auf jedem anderen Rechner sind Ordner dieser Namen Musik wie jede andere. In der Bibliothek zählt allein der
  erste Ordner unter ihr (Groß-/Kleinschreibung, Leerzeichen, `-` und `_` egal; `Techno/samples`
  ist also nicht ausgenommen). Außerhalb der Bibliothek prüft ein `vorschlag` von der Kommandozeile
  den Ordner, der die Datei enthält; in einem Lauf für ein Programm (`--json`, `--ergebnis` oder
  `--herkunft musicautomate`) ist eine Datei außerhalb der Bibliothek „ausserhalb“ und bekommt nie
  Cues.
  Weitere Optionen: `--schreiben`, `--ersetzen`, `--alle`, `--csv DATEI` (Endung .csv),
  `--limit N` (zählt nur Tracks mit Vorschlag), `--max N` (höchstens N Dateien schreiben, im
  Probelauf: vorschlagen), `--endcues nie|gelernt|immer` (siehe unten), `--erneut` (auch schon
  bearbeitete Tracks), `--genre GRUPPE` (für Dateien außerhalb der Bibliothek, sonst aus dem
  Ordnernamen), `--modell DIR` (Standard: das aktive Modell), `--sicherung DIR`, dazu die Optionen
  für Programme (unten).
- `zurueck SICHERUNG | --lauf RUN | --datei PFAD` (auch `restore`) – nimmt die Cues zurück, die
  autocue geschrieben hat: aus einer Sicherungsdatei oder einem Sicherungsordner, aus einem ganzen
  Lauf (`--lauf`, der Name aus der Zeile „Rückgängig machen“) oder alle Schreibvorgänge einer Datei
  (`--datei`). Das geht auch, wenn Serato die Datei inzwischen neu gespeichert hat („Cues
  zurückgenommen; von Serato behalten: …“, z. B. Trackfarbe oder ID3v1). Cues, die du selbst
  geändert oder gelöscht hast, bleiben („von dir geändert – bleibt so“, kein Fehler). Ein zweiter
  Aufruf ändert nichts und meldet „schon wiederhergestellt“ (Exit-Code 0). Zurückgenommene Tracks
  sind danach schon bearbeitet.
- `status PFAD … [--dateiliste DATEI] [--durchgang] [--alle] [--mit-ledger]` – zeigt je Datei,
  was geht (nur lesend, lädt kein Modell, wenige Sekunden): bereit für Cues, wartet auf Serato
  (kein Beatgrid), hat Cues (von Hand oder von autocue), schon bearbeitet, ausgeschlossen,
  außerhalb der Bibliothek, fehlt, keine MP3, Fehler; dazu das aktive Modell und die letzten
  Schreibläufe. Mit `--durchgang` läuft vorher der Durchgang (wie unten). `--mit-ledger` führt
  zusätzlich jeden Track mit Auto-Cues aus dem Ledger auf, auch wenn er nicht angegeben ist (im
  Ergebnis mit `"source": "ledger"`, dazu alle Schreibläufe; so liest es die Auto-Cue-Seite von
  MusicAutomate). Schreibt nur Zwischenspeicher im Zustandsordner und mit `--durchgang` das
  Ergebnis ins Ledger.
- `durchgang [--mit-demo] [--ohne-speichern]` – prüft jeden Track, in den autocue geschrieben hat,
  gegen die Datei, wie sie jetzt ist: unverändert, von dir korrigiert, eigene Cues, alle Cues
  gelöscht, zurückgenommen, Beatgrid geändert, Audio ersetzt, fehlt. Musikdateien werden nur
  gelesen; das Ergebnis wird im Ledger vermerkt (nur auf diesem PC; `--ohne-speichern` nur
  ansehen). Läuft Serato, ist das Ergebnis vorläufig. `--mit-demo` prüft auch die Schreibvorgänge
  in Demo-Kopien (im Ledger mit der Herkunft „demo“; sie kommen nur aus übernommenen Sicherungen einer
  älteren autocue-Fassung, wer autocue neu einrichtet, hat keine).
- `ledger-import [--trocken] [--aus-spiegel [DATEI]]` – trägt Schreibläufe einer älteren autocue-Fassung
  (von vor dem Ledger) aus ihren Sicherungen in der Datenwurzel (`data\backups`, für Demo-Kopien `demo\_sicherung`) einmalig ins Ledger ein; ein zweiter
  Aufruf ändert nichts. `--trocken` zeigt nur, was eingetragen würde. `--aus-spiegel` holt ein
  verlorenes Ledger erst aus seinem Spiegel zurück (siehe unten). Musikdateien werden nur gelesen.
- `modell [--liste | --zurueck | --verwenden ID]` – zeigt das aktive Modell, listet alle
  Modellversionen, schaltet zum vorher aktiven zurück oder auf Version ID. Umschalten ändert keine
  Musikdatei, nur das Modell späterer Vorschläge, und steht im Ledger. Das Werksmodell bleibt
  immer erhalten.
- `info [--modell DIR] [--cpu]` – zeigt das Modell (Version, wann erstellt, auf wie vielen Tracks
  trainiert, die Modelle des Rezepts, gemessene Präzision, Recall und F1 aus Kreuzvalidierung und
  gesperrtem Testset, Endcues), den Stand des Index, wo die Daten liegen, Zustandsordner, Ledger
  und ob die Referenzdateien des Werksmodells unverändert sind.

Ausgabe von `vorschlag`:
- Aufgeführt werden nur Tracks mit Vorschlag (auch „das Modell schlägt hier keine Cues vor“) und
  Tracks mit einem Problem: Fehler, Abbruch, oder kein Beatgrid bei einem Track ohne Cues (den kann
  man in Serato analysieren und dann erneut vorschlagen lassen). Jede Zeile beginnt mit
  `[Nummer/Gesamtzahl]` aller gefundenen Dateien.
- Tracks, die schon Cues haben (auch ohne Beatgrid), und schon bearbeitete Tracks stehen nur als
  Anzahl in der Zusammenfassung am Ende; `--alle` führt jeden Track einzeln auf. Die CSV (`--csv`)
  enthält immer alle Tracks.
- „Takt“ ist die Nummer der Taktlinie im Serato-Beatgrid. In der Konsole ab 1 gezählt (Takt 17 =
  Beginn des 17. Takts; die Kopfzeile des Vorschlags sagt „Takte ab 1 wie in Serato“), in der CSV
  (Spalte `Takt`), im Ergebnisdokument (`bar`, `from_bar`) und im Ledger ab 0. Serato selbst
  zeigt keine Taktnummern, vergleichen lässt sich die Zeit.
- Im Konsolenfenster zeigt eine Statuszeile, welcher Track gerade dran ist; sie wird laufend
  überschrieben und verschwindet am Ende. In umgeleiteter Ausgabe (Datei, Pipe) steht sie nie, und
  bei `| more` gibt es sie gar nicht (sie käme sonst `more` in die Quere; Windows PowerShell leitet
  auch `>` über eine Pipe, dort fehlt sie dann ebenfalls).
- Ein Probelauf über eine Bibliothek von einigen tausend Dateien (davon wenige hundert mit Vorschlag)
  dauert etwa 40 Sekunden, davon etwa 3 Sekunden für das Laden des Modells. Ein Track aus dem Feature-Cache
  braucht etwa 0,15 Sekunden, ein Track außerhalb davon (z. B. eine Kopie oder ein neuer
  Download) 0,6 bis 1 Sekunde. Diese Zeiten stammen von vor der Raster-Prüfung (nächster Punkt).
- Raster-Prüfung: Für jeden Track mit Vorschlag prüft `vorschlag`, ob Seratos Beatgrid am Audio
  bleibt (Feld `grid_check` im Ergebnisdokument). Weicht es ab, steht unter dem Track eine Zeile
  „Raster passt etwa ab Takt N nicht zum Audio (Sicherheit hoch|mittel) – in Serato prüfen“ (Takt
  ab 1; der wirkliche Beginn liegt bis zu zwei Takte davor). Am Vorschlag, am Schreiben und an der
  CSV ändert das nichts. Zusätzliche Zeit je Track mit Vorschlag, gemessen auf einem Testrechner
  (4 Threads, unter Last, künstliche Tracks von 3 und 5,5 Minuten): etwa 0,04 s, wenn
  die Merkmale ohnehin aus dem Audio gerechnet werden; 0,5 bis 0,7 s, wenn sie aus dem Feature-Cache
  kommen (dann wird für die Prüfung eigens dekodiert). Unter Windows nicht gemessen.
  Grenzen: Die Schwellen sind an EINER Library (elektronische Musik) eingestellt und dort
  nachgemessen, für andere Musik (auch mit Swing oder Triolen) ungeprüft. Ein Versatz um einen
  ganzen Schlag oder Takt, leise Intros und ein Versatz nahe an einem ganzen Sechzehntel können
  unentdeckt bleiben – kein Hinweis heißt „nichts gefunden“, nicht „Raster richtig“. Setzt mitten
  im Track ein neues, dominantes Klangelement neben dem Sechzehntel-Raster ein, kann ein Hinweis
  kommen, obwohl das Raster stimmt. Der Hinweis ist deshalb immer eine Aufforderung zum Nachsehen
  in Serato. Zahlen dazu: `docs/contract_autocue_ma_einrichtung.md`, Abschnitt 9.
- Läuft gerade ein Lernlauf (er hält `locks/train.lock` im Zustandsordner), rechnet `vorschlag` ohne
  Grafikkarte und nur mit den Kernen, die der Lernlauf frei lässt (Kerne minus Merkmals-Arbeiter,
  mindestens 1). Sonst bleibt alles wie bisher.

Endcues: „last 24“ und „last 16“ werden standardmäßig nicht vorgeschlagen (`--endcues nie`);
`--endcues gelernt` schlägt sie vor, wo das Modell sie sieht, `--endcues immer` zu jedem
„last 32“. `info` zeigt die Einstellung („Endcues: …“).

Sicherheit beim Schreiben:
- Geschrieben (und zurückgenommen) wird nur auf einem freigegebenen Rechner: einem, der mit
  `einrichten` eingerichtet ist, oder einem aus `ALLOWED_MACHINES` der Besitzerdatei (ohne Einrichtung freigegeben); auf anderen
  Rechnern gehen nur Probeläufe (Exit-Code 7; kann autocue seinen Zustandsordner nicht lesen und damit
  die Einrichtung nicht prüfen, enden `vorschlag --schreiben`, `zurueck`, `modell --verwenden`/`--zurueck`,
  `status --durchgang` und `lernen --neu`/`--auto` stattdessen mit Exit-Code 6 und dem Hinweis auf den
  Zustandsordner). Lässt sich auf einem freigegebenen Rechner im Zustandsordner die Schreibsperre nicht
  anlegen, endet auch `zurueck` mit Exit-Code 6; `status --durchgang` sieht den Durchgang dann nur an
  (nichts wird im Ledger vermerkt), solange das Ledger lesbar ist. Ein Schreiblauf hält die Schreibsperre; ein
  zweiter schreibender autocue-Lauf wartet nicht, sondern endet sofort mit Exit-Code 5.
- Läuft Serato, wird nicht geschrieben (Serato schreibt die Tags geladener Tracks zurück;
  Exit-Code 3); `--trotz-serato` hebt das auf (nicht zusammen mit `--json`/`--ergebnis`). Geprüft
  wird vor dem Lauf und noch einmal direkt vor dem Ersetzen jeder Datei; wird Serato gestartet,
  hält der Lauf an, schon geschriebene Dateien bleiben geschrieben.
- Vor jedem Schreiben entsteht eine Sicherung (Standard: `data/backups/<Datum-Uhrzeit>/`); jede
  Datei wird danach zurückgelesen und geprüft, bei Abweichung wird das Original zurückgeschrieben.
  Ist der Sicherungsordner nicht beschreibbar, beginnt der Lauf gar nicht erst. Der Name des
  Sicherungsordners ist der Name des Laufs; ein `--sicherung`-Ordner, dessen Name schon ein Lauf
  mit Sicherungen anderswo ist, wird abgelehnt.
- Es ändern sich nur die Cues; Loops, Trackfarbe, BPM-Lock, andere Tags und die Audiodaten
  bleiben. Fehlt einer Datei ein Serato-Markerframe, wird er im Serato-Format neu angelegt. Die
  Datei wird als Ganzes neu geschrieben, deshalb ändert sich ihr Änderungsdatum
  (`zurueck` stellt auch das wieder her, wenn die Datei danach byte-gleich ist).
- `--ersetzen` (`--force`) ersetzt mit `--schreiben` die Cues aller Tracks unter den angegebenen
  Pfaden: vorher den Probelauf ansehen. Die alten Cues stecken in den Sicherungen.
- Ein fehlerhafter Track stoppt den Lauf nicht (Exit-Code 1 am Ende); Strg+C (und `--stopdatei`)
  beendet nach dem laufenden Track, nie mitten im Schreiben (über `autocue.cmd` kann cmd danach
  noch „Batchvorgang abbrechen (J/N)?“ fragen – autocue ist dann schon fertig, die Antwort ist
  egal). Wird die Ausgabe vorzeitig geschlossen (z. B. `| more` beendet), hält der Lauf an: ein
  Track, dessen Vorschlag nicht mehr ausgegeben werden konnte, wird nicht geschrieben; einer,
  dessen Vorschlag schon ausgegeben war, kann noch geschrieben werden (Windows puffert die Pipe).
  Ein Schreiblauf nennt dann auf stderr, wie viele Dateien geschrieben wurden, und den Befehl zum
  Rückgängigmachen; `zurueck` hält ebenso zwischen zwei Sicherungen an und nennt den Befehl zum
  Fortsetzen. Reste abgebrochener Schreibvorgänge (`*.autocue-tmp`) werden gemeldet, nicht
  gelöscht. Wurde ein Lauf mitten im Schreiben beendet (Absturz, Strom weg), trägt der nächste
  Schreiblauf oder `zurueck` aus der Datei nach, ob geschrieben wurde.
- `--csv` schreibt nur eine neue Datei mit der Endung `.csv` oder überschreibt eine frühere CSV
  von autocue, nie eine andere Datei und nie in einen geschützten Ordner (die eingerichtete Library bzw. die Ordner aus
  `setup.protected`, siehe `docs/contract_autocue_ma_einrichtung.md`, Abschnitt 1; auch nicht über einen relativen Pfad); ist die CSV gerade in Excel geöffnet, beginnt der Lauf gar
  nicht erst. `--sicherung` darf ebenfalls nicht in einem geschützten Ordner liegen.
- `zurueck` spielt mehrere Sicherungen derselben Datei nur von der neuesten zur ältesten zurück;
  passt eine Sicherung nicht, nennt die Meldung die neueren.

Exit-Codes (alle Befehle): 0 alles gut, 1 mindestens ein Track fehlgeschlagen oder Lauf
abgebrochen (Strg+C, Stoppdatei, Ausgabe geschlossen), 2 Aufruffehler, 3 Serato läuft, 4 kein
Modell, 5 ein anderer autocue-Lauf hält die Schreibsperre, 6 Ledger- oder Zustandsfehler (nichts
geschrieben), 7 dieser Rechner darf nicht schreiben, 8 Vorbedingung nicht erfüllt (nichts
gestartet, nichts geändert; `einrichten`, `lernen`).

Ausgabe in eine Datei umleiten: über `autocue.cmd` ist umgeleitete Ausgabe UTF-8, in cmd also
einfach `… > vorschlag.txt`. Windows PowerShell liest die Ausgabe eines Programms in der
Codepage der Konsole und verstümmelt dann Umlaute; vorher einmal
`[Console]::OutputEncoding = [Text.Encoding]::UTF8` eingeben (gilt bis zum Schließen des
Fensters). Mit `python -m autocue` statt `autocue.cmd`: vorher `set PYTHONIOENCODING=utf-8` (cmd)
bzw. `$env:PYTHONIOENCODING="utf-8"` (PowerShell).

### Ledger, Zustandsordner und „nie zweimal“

- Jeder Schreibvorgang (auch in Demo-Kopien – nur aus übernommenen Sicherungen, siehe `ledger-import` – und Kopien außerhalb der Bibliothek) und jedes
  Zurücknehmen steht im Ledger: `%LOCALAPPDATA%\autocue\ledger\ledger.jsonl`. Der Zustandsordner
  `%LOCALAPPDATA%\autocue` (nicht synchronisiert) enthält außerdem die Schreibsperre und
  Zwischenspeicher; `info` zeigt, wo er liegt. Nach jedem Lauf, der etwas ins Ledger eingetragen
  hat, kopiert autocue es nach `data\ledger_mirror\<RECHNERNAME>.jsonl` in der Datenwurzel – bei einer
  normalen Einrichtung also nach `%LOCALAPPDATA%\autocue\data\ledger_mirror\`, in denselben Zustandsordner.
  Gegen den Verlust des Windows-Profils hilft der Spiegel deshalb nur, wenn dieser Ordner gesichert wird.
- Ist das Ledger weg (z. B. gelöscht, oder der Zustandsordner ohne Ledger aus einer Sicherung zurückgeholt), der Spiegel aber da, schreibt autocue
  nichts mehr (Exit-Code 6), bis `autocue.cmd ledger-import --aus-spiegel` das Ledger aus dem
  Spiegel zurückgeholt hat – sonst wüsste es nicht mehr, welche Tracks es schon bearbeitet hat.
- Nie zweimal: Ein Bibliothekstrack, dessen Cues von autocue du ganz gelöscht hast, dessen Cues ein
  `zurueck` zurückgenommen hat oder für den das aktive Modell in einem Schreiblauf keine Cues
  vorgeschlagen hat, ist
  „schon bearbeitet“ und bekommt nie wieder automatisch Cues, auch nicht nach Umbenennen oder
  Verschieben. Nur von Hand mit `--erneut` (MusicAutomate tut das nie). Ersetzt eine andere Datei
  den Track (andere Audiodaten), gilt er als neu.

### Für Programme (MusicAutomate)

Verbindlich ist der Vertrag `docs/contract_autocue_ma.md` („autocue-ma/1“) mit der Ergänzung
`docs/contract_autocue_ma_einrichtung.md` (Einrichten, Lernen, Gerät, Raster-Prüfung). Kurz:
- `--ergebnis DATEI` (Endung .json, nicht im Musikordner) schreibt bei jedem Ende, auch einem
  vorzeitigen, ein JSON-Ergebnis; `--json` gibt es als einzige Zeile auf stdout aus. Dann kommt der
  Fortschritt als JSON-Zeilen auf stderr (`{"event": "progress", …}`, `{"event": "track", …}`).
  Gibt es bei `vorschlag`, `zurueck`, `status`, `durchgang`, `ledger-import` und `modell`.
- `--dateiliste DATEI` (`vorschlag`, `status`): Pfade aus einer UTF-8-Datei, einer je Zeile oder
  als JSON-Objekt mit `"path"`.
- `--stopdatei DATEI` (`vorschlag`, `zurueck`): hält zwischen zwei Tracks an, sobald die Datei
  existiert.
- `--cpu` (`vorschlag`, `info`): ohne Grafikkarte rechnen (`CUDA_VISIBLE_DEVICES=-1`); die
  Baum-Modelle gbm und endcue mit 4 Threads (`AUTOCUE_THREADS=4`), die Thread-Zahl von torch
  begrenzt `--cpu` nicht; schon gesetzte `CUDA_VISIBLE_DEVICES`/`AUTOCUE_THREADS` gelten weiter.
  `lernen --neu --cpu` baut das Modell ohne Grafikkarte (nicht empfohlen). Ohne `--cpu` kann bei
  vollem Grafikspeicher ein Modellteil während `vorschlag` auf die CPU umziehen; `vorschlag` nennt das
  einmal je Modellteil auf stderr („Hinweis: Der Grafikspeicher reichte beim Vorschlagen nicht
  (<Grund>) – der Modellteil <Name> hat ab da auf der CPU gerechnet.“, nicht mit `--json`) und im
  Ergebnis als `model.moved`. An einer echten Karte ist dieser Umzug nicht gemessen, nur in Tests.
- `--herkunft cli|musicautomate` (`vorschlag`, `zurueck`): steht so im Ledger.
- `--max N`, `--erneut`, `--endcues nie|gelernt|immer` (`vorschlag`): wie oben.
- In einem Lauf mit `--json`/`--ergebnis` (oder `--herkunft musicautomate`) werden Dateien
  außerhalb der Bibliothek nie vorgeschlagen oder geschrieben („ausserhalb“).
