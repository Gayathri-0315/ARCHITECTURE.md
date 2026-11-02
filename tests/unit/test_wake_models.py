from pathlib import Path

import pytest

from config.settings import PROJECT_ROOT
from voice.wake_word.models import (
    EMBEDDING_FILE,
    MELSPEC_FILE,
    WakeModelError,
    phrase_from_name,
    resolve_wake_model,
)


@pytest.mark.parametrize(
    "name, phrase",
    [
        ("hey_jarvis_v0.1", "hey jarvis"),
        ("hello_computer", "hello computer"),
        ("Hello-Computer-v2", "hello computer"),
        ("alexa_v0.1", "alexa"),
        ("computer", "computer"),
    ],
)
def test_phrase_from_name(name, phrase):
    assert phrase_from_name(name) == phrase


def test_pretrained_name_resolves_under_models_dir(tmp_path: Path):
    spec = resolve_wake_model("hey_jarvis", tmp_path)
    assert spec.pretrained
    assert spec.model_path == tmp_path / "openwakeword" / "hey_jarvis_v0.1.onnx"
    assert spec.melspec_path == tmp_path / "openwakeword" / MELSPEC_FILE
    assert spec.embedding_path == tmp_path / "openwakeword" / EMBEDDING_FILE
    assert spec.display_phrase == "hey jarvis"


def test_pretrained_name_is_case_insensitive(tmp_path: Path):
    assert resolve_wake_model("Hey_Jarvis", tmp_path).pretrained


def test_custom_relative_path_resolves_to_project_root(tmp_path: Path):
    spec = resolve_wake_model("models/hello_computer.onnx", tmp_path)
    assert not spec.pretrained
    assert spec.model_path == (PROJECT_ROOT / "models" / "hello_computer.onnx").resolve()
    assert spec.display_phrase == "hello computer"


def test_custom_path_is_canonicalized(tmp_path: Path):
    spec = resolve_wake_model(str(tmp_path / "a" / ".." / "hello_computer.onnx"), tmp_path)
    assert spec.model_path == (tmp_path / "hello_computer.onnx").resolve()
    assert ".." not in spec.model_path.parts


def test_custom_path_must_be_onnx(tmp_path: Path):
    with pytest.raises(WakeModelError, match=".onnx"):
        resolve_wake_model("models/hello_computer.tflite", tmp_path)


@pytest.mark.parametrize("value", ["", "   ", "hey_siri"])
def test_invalid_values(value, tmp_path: Path):
    with pytest.raises(WakeModelError):
        resolve_wake_model(value, tmp_path)


def test_missing_files_reported(tmp_path: Path):
    spec = resolve_wake_model("hey_jarvis", tmp_path)
    assert len(spec.missing_files()) == 3
    d = tmp_path / "openwakeword"
    d.mkdir()
    for name in (MELSPEC_FILE, EMBEDDING_FILE, "hey_jarvis_v0.1.onnx"):
        (d / name).write_bytes(b"x")
    assert spec.missing_files() == []
