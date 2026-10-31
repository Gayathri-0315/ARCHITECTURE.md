# Manual tests

Each step adds its own section. Run from the project root with the venv active.

## Step 0: scaffold

| # | Action | Pass when |
|---|---|---|
| 0.1 | `pytest tests/ -q` | all tests pass, no network or microphone used |
| 0.2 | `python -m app.main --selftest` | every line is PASS, except `ollama_loopback` may be WARN if Ollama is not running |
| 0.3 | Start Ollama, rerun 0.2 | `ollama_loopback` is PASS and names 127.0.0.1 only |
| 0.4 | `git status` | `.env` never appears (create an empty one to confirm it is ignored) |
| 0.5 | Open `logs/app.log` | settings line shows `anthropic_api_key: not set` or `set`, never a key value |

## Step 1: microphone capture

| # | Action | Pass when |
|---|---|---|
| 1.1 | `python -m scripts.check_mic --select`, pick your mic | choice is saved; `config/user_settings.json` shows the name, never audio |
| 1.2 | Speak, then stay quiet | bar moves with speech; silence sits near the left (about -60 dBFS or lower) |
| 1.3 | Speak loudly close to the mic | `CLIP` appears only when shouting into it |
| 1.4 | Press Ctrl+C | prints `Stopped by: Ctrl+C` and `Mic released cleanly: True` |
| 1.5 | Run again, press Ctrl+Alt+Q | prints `Stopped by: emergency hotkey ctrl+alt+q` and `Mic released cleanly: True` |
| 1.6 | Run again without `--select` | no prompt; the saved mic is used |
| 1.7 | Open `logs/app.log` | `mic open` line names the device and `rate=16000 Hz`; no audio files in `logs/` |

## Step 2: wake word

| # | Action | Pass when |
|---|---|---|
| 2.1 | `python -m scripts.download_models --wake` (once, needs internet) | files listed under `models/openwakeword/`, ends with `Done.` |
| 2.2 | `python -m scripts.check_wake_word`, say the phrase 10 times at normal volume, pausing 3 s between | at least 9 `WAKE` lines |
| 2.3 | Say it from across the room | note how many of 5 are detected (informational) |
| 2.4 | `python -m scripts.check_wake_word --seconds 120` while silent or talking about other things | `detections 0` |
| 2.5 | Read the summary line | inference mean under 20 ms; `Mic released cleanly: True` |
| 2.6 | Stop one run with Ctrl+C and one with Ctrl+Alt+Q | both print `Mic released cleanly: True` |
| 2.7 | If misses are frequent, retry 2.2 with `--threshold 0.35`; if false wakes occur, try `0.6` | record the best value for `WAKE_WORD_THRESHOLD` |
