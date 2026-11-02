from pathlib import Path

import pytest

from config.settings import Secret, SettingsError, is_loopback_url, load_settings


def test_defaults_without_env_file_or_environ():
    s = load_settings(env_file=None, environ={})
    assert s.llm_provider == "ollama"
    assert s.tts_provider == "kokoro"
    assert s.wake_word_model == "hey_jarvis"
    assert s.stt_model == "base.en"
    assert s.sample_rate == 16000
    assert s.emergency_hotkey == "ctrl+alt+q"
    assert not s.anthropic_api_key.is_set()


def test_env_file_is_read(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text("WAKE_WORD_MODEL=models/my_wake_word.onnx\nVAD_SILENCE_MS=900\n", encoding="utf-8")
    s = load_settings(env_file=env, environ={})
    assert s.wake_word_model == "models/my_wake_word.onnx"
    assert s.vad_silence_ms == 900


def test_process_environment_beats_env_file(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text("STT_MODEL=small.en\n", encoding="utf-8")
    s = load_settings(env_file=env, environ={"STT_MODEL": "tiny.en"})
    assert s.stt_model == "tiny.en"


def test_missing_env_file_is_fine(tmp_path: Path):
    s = load_settings(env_file=tmp_path / "nope.env", environ={})
    assert s.llm_provider == "ollama"


def test_anthropic_provider_requires_key():
    with pytest.raises(SettingsError, match="ANTHROPIC_API_KEY"):
        load_settings(env_file=None, environ={"LLM_PROVIDER": "anthropic"})


def test_anthropic_provider_with_key_loads_and_masks():
    s = load_settings(env_file=None, environ={"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-test-123456789"})
    assert s.anthropic_api_key.is_set()
    assert "sk-ant" not in repr(s)
    assert "sk-ant" not in str(s.anthropic_api_key)
    assert "sk-ant" not in str(s.summary())
    assert s.summary()["anthropic_api_key"] == "set"
    assert s.anthropic_api_key.get() == "sk-ant-test-123456789"


def test_secret_repr_and_truthiness():
    assert repr(Secret("abc")) == "Secret('***')"
    assert repr(Secret("")) == "Secret(unset)"
    assert str(Secret("abc")) == "***"
    assert str(Secret(None)) == ""
    assert bool(Secret("abc")) and not bool(Secret(""))


@pytest.mark.parametrize(
    "environ, match",
    [
        ({"LLM_PROVIDER": "openai"}, "LLM_PROVIDER"),
        ({"TTS_PROVIDER": "cloud"}, "TTS_PROVIDER"),
        ({"OLLAMA_HOST": "http://192.168.1.5:11434"}, "loopback"),
        ({"OLLAMA_HOST": "127.0.0.1:11434"}, "loopback"),
        ({"WAKE_WORD_THRESHOLD": "1.5"}, "WAKE_WORD_THRESHOLD"),
        ({"WAKE_WORD_THRESHOLD": "abc"}, "number"),
        ({"VAD_SILENCE_MS": "soon"}, "integer"),
        ({"AUDIO_SAMPLE_RATE": "44100"}, "16000"),
        ({"LOG_LEVEL": "LOUD"}, "LOG_LEVEL"),
        ({"VAD_THRESHOLD": "0.1"}, "VAD_THRESHOLD"),
        ({"VAD_START_TIMEOUT_S": "0"}, "VAD_START_TIMEOUT_S"),
        ({"AUDIO_BLOCK_MS": "5"}, "AUDIO_BLOCK_MS"),
    ],
)
def test_invalid_values_raise(environ, match):
    with pytest.raises(SettingsError, match=match):
        load_settings(env_file=None, environ=environ)


def test_relative_dirs_resolve_under_project_root():
    s = load_settings(env_file=None, environ={"LOG_DIR": "logs", "MODELS_DIR": "models"})
    assert s.log_dir.is_absolute() and s.log_dir.name == "logs"
    assert s.models_dir.is_absolute() and s.models_dir.name == "models"


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434", True),
        ("http://[::1]:11434", True),
        ("http://0.0.0.0:11434", False),
        ("http://192.168.0.2:11434", False),
        ("https://ollama.example.com", False),
        ("127.0.0.1:11434", False),
    ],
)
def test_is_loopback_url(url, expected):
    assert is_loopback_url(url) is expected
