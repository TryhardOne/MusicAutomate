@echo off
rem autocue from any folder without pip install:
rem   <folder of this file>\autocue.cmd vorschlag / zurueck / info / status / modell ...
rem Puts this folder in front of PYTHONPATH for this call only (setlocal), passes every
rem argument through unchanged and returns Python's exit code:
rem   0 alles gut, 1 mindestens ein Track fehlgeschlagen oder Lauf abgebrochen, 2 Aufruffehler,
rem   3 Serato laeuft, 4 kein Modell, 5 ein anderer autocue-Lauf schreibt gerade (Sperre belegt),
rem   6 Ledger- oder Zustandsfehler, 7 dieser Rechner ist nicht eingerichtet (darf nicht schreiben),
rem   8 Vorbedingung nicht erfuellt (nichts gestartet, nichts geaendert).
rem -P: the current folder is not put on sys.path, so files there cannot shadow modules.
rem -B: no .pyc files are written (this folder may lie in a synced repository).
rem PYTHONIOENCODING=utf-8 (unless already set): redirected output keeps its umlauts;
rem the console itself always gets Unicode from Python.
rem DisableDelayedExpansion: with delayed expansion on (cmd /V:ON or the registry), cmd
rem would drop every "!" in the arguments, and library file names can contain one.
setlocal EnableExtensions DisableDelayedExpansion
set "_AUTOCUE_HOME=%~dp0"
set "_AUTOCUE_HOME=%_AUTOCUE_HOME:~0,-1%"
set "_AUTOCUE_PATH=%_AUTOCUE_HOME%"
if defined PYTHONPATH set "_AUTOCUE_PATH=%_AUTOCUE_HOME%;%PYTHONPATH%"
set "PYTHONPATH=%_AUTOCUE_PATH%"
set "_AUTOCUE_HOME="
set "_AUTOCUE_PATH="
if not defined PYTHONIOENCODING set "PYTHONIOENCODING=utf-8"
python -P -B -m autocue %*
exit /b %ERRORLEVEL%
