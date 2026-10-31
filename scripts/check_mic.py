"""Step 1 check: microphone capture with a live level meter.

    python -m scripts.check_mic            # use saved/default device, run until stopped
    python -m scripts.check_mic --select   # pick a microphone and save it
    python -m scripts.check_mic --seconds 5

Stop with Ctrl+C or the emergency hotkey (default Ctrl+Alt+Q). Both paths
close the PortAudio stream and print a release confirmation. No audio is
saved or logged; only device name, sample rate and level statistics.
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time

from config.logging import setup_logging
from config.settings import DEFAULT_USER_FILE, Settings, SettingsError, load_settings
from config.user_settings import save_user_settings
from security.emergency_stop import EmergencyStop
from voice.audio.buffer import SILENCE_DBFS, format_meter, is_clipping, peak_dbfs, rms_dbfs
from voice.audio.devices import InputDevice, format_device_table, list_input_devices, resolve_input_device
from voice.audio.mic import Microphone

log = logging.getLogger("scripts.check_mic")


def choose_device(devices: list[InputDevice]) -> InputDevice | None:
    print(format_device_table(devices))
    while True:
        raw = input("Device number (blank = system default): ").strip()
        if raw == "":
            return None
        if raw.isdigit() and any(d.index == int(raw) for d in devices):
            return next(d for d in devices if d.index == int(raw))
        print("Not an input device number in the list, try again.")


def select_and_save(devices: list[InputDevice]) -> InputDevice | None:
    try:
        chosen = choose_device(devices)
    except EOFError:
        # No interactive input (redirected stdin); do not save anything.
        print("\nNo input available; using the system default microphone without saving.")
        return resolve_input_device(devices, "")
    if chosen is None:
        save_user_settings(DEFAULT_USER_FILE, {"AUDIO_INPUT_DEVICE": "", "AUDIO_INPUT_HOSTAPI": ""})
        print("Saved: system default microphone")
    else:
        save_user_settings(DEFAULT_USER_FILE, {"AUDIO_INPUT_DEVICE": chosen.name, "AUDIO_INPUT_HOSTAPI": chosen.hostapi})
        print(f"Saved: {chosen.name} ({chosen.hostapi}) -> {DEFAULT_USER_FILE.name}")
    return chosen


def run_meter(settings: Settings, device: InputDevice | None, seconds: float | None) -> int:
    stop_event = threading.Event()
    estop = EmergencyStop(settings.emergency_hotkey)
    mic = Microphone(device.index if device else None, settings.sample_rate, settings.audio_block_ms, stop_event)
    # The hotkey callback stops the generator immediately; the stream closes in `finally`.
    estop.on_trigger(mic.stop)
    armed = estop.start()

    peak_hold = SILENCE_DBFS
    clipped_frames = 0
    started = time.perf_counter()
    reason = "finished"
    try:
        with mic:
            started = time.perf_counter()  # measure capture time, not device open time
            print(f"\nListening on: {mic.device_name} @ {mic.actual_rate} Hz, {settings.audio_block_ms} ms blocks")
            print(f"Stop with Ctrl+C{' or ' + settings.emergency_hotkey.upper() if armed else ''}."
                  + ("" if armed else f"  (hotkey not armed: {estop.error})"))
            print("Speak normally; the bar should move. Silence should sit near the left.\n")
            last_draw = 0.0
            for frame in mic.frames():
                level = rms_dbfs(frame)
                peak = peak_dbfs(frame)
                peak_hold = max(peak_hold, peak)
                if is_clipping(frame):
                    clipped_frames += 1
                now = time.perf_counter()
                if now - last_draw >= 0.05:
                    last_draw = now
                    clip = " CLIP" if is_clipping(frame) else "     "
                    sys.stdout.write(f"\r{format_meter(level)} {level:6.1f} dBFS  peak {peak:6.1f}{clip}  t={now - started:5.1f}s")
                    sys.stdout.flush()
                if seconds is not None and now - started >= seconds:
                    break
            if estop.triggered.is_set():
                reason = f"emergency hotkey {settings.emergency_hotkey}"
    except KeyboardInterrupt:
        reason = "Ctrl+C"
    finally:
        estop.stop()

    elapsed = time.perf_counter() - started
    print(f"\n\nStopped by: {reason}")
    print(f"Captured {mic.frames_captured} frames in {elapsed:.1f}s, peak {peak_hold:.1f} dBFS, "
          f"clipped frames {clipped_frames}, overflows {mic.overflows}, dropped {mic.dropped}")
    print(f"Mic released cleanly: {mic.closed}")
    log.info("check_mic done: reason=%s frames=%d elapsed=%.1fs peak_dbfs=%.1f released=%s",
             reason, mic.frames_captured, elapsed, peak_hold, mic.closed)
    return 0 if mic.closed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Microphone capture check with live level meter")
    parser.add_argument("--select", action="store_true", help="choose the microphone and save it")
    parser.add_argument("--seconds", type=float, default=None, help="stop automatically after N seconds")
    parser.add_argument("--list", action="store_true", help="list input devices and exit")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except SettingsError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(settings.log_level, settings.log_dir)

    devices = list_input_devices()
    if not devices:
        print("No input devices found.", file=sys.stderr)
        return 1
    if args.list:
        print(format_device_table(devices))
        return 0

    device: InputDevice | None
    if args.select or (not settings.audio_input_device and sys.stdin.isatty() and not DEFAULT_USER_FILE.exists()):
        device = select_and_save(devices)
    else:
        device = resolve_input_device(devices, settings.audio_input_device, settings.audio_input_hostapi)
        if device is None:
            print(f"Saved microphone {settings.audio_input_device!r} not found; using system default.")
            log.warning("saved input device %r not found, using default", settings.audio_input_device)
            device = resolve_input_device(devices, "")
    return run_meter(settings, device, args.seconds)


if __name__ == "__main__":
    sys.exit(main())
