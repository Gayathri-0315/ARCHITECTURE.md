# Phase 1 Plan: Offline Voice Loop

Approved 2026-10-31. Scope: wake word -> VAD -> STT -> LLM -> TTS -> back to listening.
Out of scope: tools, JEV, Laya, security engine, memory, web search.
In scope since 2026-11-02: a display-only island overlay (UI track below).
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
- `WAKE_WORD_MODEL` accepts a pretrained name or a path to a custom `.onnx`; the spoken phrase shown to the user is derived from the file name. A custom model's file name becomes the displayed phrase, so name it after the phrase with underscores.
- The 2 s refractory period is measured in audio time, not wall time, and the model is reset after each detection so one utterance fires once.
- Measured on this laptop: inference 4.6 to 5.5 ms mean per 80 ms chunk; model load 5.6 to 7.3 s, mostly the openwakeword import. Step 7 should load it once at startup, in parallel with the other models.
- Offline check with synthetic Windows voices: both "hey jarvis" samples detected (0.93, 0.83), four other phrases, silence and noise all below 0.08.

## Step 3 notes (2026-10-31)

- Plan change: step 3 does not save `logs/last_utterance.wav`. Raw audio is never written to disk (step 1 rule); the utterance is returned in memory and step 4 transcribes it directly.
- Silero VAD v4 runs via onnxruntime on 512-sample (32 ms) chunks; no torch at runtime. Measured 0.5 to 0.8 ms per chunk.
- Endpointing: start after 96 ms above `VAD_THRESHOLD` (0.5), end after `VAD_SILENCE_MS` (700) below threshold minus 0.15, max `VAD_MAX_UTTERANCE_S` (15), give up after `VAD_START_TIMEOUT_S` (5) without speech. 300 ms pre-roll, 200 ms tail.
- Offline check on synthesized sentences, with and without background noise: utterance length within 0 to 90 ms of the true length, start within about 35 ms, end decided 704 ms after speech stopped. Silence and noise produced no utterance.
- Latency note: the user perceives response time from when they stop talking, so the end-of-speech delay (about 700 ms) adds to the step 7 headline. Lowering `VAD_SILENCE_MS` to 500 is the first lever if the full loop runs long, at the cost of cutting off slow speakers.

## Plan change (2026-10-31): custom wake word moved before step 4 (gate superseded 2026-11-02, see below)

- Step 9 now runs right after step 3. Step 4 (STT) does not start until the custom wake model passes
  `scripts/eval_wake_word.py`: at least 18 of 20 spoken attempts and 0 false triggers in 5 minutes.
- The phrase lives only in configuration (`WAKE_WORD_MODEL`, set in `.env`) and in the model file name.
  No code, test, log template or doc names it; tests use neutral example names.
- `WAKE_WORD_FALLBACK_MODEL` (default `hey_jarvis`) is used automatically while the configured model
  file is missing, and the self-test warns when that happens.
- Custom models are validated on load: input `[batch, 16, 96]`, single score output.
- Training guide and fallback options: `docs/CUSTOM_WAKE_WORD.md`.

## Plan change (2026-11-02): wake-word gate no longer blocks step 4

- The custom wake model is a separate track. Passing `scripts/eval_wake_word.py` (at least 18 of 20
  detections and an acceptable false-trigger count) only decides whether the custom model replaces the
  fallback `hey_jarvis` in `WAKE_WORD_MODEL`. Step 4 and later steps do not wait for it.
- A demo may use `hey_jarvis` if the custom model has not passed.

## UI track (approved 2026-11-02)

Live demo prototype of Phase 1 with a display-only island overlay. Full spec: docs/ARCHITECTURE.md section 30.
Voice steps have priority; U-steps run alongside them with mock events. One step at a time, each confirmed.

| Step | Deliverable | Verify |
|---|---|---|
| U1 | Window shell: pill, top-center, always on top, no taskbar icon, no focus, click-through | `python -m app.ui --preview idle`; idle RAM/CPU measured |
| U2 | Glass, border, highlight, shadow, rotating glow; acrylic time-boxed to about one day, else dark glass | `--preview listening`; decision reported |
| U3 | State machine, spring transitions | `--cycle`, smooth at 60 fps |
| U4 | Waveform, text areas, badges, STOP, latency strip, ready dot | `--preview <state>` |
| U5 | `app/events.py` schema + tests, in-process mock scenario | `--mock`, `pytest` |
| U6 | Event server (127.0.0.1, token, Origin rejection), UI client, `scripts/mock_backend.py` | token tests; kill UI / kill backend tests |
| U7 | After step 7: real events, latency strip from `TurnTimer`, STOP shares the Ctrl+Alt+Q cancel path | live turns |
| U8 | Warm-up + Ready, push-to-talk hotkey (press to start), typed terminal input, demo checklist | 10-turn rehearsal with UI, measured |

Decisions: PySide6 (`PySide6-Essentials`) + Qt Quick. Safety badge reads "No actions - Local only" until the
security engine exists. Typed input lives in the backend terminal; the UI sends only `stop_request`.
