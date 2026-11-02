"""One-time model downloads. This is the only part of Phase 1 that uses the internet.

    python -m scripts.download_models --wake    # openWakeWord feature models, Silero VAD, configured wake model

Files go to models/ (gitignored). Later steps add --stt, --tts.
"""

from __future__ import annotations

import argparse
import sys

from config.settings import SettingsError, load_settings
from voice.wake_word.models import WakeModelError, download_wake_models, resolve_wake_model


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download model files into models/")
    parser.add_argument("--wake", action="store_true", help="wake word + feature + Silero VAD models")
    args = parser.parse_args(argv)
    if not args.wake:
        parser.print_help()
        return 1

    try:
        settings = load_settings()
        spec = resolve_wake_model(settings.wake_word_model, settings.models_dir)
        specs = [spec]
        if settings.wake_word_fallback_model:
            specs.append(resolve_wake_model(settings.wake_word_fallback_model, settings.models_dir))
    except (SettingsError, WakeModelError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    print(f"Downloading openWakeWord files to {spec.melspec_path.parent}")
    if not spec.pretrained:
        print(f"Custom wake model {spec.model_path.name} is never downloaded; copy it into place yourself.")
    files = download_wake_models(*specs)
    for f in files:
        print(f"  {f.name:<28} {f.stat().st_size / 1e6:6.2f} MB")
    missing = [p for s in specs if s.pretrained for p in s.missing_files()]
    if missing:
        print("Still missing: " + ", ".join(str(p) for p in missing), file=sys.stderr)
        return 1
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
