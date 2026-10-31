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
