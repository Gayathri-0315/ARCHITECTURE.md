"""Wake word acceptance test.

    python -m scripts.eval_wake_word                              # configured model, both phases
    python -m scripts.eval_wake_word --model models/<file>.onnx   # test a model without changing config
    python -m scripts.eval_wake_word --phase positive             # only the 20 spoken attempts
    python -m scripts.eval_wake_word --phase negative --minutes 5 # only the false-trigger test

Positive phase: 20 cues; say the phrase at normal distance after each one.
Negative phase: 5 minutes of silence, normal talk and music; every detection
is a false trigger. Pass: at least 18/20 and no false triggers.

Only counts, scores and the model file name are recorded (logs/wake_eval.jsonl).
No audio is saved.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from datetime import datetime, timezone

from app.console import enter_pressed, mmss
from config.logging import setup_logging
from config.settings import SettingsError, load_settings
from security.emergency_stop import EmergencyStop
from voice.audio.devices import list_input_devices, resolve_input_device
from voice.audio.mic import Microphone
from voice.wake_word.detector import WakeWordDetector
from voice.wake_word.evaluation import AttemptTracker, EvalResult
from voice.wake_word.models import WakeModelError, resolve_wake_model, select_wake_model

log = logging.getLogger("scripts.eval_wake_word")

NEGATIVE_SCRIPT = [
    (0.0, "Stay silent."),
    (0.2, "Talk normally about anything (do not say the wake phrase)."),
    (0.6, "Play music or a video with speech."),
]


class Aborted(Exception):
    pass


def wait_for_enter(frames, prompt: str, stop_event: threading.Event) -> None:
    sys.stdout.write(prompt)
    sys.stdout.flush()
    for _ in frames:  # keep draining the mic while waiting
        if stop_event.is_set():
            raise Aborted
        if enter_pressed():
            sys.stdout.write("\n")
            return
    raise Aborted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wake word acceptance test")
    parser.add_argument("--model", help="model to test (pretrained name or .onnx path); default: configured model")
    parser.add_argument("--threshold", type=float, help="override WAKE_WORD_THRESHOLD")
    parser.add_argument("--phase", choices=("both", "positive", "negative"), default="both")
    parser.add_argument("--attempts", type=int, default=20)
    parser.add_argument("--min-hits", type=int, default=None, help="default: 90%% of attempts")
    parser.add_argument("--minutes", type=float, default=5.0, help="negative phase length")
    parser.add_argument("--max-false", type=int, default=0)
    parser.add_argument("--window", type=float, default=4.0, help="seconds to respond after each cue")
    parser.add_argument("--no-wait", action="store_true", help="do not wait for Enter before each phase")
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
    min_hits = args.min_hits if args.min_hits is not None else -(-args.attempts * 9 // 10)

    if note:
        print(f"NOTE: {note}")
    print(f"Loading {spec.model_path.name} ...")
    try:
        detector = WakeWordDetector(spec, threshold)
    except (FileNotFoundError, WakeModelError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    phrase = spec.display_phrase

    result = EvalResult(spec.model_path.name, threshold, min_hits=min_hits, max_false=args.max_false)
    device = resolve_input_device(list_input_devices(), settings.audio_input_device, settings.audio_input_hostapi)
    stop_event = threading.Event()
    mic = Microphone(device.index if device else None, settings.sample_rate, settings.audio_block_ms, stop_event)
    estop = EmergencyStop(settings.emergency_hotkey)
    estop.on_trigger(mic.stop)
    estop.start()

    reason = "finished"
    try:
        with mic:
            frames = mic.frames()
            print(f'Model {spec.model_path.name}, phrase "{phrase}", threshold {threshold:.2f}, mic {mic.device_name}')
            print(f"Abort any time with Ctrl+C or {settings.emergency_hotkey.upper()}.\n")

            if args.phase in ("both", "positive"):
                print(f"POSITIVE TEST: {args.attempts} attempts. After each cue, say \"{phrase}\" once at normal "
                      f"volume from where you normally sit. You have {args.window:.0f} s per attempt.")
                if not args.no_wait:
                    wait_for_enter(frames, "Press Enter to begin ...", stop_event)
                detector.reset()
                tracker = AttemptTracker(args.attempts, args.window, gap_s=2.0, start_at=time.perf_counter() + 1.0)
                for frame in frames:
                    now = time.perf_counter()
                    for ev in detector.process(frame):
                        if tracker.on_detection(now, ev.score) == "hit":
                            r = tracker.results[-1]
                            print(f"  HIT   score {ev.score:.2f}, {r.latency_s:.1f} s after cue")
                            result.hit_scores.append(round(ev.score, 3))
                        else:
                            print(f"  (detection outside a cue window, score {ev.score:.2f})")
                    tracker.observe(detector.last_score)
                    step = tracker.tick(now)
                    if step == "cue":
                        print(f"[{tracker.current:>2}/{args.attempts}] Say \"{phrase}\" now")
                    elif step == "miss":
                        print(f"  miss  (best score {tracker.results[-1].best_score:.2f})")
                    elif step == "done":
                        break
                if tracker.phase.value != "done":
                    raise Aborted
                result.attempts, result.hits, result.unprompted = args.attempts, tracker.hits, len(tracker.unprompted)
                print(f"Positive test: {result.hits}/{result.attempts} detected.\n")

            if args.phase in ("both", "negative"):
                total = args.minutes * 60
                print(f"FALSE-TRIGGER TEST: {args.minutes:g} minutes. Do NOT say \"{phrase}\". Follow the prompts:")
                for frac, text in NEGATIVE_SCRIPT:
                    print(f"  at {mmss(frac * total)}  {text}")
                if not args.no_wait:
                    wait_for_enter(frames, "Press Enter to begin ...", stop_event)
                detector.reset()
                start = time.perf_counter()
                next_hint = 0
                last_draw = 0.0
                max_score = 0.0
                for frame in frames:
                    now = time.perf_counter()
                    elapsed = now - start
                    while next_hint < len(NEGATIVE_SCRIPT) and elapsed >= NEGATIVE_SCRIPT[next_hint][0] * total:
                        sys.stdout.write(f"\r{' ' * 70}\r[{mmss(elapsed)}] {NEGATIVE_SCRIPT[next_hint][1]}\n")
                        next_hint += 1
                    for ev in detector.process(frame):
                        result.false_triggers += 1
                        sys.stdout.write(f"\r{' ' * 70}\r  FALSE TRIGGER at {mmss(elapsed)}, score {ev.score:.2f}\n")
                    max_score = max(max_score, detector.last_score)
                    if now - last_draw >= 0.25:
                        last_draw = now
                        sys.stdout.write(f"\r  {mmss(elapsed)} / {mmss(total)}  false triggers {result.false_triggers}  "
                                         f"max score {max_score:.2f}   ")
                        sys.stdout.flush()
                    if elapsed >= total:
                        break
                else:
                    raise Aborted
                result.negative_seconds = round(time.perf_counter() - start, 1)
                result.max_negative_score = round(max_score, 3)
                print()
            result.complete = True
    except (KeyboardInterrupt, Aborted):
        reason = f"emergency hotkey {settings.emergency_hotkey}" if estop.triggered.is_set() else "Ctrl+C"
    finally:
        estop.stop()

    print(f"\n=== Wake word test: {spec.model_path.name} at threshold {threshold:.2f} ===")
    if not result.complete:
        print(f"Stopped early by {reason}; results are incomplete.")
    for line in result.summary_lines():
        print(line)
    print(f"Mic released cleanly: {mic.closed}")

    record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "phase": args.phase, **result.to_record()}
    out = settings.log_dir / "wake_eval.jsonl"
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    print(f"Saved result to {out}")
    log.info("wake eval: model=%s complete=%s hits=%d/%d false=%d passed=%s",
             result.model_file, result.complete, result.hits, result.attempts, result.false_triggers, result.passed)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
