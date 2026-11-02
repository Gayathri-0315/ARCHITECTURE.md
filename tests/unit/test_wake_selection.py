"""Fallback selection and custom model validation. Uses only temporary files;
the validation tests reuse downloaded openWakeWord files when present."""

import shutil
from pathlib import Path

import pytest

from config.settings import load_settings
from voice.wake_word.models import (
    EMBEDDING_FILE,
    WakeModelError,
    resolve_wake_model,
    select_wake_model,
    validate_model_file,
)

REAL_DIR = load_settings(env_file=None, environ={}, user_file=None).models_dir / "openwakeword"
PRETRAINED_FILE = REAL_DIR / "hey_jarvis_v0.1.onnx"
needs_models = pytest.mark.skipif(not PRETRAINED_FILE.exists(), reason="openWakeWord models not downloaded")


def make_models_dir(tmp_path: Path, pretrained: bool = True) -> Path:
    d = tmp_path / "openwakeword"
    d.mkdir(parents=True)
    for name in ("melspectrogram.onnx", EMBEDDING_FILE):
        (d / name).write_bytes(b"x")
    if pretrained:
        (d / "hey_jarvis_v0.1.onnx").write_bytes(b"x")
    return tmp_path


def test_primary_used_when_its_file_exists(tmp_path: Path):
    models = make_models_dir(tmp_path)
    custom = tmp_path / "my_wake_word.onnx"
    custom.write_bytes(b"x")
    sel = select_wake_model(str(custom), "hey_jarvis", models)
    assert not sel.fallback_used and sel.spec.model_path == custom.resolve()
    assert sel.spec.display_phrase == "my wake word"


def test_fallback_used_when_custom_file_missing(tmp_path: Path):
    models = make_models_dir(tmp_path)
    sel = select_wake_model(str(tmp_path / "my_wake_word.onnx"), "hey_jarvis", models)
    assert sel.fallback_used
    assert sel.spec.pretrained
    assert "my_wake_word.onnx not found" in sel.note
    assert "using fallback" in sel.note


def test_no_fallback_configured_returns_primary(tmp_path: Path):
    models = make_models_dir(tmp_path)
    sel = select_wake_model(str(tmp_path / "my_wake_word.onnx"), "", models)
    assert not sel.fallback_used and not sel.spec.model_path.exists()


def test_same_primary_and_fallback(tmp_path: Path):
    models = make_models_dir(tmp_path, pretrained=False)
    sel = select_wake_model("hey_jarvis", "hey_jarvis", models)
    assert not sel.fallback_used


def test_invalid_fallback_raises(tmp_path: Path):
    models = make_models_dir(tmp_path)
    with pytest.raises(WakeModelError):
        select_wake_model(str(tmp_path / "missing.onnx"), "not_a_model", models)


def test_settings_fallback_default_and_override():
    assert load_settings(env_file=None, environ={}, user_file=None).wake_word_fallback_model == "hey_jarvis"
    s = load_settings(env_file=None, environ={"WAKE_WORD_FALLBACK_MODEL": ""}, user_file=None)
    assert s.wake_word_fallback_model == ""


@needs_models
def test_validate_accepts_openwakeword_classifier(tmp_path: Path):
    custom = tmp_path / "my_wake_word.onnx"
    shutil.copy(PRETRAINED_FILE, custom)
    validate_model_file(custom)


@needs_models
def test_validate_rejects_wrong_input_shape(tmp_path: Path):
    wrong = tmp_path / "my_wake_word.onnx"
    shutil.copy(REAL_DIR / EMBEDDING_FILE, wrong)  # a real ONNX model, but not a wake classifier
    with pytest.raises(WakeModelError, match=r"\[batch, 16, 96\]"):
        validate_model_file(wrong)


def test_validate_rejects_non_onnx_content(tmp_path: Path):
    bad = tmp_path / "my_wake_word.onnx"
    bad.write_bytes(b"this is not an onnx file")
    with pytest.raises(WakeModelError, match="not a loadable ONNX model"):
        validate_model_file(bad)


def test_detector_load_validates_custom_models(tmp_path: Path):
    from voice.wake_word.detector import load_openwakeword_model

    models = make_models_dir(tmp_path)
    bad = tmp_path / "my_wake_word.onnx"
    bad.write_bytes(b"garbage")
    spec = resolve_wake_model(str(bad), models)
    with pytest.raises(WakeModelError):
        load_openwakeword_model(spec)
