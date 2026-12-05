# Project navigation

Query `graph.json` before broad source searches. Rebuild with `graphify build .`
after code changes; the index is updated manually.

- `Run.bat` -> `launch.py` -> `main.py` -> `cw/ui.py`.
- `cw/engine.py`: screen OCR, entry execution, verified site auto cashout setting,
  round boundaries and session event log.
- `cw/batch.py`: ten distinct observations, frozen five-round plan, overlap merging.
- `cw/stakes.py`: exact Decimal stakes, double after confirmed loss, reset after win.
- `cw/rules.py`: enabled pattern rules and multiplier-to-color thresholds.
- `cw/settings.py` / local `settings.json`: coordinates, rules and selected mode.
- `cw/capture.py`, `cw/ocr.py`, `cw/clicker.py`: image capture, text parsing, Windows input.
- `tests/test_batch.py`: duplicate history, ten-result threshold, five-round lifecycle,
  stop behavior and failed cashout readback.

The saved coordinates assume a 1920x1080 desktop with the browser at the position
in the supplied screenshots. Do not move/resize the browser during a run.
Each START collects ten results (the initial six visible results count), prepares
five decisions, executes up to five entries, then collects ten NEW results and
repeats until STOP. The five played rounds are not reused as observation samples.
No results during those
five rounds change the prepared decisions. Classic chooses an exit target from
the ten results capped by `cashout_target`, writes it to the site's Auto cash out
input and verifies the value before placing a bet. Pattern/frequency decisions
are heuristics; the graph and tests do not establish predictive accuracy.

The base stake is read from the Amount input the first time each mode starts and
saved in local `settings.json` under `base_stakes`. Losses double the next amount;
any win resets it to the base. This progression survives cycle boundaries. A new
START starts at the saved base. Change that local setting to choose a new base.
Both input amounts and auto cashout values must pass OCR readback before entry.

Keep the personal Live Stats panel open in the screenshot position. A personal
Win or Lose counter must increase by exactly one and be read consistently twice.
Only then, after the round boundary is observed, does the stake change. Missing,
reset or ambiguous counters stop execution instead of assuming a loss or win.
Do not place other bets manually while this counter-based tracking is active.

`session-events.jsonl` distinguishes sent entry clicks, personal counter-confirmed
outcomes, next stake, verified settings, cycle completion and failures. Sent
clicks alone do not establish site acceptance or credited payouts. Tests use
fictional values and mocked input; live betting has not been exercised by the agent.
