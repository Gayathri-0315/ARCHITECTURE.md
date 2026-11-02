"""Step 3 check: voice activity detection and end-of-speech detection.

    python -m scripts.check_vad             # press Enter, then speak; repeats
    python -m scripts.check_vad --wake      # say the wake word, then speak
    python -m scripts.check_vad --auto      # listen again right after each utterance
    python -m scripts.check_vad --rounds 5

For each utterance it prints why it ended, how long you spoke, and how long
after you stopped it decided you were done. Audio stays in memory and is
discarded; nothing is saved or logged except timings.
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time

from app.console import enter_pressed
from config.logging import setup_logging
from config.settings import Settings, SettingsError, load_settings
from security.emergency_stop import EmergencyStop
from voice.audio.devices import list_input_devices, resolve_input_device
from voice.audio.mic import Microphone
from voice.vad.endpointer import EndpointConfig, State, UtteranceRecorder
from voice.vad.silero import CHUNK_SAMPLES, SileroVAD
from voice.wake_word.models import WakeModelError, select_wake_model

log = logging.getLogger("scripts.check_vad")


def prob_bar(p: float, threshold: float, width: int = 24) -> str:
    filled = int(round(max(0.0, min(1.0, p)) * width))
    cells = ["#" if i < filled else "-" for i in range(width)]
    mark = int(round(threshold * width))
    if 0 <= mark < width:
        cells[mark] = "|"
    return "[" + "".join(cells) + "]"


def endpoint_config(settings: Settings) -> EndpointConfig:
    return EndpointConfig(
        frame_ms=CHUNK_SAMPLES / 16.0,
        threshold=settings.vad_threshold,
        silence_ms=settings.vad_silence_ms,
        max_utterance_s=settings.vad_max_utterance_s,
        start_timeout_s=settings.vad_start_timeout_s,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VAD and end-of-speech check")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--wake", action="store_true", help="start listening on the wake word")
    mode.add_argument("--auto", action="store_true", help="start listening immediately, every round")
    parser.add_argument("--rounds", type=int, default=0, help="stop after N utterances (0 = until stopped)")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
        spec = select_wake_model(settings.wake_word_model, settings.wake_word_fallback_model, settings.models_dir).spec
    except (SettingsError, WakeModelError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(settings.log_level, settings.log_dir)

    try:
        vad = SileroVAD(spec.vad_path)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    cfg = endpoint_config(settings)
    recorder = UtteranceRecorder(vad, cfg)

    detector = None
    if args.wake:
        from voice.wake_word.detector import WakeWordDetector

        print(f"Loading wake word model {spec.model_path.name} ...")
        detector = WakeWordDetector(spec, settings.wake_word_threshold)

    device = resolve_input_device(list_input_devices(), settings.audio_input_device, settings.audio_input_hostapi)
    stop_event = threading.Event()
    mic = Microphone(device.index if device else None, settings.sample_rate, settings.audio_block_ms, stop_event)
    estop = EmergencyStop(settings.emergency_hotkey)
    estop.on_trigger(mic.stop)
    armed = estop.start()

    trigger_text = (f'Say "{spec.display_phrase}"' if args.wake else "Listening" if args.auto else "Press Enter")
    reason = "finished"
    results = []
    inference_ms: list[float] = []
    try:
        with mic:
            print(f"Mic: {mic.device_name} @ {mic.actual_rate} Hz. VAD threshold {cfg.threshold:.2f}, "
                  f"end after {cfg.silence_ms:.0f} ms of silence, max {cfg.max_utterance_s:.0f} s.")
            print(f"Stop with Ctrl+C{' or ' + settings.emergency_hotkey.upper() if armed else ''}.\n")
            prompted = False
            last_draw = 0.0
            for frame in mic.frames():
                if not recorder.listening:
                    recorder.feed_idle(frame)
                    if not prompted:
                        sys.stdout.write(f"{trigger_text}, then speak a sentence ...")
                        sys.stdout.flush()
                        prompted = True
                    if detector is not None:
                        start = bool(detector.process(frame))
                    else:
                        start = args.auto or enter_pressed()
                    if start:
                        recorder.begin()
                        sys.stdout.write("\n")
                    continue

                utt = recorder.feed(frame)
                inference_ms.append(vad.last_inference_ms)
                now = time.perf_counter()
                if utt is None:
                    if now - last_draw >= 0.06:
                        last_draw = now
                        state = recorder.state.value.upper()
                        sys.stdout.write(f"\r{prob_bar(recorder.last_prob, cfg.threshold)} p={recorder.last_prob:.2f}  {state:<9}")
                        sys.stdout.flush()
                    continue

                results.append(utt)
                if utt.has_speech:
                    sys.stdout.write(
                        f"\r{' ' * 60}\r#{len(results)} ended by {utt.reason.value}: spoke {utt.speech_ms / 1000:.2f} s, "
                        f"started after {utt.wait_ms / 1000:.2f} s, end detected {utt.endpoint_delay_ms:.0f} ms "
                        f"after you stopped, clip {utt.duration_ms / 1000:.2f} s\n\n"
                    )
                else:
                    sys.stdout.write(f"\r{' ' * 60}\r#{len(results)} ended by {utt.reason.value}: no speech heard\n\n")
                sys.stdout.flush()
                del utt  # audio is discarded
                prompted = False
                if detector is not None:
                    detector.reset()
                if args.rounds and len(results) >= args.rounds:
                    break
            if estop.triggered.is_set():
                reason = f"emergency hotkey {settings.emergency_hotkey}"
    except KeyboardInterrupt:
        reason = "Ctrl+C"
    finally:
        estop.stop()

    spoken = [u for u in results if u.has_speech]
    print(f"\n\nStopped by: {reason}")
    print(f"Utterances: {len(results)} ({len(spoken)} with speech)")
    if spoken:
        delays = sorted(u.endpoint_delay_ms for u in spoken)
        print(f"End-of-speech delay: min {delays[0]:.0f} ms, max {delays[-1]:.0f} ms (setting {cfg.silence_ms:.0f} ms)")
    if inference_ms:
        inference_ms.sort()
        mean = sum(inference_ms) / len(inference_ms)
        print(f"VAD inference per 32 ms chunk: mean {mean:.2f} ms, max {inference_ms[-1]:.2f} ms")
    print(f"Mic released cleanly: {mic.closed}")
    log.info("check_vad done: reason=%s utterances=%d spoken=%d released=%s", reason, len(results), len(spoken), mic.closed)
    return 0 if mic.closed else 1


if __name__ == "__main__":
    sys.exit(main())
