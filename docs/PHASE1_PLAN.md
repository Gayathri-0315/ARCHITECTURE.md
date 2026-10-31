# Phase 1 Plan: Offline Voice Loop

Approved 2026-10-31. Scope: wake word -> VAD -> STT -> LLM -> TTS -> back to listening.
Out of scope: tools, JEV, Laya, security engine, memory, web search, floating UI.
Everything runs offline at runtime; internet is needed once for downloads.

## Hardware (measured 2026-10-29)

| Item | Value |
|---|---|
| CPU | AMD Ryzen 7 7735HS, 8 cores / 16 threads |
| RAM | 16 GB total; often only ~2 GB free, close heavy apps when testing |
| GPU | Radeon 680M integrated, no CUDA, no ROCm. CPU inference only |
| Disk | ~20 GB free; planned downloads ~3.5 GB |
| Python | 3.12.4 in `.venv` |
| Ollama | 0.40.11 installed; `mistral:7b-instruct-v0.2-q4_K_M` already pulled |

## Library choices

| Stage | Library | Offline |
|---|---|---|
| Audio I/O | sounddevice + numpy | yes |
| Wake word | openWakeWord on onnxruntime; model name or .onnx path from config | yes |
| VAD | Silero VAD ONNX via onnxruntime (no torch at runtime) | yes |
| STT | faster-whisper, `base.en` int8 (benchmark vs `small.en`) | yes |
| LLM | Ollama (local HTTP on 127.0.0.1:11434) behind `LLMProvider`; Anthropic provider optional | yes |
| TTS | Kokoro-82M (kokoro-onnx) first, Piper fallback, behind `TTSProvider` | yes |
| Hotkey | Windows RegisterHotKey via ctypes, in `security/emergency_stop.py` | yes |

LLM candidates: `qwen2.5:3b-instruct-q4_K_M` (primary), `llama3.2:1b-instruct-q4_K_M` (speed fallback),
`mistral:7b-instruct-v0.2-q4_K_M` (quality baseline only). Report only measured numbers.

## Build order

| Step | Deliverable | Verify |
|---|---|---|
| 0 | Folder rename, `docs/ARCHITECTURE.md`, venv, settings, logging + redaction, latency tracker, self-test, unit tests | `pytest tests/ -q`, `python -m app.main --selftest` |
| 1 | `voice/audio/mic.py` + `scripts/check_mic.py` level meter | bars move when speaking |
| 2 | `voice/wake_word/detector.py`, model from config | 10/10 detections, no false wake in 2 min |
| 3 | `voice/vad/` Silero + endpointer, saves `logs/last_utterance.wav` | clean end within ~0.8 s |
| 4 | `voice/speech_to_text/whisper.py`, benchmark base.en vs small.en | text + ms printed |
| 5 | `intelligence/llm/` provider interface, Ollama provider, sentence splitter, system prompt, benchmark | first-token / first-sentence / tok/s measured; Mistral unloaded first; RAM logged |
| 6 | `voice/text_to_speech/` Kokoro + Piper providers, benchmark | time-to-first-audio and real-time factor measured |
| 7 | Full loop, state machine, half-duplex muting, emergency stop, per-turn latency table | 10 turns without restart |
| 8 | Hardening: Ollama down path, conversation window, README with data boundary, barge-in note | Wi-Fi off test passes |
| 9 | Custom wake word model for the real phrase, dropped in `models/`, one config change | step 2 test repeated |

## Adjustments requested at step 0 approval

1. Confirm every package installs on Python 3.12; fall back to 3.11 only if one fails.
2. Step 5: unload Mistral 7B before benchmarking (`ollama stop` / `keep_alive=0`); log process RAM in benchmarks.
3. Emergency stop must cancel the in-flight LLM stream and stop playback immediately, not only set a flag.
   Use Windows `RegisterHotKey`. Ships with a test.
4. Startup self-test confirms Ollama listens on 127.0.0.1 only.
5. System prompt for voice: 1-2 short sentences, no markdown, no lists.
6. All performance figures in step 5 are estimates until measured; report measured numbers only.

## Safety rules in Phase 1

- No `tools` parameter exists anywhere in the LLM provider interface. Output goes to TTS and console only.
- `Ctrl+Alt+Q` stops playback, cancels generation, discards partial text, returns to idle. Twice within 2 s exits.
- Half-duplex: wake word and VAD are not run while speaking, plus a 300 ms cooldown after playback.
- Data boundary: microphone audio never leaves the machine. With `LLM_PROVIDER=ollama` nothing leaves the
  machine. With `LLM_PROVIDER=anthropic` the transcript, in-session history and system prompt go to Anthropic.
- Conversation history lives in memory only. Transcripts are not logged by default.
- Secrets: `.env` is gitignored, never read by Claude, masked in repr, redacted in logs.

## Latency budget (headline: speech end -> first audio)

| Stage | Budget |
|---|---|
| STT | <= 700 ms |
| LLM first token | <= 600 ms |
| LLM first sentence | <= 1200 ms |
| TTS first audio | <= 500 ms |
| Headline | <= 2500 ms, target under 3 s |

## Deferred

- Voice barge-in (interrupting the assistant by speaking) needs echo cancellation or headphones.
- Anthropic provider is written against a mocked client; live test waits for a key.

## Step 1 notes (2026-10-31)

- Microphone is stored by name plus host API in gitignored `config/user_settings.json`, because PortAudio indices change when devices are plugged in.
- Your WASAPI microphone entry rejects 16 kHz in shared mode. The mic opens it with Windows `auto_convert`, so frames arrive at 16 kHz without our resampler. A scipy resampler remains as the last fallback.
- The emergency stop listener uses `RegisterHotKey` on its own thread. Callbacks run immediately on that thread; the mic registers `stop()` so capture ends without waiting for a poll.

## Step 2 notes (2026-10-31)

- Wake model files live in `models/openwakeword/` (gitignored), fetched once by `scripts/download_models.py --wake`. That download also brings `silero_vad.onnx`, which step 3 reuses.
- `WAKE_WORD_MODEL` accepts a pretrained name or a path to a custom `.onnx`; the spoken phrase shown to the user is derived from the file name. For the custom phrase in step 9, the output file should be named `hey_prism.onnx` so the derived phrase reads "hey prism".
- The 2 s refractory period is measured in audio time, not wall time, and the model is reset after each detection so one utterance fires once.
- Measured on this laptop: inference 4.6 to 5.5 ms mean per 80 ms chunk; model load 5.6 to 7.3 s, mostly the openwakeword import. Step 7 should load it once at startup, in parallel with the other models.
- Offline check with synthetic Windows voices: both "hey jarvis" samples detected (0.93, 0.83), four other phrases, silence and noise all below 0.08.
