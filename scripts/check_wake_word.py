"""Step 2 check: wake word detection on the live microphone.

    python -m scripts.check_wake_word                 # run until Ctrl+C / Ctrl+Alt+Q
    python -m scripts.check_wake_word --seconds 120   # false-wake test: stay quiet or talk normally
    python -m scripts.check_wake_word --threshold 0.6

Shows the live score, prints each detection, and reports per-chunk inference
time. Only scores and timings are logged, never audio.
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time

from config.logging import setup_logging
from config.settings import SettingsError, load_settings
from security.emergency_stop import EmergencyStop
from voice.audio.devices import list_input_devices, resolve_input_device
from voice.audio.mic import Microphone
from voice.wake_word.detector import CHUNK_SAMPLES, WakeWordDetector
from voice.wake_word.models import WakeModelError, resolve_wake_model, select_wake_model

log = logging.getLogger("scripts.check_wake_word")
CHUNK_MS = CHUNK_SAMPLES / 16.0


def score_bar(score: float, threshold: float, width: int = 30) -> str:
    filled = int(round(max(0.0, min(1.0, score)) * width))
    mark = int(round(threshold * width))
    cells = ["#" if i < filled else "-" for i in range(width)]
    if 0 <= mark < width:
        cells[mark] = "|"
    return "[" + "".join(cells) + "]"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wake word check on the live microphone")
    parser.add_argument("--seconds", type=float, default=None, help="stop automatically after N seconds")
    parser.add_argument("--threshold", type=float, default=None, help="override WAKE_WORD_THRESHOLD")
    parser.add_argument("--model", help="model to run (pretrained name or .onnx path); default: configured model")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
        if args.model:
            spec, note = resolve_wake_model(args.model, settings.models_dir), ""
        else:
            sel = select_wake_model(settings.wake_word_model, settings.wake_word_fallback_model, settings.models_dir)
            spec, note = sel.spec, sel.note
    except (SettingsError, WakeModelError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(settings.log_level, settings.log_dir)
    threshold = args.threshold if args.threshold is not None else settings.wake_word_threshold

    if note:
        print(f"NOTE: {note}")
    print(f"Loading wake word model {spec.model_path.name} ...")
    t_load = time.perf_counter()
    try:
        detector = WakeWordDetector(spec, threshold)
    except (FileNotFoundError, WakeModelError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    load_ms = (time.perf_counter() - t_load) * 1000

    device = resolve_input_device(list_input_devices(), settings.audio_input_device, settings.audio_input_hostapi)
    stop_event = threading.Event()
    mic = Microphone(device.index if device else None, settings.sample_rate, settings.audio_block_ms, stop_event)
    estop = EmergencyStop(settings.emergency_hotkey)
    estop.on_trigger(mic.stop)
    armed = estop.start()

    reason = "finished"
    detections: list[float] = []
    max_score = 0.0
    started = time.perf_counter()
    try:
        with mic:
            started = time.perf_counter()
            print(f"Model loaded in {load_ms:.0f} ms. Mic: {mic.device_name} @ {mic.actual_rate} Hz")
            print(f'Say "{spec.display_phrase}". Threshold {threshold:.2f} (the | in the bar).')
            print(f"Stop with Ctrl+C{' or ' + settings.emergency_hotkey.upper() if armed else ''}.\n")
            last_draw = 0.0
            for frame in mic.frames():
                for event in detector.process(frame):
                    t = event.at - started
                    detections.append(t)
                    sys.stdout.write(
                        f"\r{' ' * 78}\rWAKE #{len(detections):<3} score {event.score:.2f}  at t={t:6.1f}s  "
                        f"inference {event.inference_ms:.1f} ms\n"
                    )
                max_score = detector.max_score
                now = time.perf_counter()
                if now - last_draw >= 0.08:
                    last_draw = now
                    sys.stdout.write(
                        f"\r{score_bar(detector.last_score, threshold)} {detector.last_score:.2f}  "
                        f"detections {len(detections):<3} t={now - started:6.1f}s"
                    )
                    sys.stdout.flush()
                if args.seconds is not None and now - started >= args.seconds:
                    break
            if estop.triggered.is_set():
                reason = f"emergency hotkey {settings.emergency_hotkey}"
    except KeyboardInterrupt:
        reason = "Ctrl+C"
    finally:
        estop.stop()

    elapsed = time.perf_counter() - started
    st = detector.stats
    print(f"\n\nStopped by: {reason}")
    print(f"Ran {elapsed:.1f}s, {st.count} chunks of {CHUNK_MS:.0f} ms, detections {len(detections)}, max score {max_score:.2f}")
    print(f"Inference per chunk: mean {st.mean():.1f} ms, p95 {st.p95():.1f} ms, max {st.max():.1f} ms "
          f"(budget 20 ms, must stay under {CHUNK_MS:.0f} ms)")
    print(f"Mic released cleanly: {mic.closed}")
    log.info(
        "check_wake_word done: reason=%s elapsed=%.1fs chunks=%d detections=%d max_score=%.3f "
        "infer_mean=%.2fms infer_p95=%.2fms infer_max=%.2fms model_load=%.0fms",
        reason, elapsed, st.count, len(detections), max_score, st.mean(), st.p95(), st.max(), load_ms,
    )
    return 0 if mic.closed else 1


if __name__ == "__main__":
    sys.exit(main())
