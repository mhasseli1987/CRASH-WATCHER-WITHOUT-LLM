# Crash Watcher — WITHOUT LLM

Run `Run.bat`, choose TURNBAL or CLASSIC, then use START/STOP.
The loop observes 10 results, plays 6 rounds with the prepared plan, then repeats
with 10 new observations until STOP. A confirmed loss doubles the next amount;
a confirmed win resets it to the saved base amount.

Coordinates are local to the supplied 1920x1080 screenshots. Keep the browser
and personal Live Stats panel in place. Local `settings.json` is not committed;
`settings.example.json` documents the current coordinate layout and options.

Navigation and implementation notes: [graphify-out/README.md](graphify-out/README.md).
Refresh the structural index with `graphify build .` after code changes.

Verification: `..\.venv311\Scripts\python.exe -m unittest discover -s tests -v`.
