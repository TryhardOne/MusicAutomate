# Contract "autocue-ma/1": how MusicAutomate drives autocue

Binding for both sides. autocue implements it; MusicAutomate builds its bridge and a fake
autocue package for its tests against it. Field and value names are fixed;
adding fields later is allowed, renaming or removing is not (that would be schema 2).

## Calling autocue

- Command line: `<python> -P -m autocue <command> <options>`, working folder = the autocue
  folder, environment = the caller's plus `PYTHONPATH=<autocue folder>[;old value]`,
  `PYTHONIOENCODING=utf-8`, `PYTHONUNBUFFERED=1`. MusicAutomate does not set
  `AUTOCUE_LIBRARY` (autocue uses its own library root: its setup file, or, on a computer listed in
  ALLOWED_MACHINES, DEFAULT_LIBRARY_ROOT from the owner file besitzer.lokal.json) and passes `--cpu` to every command that
  loads the model (autocue then sets `CUDA_VISIBLE_DEVICES=-1` and `AUTOCUE_THREADS=4` itself
  unless they are set).
- Input files: `--dateiliste DATEI`, UTF-8, one entry per line, `#` lines and blank lines
  ignored. An entry is either a bare absolute path or a JSON object
  `{"path": "<absolute>", "exported_at": "<ISO>"|null, "overwritten": bool, "source": "musicautomate"}`
  (extra keys are allowed and ignored).
- Result: `--ergebnis DATEI` (a `.json` path outside the music folder). autocue writes the
  result document there atomically on EVERY exit, early exits included (Serato running, no
  model, lock busy, machine not allowed, usage error after parsing, Ctrl+C, stop file). The
  document takes precedence over the exit code. `--json` additionally prints the same
  document as the only stdout line; MusicAutomate uses `--ergebnis` and not `--json`.
- Progress: whenever `--ergebnis` or `--json` is given, autocue writes progress to stderr as
  JSON lines, one object per line, starting with `{"event":`:
  `{"event":"progress","n":3,"total":70,"path":"..."}` and
  `{"event":"track","path":"...","status":"geschrieben"}`. Every other stderr / stdout line
  is human German text (warnings, the normal summary) and is only kept for error reports.
- Stopping: `--stopdatei DATEI` (vorschlag, zurueck): autocue stops between two tracks once
  the file exists; reason `stopdatei`, exit 1. A killed process leaves no half-written file
  (tagwrite replaces atomically; the ledger shows a planned write without outcome, which
  autocue resolves on its next run).
- MusicAutomate never passes `--trotz-serato`, `--ersetzen` or `--erneut`. `--trotz-serato`
  together with `--json` or `--ergebnis` is a usage error (exit 2).

## Exit codes and reasons (every command)

| exit | reason | meaning |
|---|---|---|
| 0 | `ok` | done |
| 1 | `abgebrochen`, `stopdatei`, `ausgabe_geschlossen`, `fehler` | at least one track failed, or the run was interrupted (`abgebrochen` without a cancel by the caller is an internal error in autocue; MusicAutomate shows it as an error) |
| 2 | `aufruffehler` | usage error (also an unknown command: then there is no document - treat a missing document with exit 2 as "command not available") |
| 3 | `serato_laeuft` | Serato is running: nothing (more) was written |
| 4 | `kein_modell` | no usable model |
| 5 | `sperre_belegt` | another autocue run holds the write lock |
| 6 | `ledger_fehler` | ledger / state folder / provenance error: nothing written; also an unusable owner file (besitzer.lokal.json), or a missing one on a computer holding an old autocue folder (every command) |
| 7 | `maschine_nicht_freigegeben` | this computer is not set up for autocue (not allowed: neither set up nor in ALLOWED_MACHINES of the owner file): no writes, no ledger, no training |

## Document envelope (every command)

```json
{"schema": "autocue-ma/1", "format": "autocue-<command>/1", "reason": "ok", "exit": 0,
 "time": "2026-11-22T10:15:00+00:00", "message": "German text, optional",
 "host": "STUDIOPC", "state_dir": "C:/Users/owner/AppData/Local/autocue",
 "model": {"available": true, "version": "werk-20261116", "created": "2026-11-16T02:00:00", "warning": null},
 "serato": {"running": false, "processes": []},
 "<items>": []}
```

`model` and `serato` are present on every command that looks at them (status: model without
loading it - available means the files exist). A reader must ignore unknown fields.

## `status` - what can be done with these files (read-only, no model, no torch import)

`autocue status [PFAD ...] [--dateiliste DATEI] [--durchgang] [--mit-ledger] [--ergebnis DATEI] [--json]`

Reads tags only. Never writes music files. With `--durchgang` it also runs the processing
pass over EVERY tool-written track of the ledger (not only the listed files) and appends
`observed` events to the ledger (the only write; skipped with a warning on another machine).
Items key: `files`, one per listed path, in input order (with `--mit-ledger` followed by the
ledger's other tool tracks, see below):

```json
{"path": "C:/Users/owner/Music/Library/Techno/A - B.mp3", "exists": true,
 "state": "bereit", "grid": true, "cues": 0, "provenance": null, "tool": null,
 "message": "bereit für Cues"}
```

- `state`, first rule that applies:
  `fehlt` (no such file) | `kein_mp3` | `ausserhalb` (not under the library root: never
  written) | `ausgeschlossen` (excluded genre folders: samples on every computer, the folders of
  OWNER_EXCLUDED_FOLDERS in the owner file only on a computer of ALLOWED_MACHINES; the genre folder is the first folder under
  the library root, the same function as vorschlag's: library.genre_folder_of -
  outside the library status says `ausserhalb`, and so does vorschlag in MusicAutomate's runs) | `fehler` (tag
  unreadable) | `schon_bearbeitet` (the user removed all tool cues, an undo took them back,
  or the current model had no proposal for it: not cued automatically again) |
  `wartet_auf_serato` (no Serato BeatGrid with at least one marker: Serato has not analysed
  it yet) | `hat_cues` (has hot cues) | `bereit` (grid, no hot cues).
- `provenance`: `null` (no cues) | `hand` | `tool`.
- `tool`: `null`, or for a file the tool wrote:
  `{"entry": "<ledger id>", "run": "20261121-111714", "written_at": "<ISO>",
    "model_version": "werk-20261116", "end_rule": "never", "grid_source": "serato",
    "cues_written": 5, "status": "unveraendert", "label": false,
    "changes": {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}}`
  with `status` one of `unveraendert`, `korrigiert`, `eigene_cues`, `entfernt`,
  `zurueckgenommen`, `grid_geaendert`, `audio_ersetzt`, `fehlt`, `nicht_lesbar`
  (autocue/corrections.py Status). `label` = this track is a training example.
- Top level: `counts` {state: n}; `runs`: the newest 5 write runs from the ledger (with
  `--mit-ledger` every write run, see below; demo copies are always left out)
  `[{"run", "finished_at", "origin": "cli"|"musicautomate"|"backfill", "written": n, "undoable": n}]`.
- Option `--mit-ledger` (MusicAutomate's module page passes it on every status). After the
  listed files, `files` also holds every tool-written track of the ledger that is not listed:
  the tracks the processing pass looks at (write entries not failed, no demo copies, the
  current entry per current path). With `--durchgang` these are the paths that pass found,
  moves included; without it, `autocue.corrections.tracked_paths`. They come in ledger order,
  are de-duplicated against the listed files (the same file in any spelling: case, 8.3
  names, junctions - the resolved path) and are classified exactly like a listed file (also
  `fehlt` with its `tool` object for a file that is gone).
- With `--mit-ledger` every `files` item carries `"source"`: `"liste"` for a PFAD /
  `--dateiliste` entry (a listed tool track stays `"liste"` and is not added twice) or
  `"ledger"` for an added track. `counts` and the progress events cover all items. `runs`
  then lists EVERY write run of the ledger (newest first, same fields), not only the newest 5.
- Without `--mit-ledger` the document is unchanged. Readers must not rely on `source` being
  present.
- Compatibility: an autocue without the option ends with an argparse error (exit 2, no
  document). MusicAutomate then treats the option as unknown for the session, repeats the
  call without it and shows only its exported tracks.
- With `--durchgang` also `durchgang`:
  `{"tracks": n, "by_status": {status: n}, "labels": n,
    "new_corrections": [{"path", "status", "detected_at", "changes"}]}`
  (`new_corrections` = tracks whose status changed since the previous pass).
- `learning`: the learning object of `lernstand` (contract_autocue_ma_einrichtung.md, section 5;
  `"state": "bereit"|"laeuft"|"fehler"`).

## `vorschlag` - propose and (with `--schreiben`) write

`autocue vorschlag PFAD... | --dateiliste DATEI [--schreiben] [--max N] [--endcues {nie,gelernt,immer}] [--cpu] [--herkunft {cli,musicautomate}] [--stopdatei DATEI] [--ergebnis DATEI] [--json]`
(plus the existing human options).

- Writes only files that have a Serato grid and no hot cues and are not `schon_bearbeitet`
  or excluded. Checks Serato before the batch and again right before every file replace
  (a Serato found stops the batch: reason `serato_laeuft`, exit 3; files written before
  stay written and are listed). Holds the write lock for the batch. Appends the ledger
  `planned` event before every replace. `--max N` caps the number of WRITTEN files; the
  rest are `nicht_geschrieben`. `--endcues` default `nie` (last 24 / last 16 never proposed).
- Items key `files`:
  `{"path", "status", "message", "genre_cluster", "cues": [{"slot": 1, "bar": 16, "ms": 37980, "name": "", "score": 0.91}], "ledger": "<entry id>"|null}`
  with `status` one of `geschrieben` | `vorschlag` (dry run) | `kein_vorschlag` |
  `wartet_auf_serato` | `hat_cues` | `schon_bearbeitet` | `ausgeschlossen` | `ausserhalb` |
  `nicht_geschrieben` (batch stopped before this file, or `--max` reached) | `fehler`.
  Items whose proposal was computed (`vorschlag`, `geschrieben`, `kein_vorschlag`, and
  `nicht_geschrieben` after a proposal) also carry `"grid_check": {"state", "confidence", "from_bar"}`
  (feature `raster/1`; meaning in contract_autocue_ma_einrichtung.md, section 9).
- Top level: `run` (= backup folder name, null on a dry run), `writing`, `origin`,
  `end_rule`, `backup_dir`, `undo`: null | `{"run": "...", "command": "autocue.cmd zurueck --lauf ..."}`, `counts` {status: n}.

## `zurueck` - take a run back

`autocue zurueck SICHERUNG | --lauf RUN | --datei PFAD [--herkunft {cli,musicautomate}] [--stopdatei DATEI] [--ergebnis DATEI] [--json]`

Restores only the cue entries the tool wrote (works after Serato re-saved the file) and
never touches cues the user changed. Items key `files`:
`{"path", "result": "cues_zurueck"|"identisch"|"schon"|"von_dir_geaendert"|"fehler", "message", "kept": ["Trackfarbe", "ID3v1"]}`.
`von_dir_geaendert` is not a failure. Top level: `run`, `counts` {result: n}. Restored
tracks become `schon_bearbeitet`.

## Further commands (supplement; MusicAutomate must cope with exit 2 and no document)

Specified in contract_autocue_ma_einrichtung.md (supplement "Einrichtung und Lernen"):
- `einrichten [--pruefen] --library DIR`, `geraet`, `lernen --neu | --auto | --abbrechen` (sections 3 and 4).
- `lernstand [--ergebnis DATEI]`: the `learning` object above, cheap, no file scan (section 5).
- `modell [--liste | --zurueck | --verwenden ID] [--ergebnis DATEI]`: show, list and switch model versions
  (state matrix in section 8).

An autocue without one of these commands ends with exit 2 and no document; MusicAutomate then treats the
command as not available.
