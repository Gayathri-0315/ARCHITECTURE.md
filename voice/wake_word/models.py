"""Resolve the configured wake word model to files on disk.

``WAKE_WORD_MODEL`` is either the name of an openWakeWord pretrained model or a
path to a custom ``.onnx`` file (for example ``models/my_wake_word.onnx``).
The phrase shown to the user is derived from that value; no phrase is
hard-coded anywhere.

``WAKE_WORD_FALLBACK_MODEL`` is used when the configured model's file is not
present yet, so the assistant keeps working while a custom model is trained.

All feature/pretrained files live under ``<models_dir>/openwakeword/``.
Downloading is a separate, explicit step; at runtime nothing is fetched.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from config.settings import PROJECT_ROOT

log = logging.getLogger(__name__)

OWW_SUBDIR = "openwakeword"
MELSPEC_FILE = "melspectrogram.onnx"
EMBEDDING_FILE = "embedding_model.onnx"
SILERO_VAD_FILE = "silero_vad.onnx"

# Shape openWakeWord 0.6 feeds a wake model: 16 embedding frames x 96 features.
EXPECTED_INPUT_TAIL = (16, 96)

# Registry of downloadable pretrained models: config name -> released file stem.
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

    @property
    def vad_path(self) -> Path:
        return self.melspec_path.parent / SILERO_VAD_FILE

    def missing_files(self) -> list[Path]:
        return [p for p in (self.model_path, self.melspec_path, self.embedding_path) if not p.exists()]


@dataclass(frozen=True)
class WakeSelection:
    spec: WakeModelSpec
    fallback_used: bool
    note: str = ""


def phrase_from_name(name: str) -> str:
    """File stem -> spoken phrase: underscores/hyphens become spaces, a trailing
    version tag such as ``_v0.1`` is dropped, result is lower case."""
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


def select_wake_model(primary: str, fallback: str, models_dir: Path) -> WakeSelection:
    """Use ``primary`` if its model file exists, else ``fallback``.

    Feature-model files missing affects both equally, so only the wake model
    file itself decides. Raises if neither is usable.
    """
    spec = resolve_wake_model(primary, models_dir)
    if spec.model_path.exists() or not fallback.strip():
        return WakeSelection(spec, False)
    fb = resolve_wake_model(fallback, models_dir)
    if fb.model_path == spec.model_path:
        return WakeSelection(spec, False)
    note = (f"configured wake model {spec.model_path.name} not found; "
            f"using fallback {fb.model_path.name} (say '{fb.display_phrase}')")
    log.warning(note)
    return WakeSelection(fb, True, note)


def validate_model_file(path: Path) -> None:
    """Check a custom .onnx is a openWakeWord-compatible classifier.

    Expects input [batch, 16, 96] and a single score output. Raises
    WakeModelError with an explanation otherwise.
    """
    import onnxruntime as ort

    try:
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as exc:  # corrupt or not an ONNX file
        raise WakeModelError(f"{path.name} is not a loadable ONNX model: {exc.__class__.__name__}") from exc
    inputs, outputs = session.get_inputs(), session.get_outputs()
    if len(inputs) != 1 or len(outputs) != 1:
        raise WakeModelError(f"{path.name}: expected 1 input and 1 output, got {len(inputs)} and {len(outputs)}")
    shape = tuple(inputs[0].shape)
    if len(shape) != 3 or tuple(shape[1:]) != EXPECTED_INPUT_TAIL:
        raise WakeModelError(
            f"{path.name}: input shape {list(shape)} is not [batch, 16, 96]; "
            "it was not trained for openWakeWord's standard feature extractor"
        )
    out_shape = tuple(outputs[0].shape)
    if not out_shape or out_shape[-1] not in (1, "1"):
        raise WakeModelError(f"{path.name}: output shape {list(out_shape)} is not a single score")


def download_wake_models(*specs: WakeModelSpec) -> list[Path]:
    """Fetch the feature models, Silero VAD and any pretrained wake models.

    Network access happens only here. Custom models are never downloaded.
    Returns the files that now exist in the openWakeWord model folder.
    """
    from openwakeword.utils import download_models

    if not specs:
        raise ValueError("no model specs given")
    target = specs[0].melspec_path.parent
    target.mkdir(parents=True, exist_ok=True)
    names = sorted({s.model_path.stem for s in specs if s.pretrained})
    # With an empty list the library would fetch every model; pass a name that
    # matches nothing so only the feature and VAD models are fetched.
    download_models(model_names=names or ["__features_only__"], target_directory=str(target))
    return sorted(p for p in target.iterdir() if p.is_file())
