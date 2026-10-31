import json
from pathlib import Path

import pytest

from config.settings import load_settings
from config.user_settings import load_user_settings, save_user_settings


def test_missing_file_is_empty(tmp_path: Path):
    assert load_user_settings(tmp_path / "none.json") == {}


def test_save_then_load_roundtrip(tmp_path: Path):
    path = tmp_path / "nested" / "user_settings.json"
    stored = save_user_settings(path, {"AUDIO_INPUT_DEVICE": "USB Headset", "AUDIO_INPUT_HOSTAPI": "MME"})
    assert stored == {"AUDIO_INPUT_DEVICE": "USB Headset", "AUDIO_INPUT_HOSTAPI": "MME"}
    assert load_user_settings(path) == stored
    save_user_settings(path, {"AUDIO_INPUT_HOSTAPI": "Windows WASAPI"})
    assert load_user_settings(path)["AUDIO_INPUT_HOSTAPI"] == "Windows WASAPI"
    assert load_user_settings(path)["AUDIO_INPUT_DEVICE"] == "USB Headset"


def test_secret_keys_are_refused(tmp_path: Path):
    with pytest.raises(ValueError, match="not allowed"):
        save_user_settings(tmp_path / "u.json", {"ANTHROPIC_API_KEY": "x"})


def test_unknown_keys_in_file_are_ignored(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text(json.dumps({"ANTHROPIC_API_KEY": "leak", "AUDIO_INPUT_DEVICE": "Mic"}), encoding="utf-8")
    assert load_user_settings(path) == {"AUDIO_INPUT_DEVICE": "Mic"}


def test_corrupt_file_is_ignored(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_user_settings(path) == {}
    path.write_text("[1,2]", encoding="utf-8")
    assert load_user_settings(path) == {}


def test_precedence_user_file_below_env_file_below_process(tmp_path: Path):
    user = tmp_path / "u.json"
    save_user_settings(user, {"AUDIO_INPUT_DEVICE": "FromUser", "TTS_VOICE": "user_voice"})
    env = tmp_path / ".env"
    env.write_text("TTS_VOICE=env_voice\n", encoding="utf-8")

    s = load_settings(env_file=env, environ={}, user_file=user)
    assert s.audio_input_device == "FromUser"
    assert s.tts_voice == "env_voice"

    s = load_settings(env_file=env, environ={"TTS_VOICE": "proc_voice"}, user_file=user)
    assert s.tts_voice == "proc_voice"


def test_settings_without_user_file(tmp_path: Path):
    s = load_settings(env_file=None, environ={}, user_file=None)
    assert s.audio_input_device == ""
    assert s.audio_block_ms == 20
