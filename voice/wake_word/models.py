"""Resolve the configured wake word model to files on disk.

``WAKE_WORD_MODEL`` is either the name of an openWakeWord pretrained model
(``hey_jarvis``) or a path to a custom ``.onnx`` file (``models/hey_prism.onnx``).
The phrase shown to the user is derived from that value; no phrase is
hard-coded anywhere.

All model files live under ``<models_dir>/openwakeword/``. Downloading is a
separate, explicit step (``python -m scripts.download_models --wake``); at
runtime nothing is fetched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from config.settings import PROJECT_ROOT

OWW_SUBDIR = "openwakeword"
MELSPEC_FILE = "melspectrogram.onnx"
EMBEDDING_FILE = "embedding_model.onnx"
SILERO_VAD_FILE = "silero_vad.onnx"

# Pretrained openWakeWord models: config name -> released file stem.
PRETRAINED: dict[str, str] = {
    "alexa": "alexa_v0.1",
    "hey_mycroft": "hey_mycroft_v0.1",
    "hey_jarvis": "hey_jarvis_v0.1",
    "hey_rhasspy": "hey_rhasspy_v0.1",
}


class WakeModelError(ValueError):
    pass


@dataclass(frozen=True)
class WakeModelSpec:
    config_value: str
    model_path: Path
    melspec_path: Path
    embedding_path: Path
    pretrained: bool

    @property
    def display_phrase(self) -> str:
        return phrase_from_name(self.model_path.stem)

    def missing_files(self) -> list[Path]:
        return [p for p in (self.model_path, self.melspec_path, self.embedding_path) if not p.exists()]


def phrase_from_name(name: str) -> str:
    """'hey_jarvis_v0.1' -> 'hey jarvis'; 'hey-prism' -> 'hey prism'."""
    stem = re.sub(r"[_-]v\d+(\.\d+)*$", "", name)
    words = [w for w in re.split(r"[_\-\s]+", stem) if w]
    return " ".join(words).lower()


def resolve_wake_model(config_value: str, models_dir: Path) -> WakeModelSpec:
    value = config_value.strip()
    if not value:
        raise WakeModelError("WAKE_WORD_MODEL is empty")
    oww_dir = models_dir / OWW_SUBDIR
    common = {"melspec_path": oww_dir / MELSPEC_FILE, "embedding_path": oww_dir / EMBEDDING_FILE}

    key = value.lower()
    if key in PRETRAINED:
        return WakeModelSpec(value, oww_dir / f"{PRETRAINED[key]}.onnx", pretrained=True, **common)

    if value.lower().endswith(".onnx") or "/" in value or "\\" in value:
        path = Path(value)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path = path.resolve()  # canonicalize (.., symlinks) before use
        if path.suffix.lower() != ".onnx":
            raise WakeModelError(f"custom wake word model must be an .onnx file, got {value!r}")
        return WakeModelSpec(value, path, pretrained=False, **common)

    raise WakeModelError(
        f"unknown wake word model {value!r}; use one of {sorted(PRETRAINED)} or a path to a .onnx file"
    )


def download_wake_models(spec: WakeModelSpec) -> list[Path]:
    """Fetch the feature models, Silero VAD and (if pretrained) the wake model.

    Network access happens only here. Returns the files that now exist.
    """
    from openwakeword.utils import download_models

    target = spec.melspec_path.parent
    target.mkdir(parents=True, exist_ok=True)
    names = [spec.model_path.stem] if spec.pretrained else []
    # With an empty list the library would fetch every model; pass a name that
    # matches nothing so only the feature and VAD models are fetched.
    download_models(model_names=names or ["__features_only__"], target_directory=str(target))
    return sorted(p for p in target.iterdir() if p.is_file())
