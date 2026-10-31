"""Non-secret, machine-local choices saved by interactive scripts.

Stored as a flat JSON object of environment-style keys, for example
``{"AUDIO_INPUT_DEVICE": "Microphone Array (Realtek...)"}``. The file is
gitignored and is never used for secrets; those stay in .env.
"""

from __future__ import annotations

import json
from pathlib import Path

ALLOWED_KEYS = frozenset({"AUDIO_INPUT_DEVICE", "AUDIO_INPUT_HOSTAPI", "TTS_VOICE", "WAKE_WORD_MODEL"})


def load_user_settings(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k in ALLOWED_KEYS and v is not None}


def save_user_settings(path: Path, updates: dict[str, str]) -> dict[str, str]:
    """Merge ``updates`` into the file and return the stored mapping."""
    bad = set(updates) - ALLOWED_KEYS
    if bad:
        raise ValueError(f"keys not allowed in user settings: {sorted(bad)}")
    current = load_user_settings(path)
    current.update({k: str(v) for k, v in updates.items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return current
