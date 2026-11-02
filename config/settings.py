"""Typed settings loaded from .env and the process environment.

Rules:
- Secrets are wrapped in ``Secret`` so they never appear in repr, str, or logs.
- The Anthropic key is required only when LLM_PROVIDER=anthropic.
- The process environment overrides the .env file.
- Nothing here hard-codes a wake phrase; WAKE_WORD_MODEL is a model name or path.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
# Non-secret choices made interactively (microphone, later voice) live here so
# scripts can update them without ever touching .env.
DEFAULT_USER_FILE = PROJECT_ROOT / "config" / "user_settings.json"
MASK = "***"

LLM_PROVIDERS = ("ollama", "anthropic")
TTS_PROVIDERS = ("kokoro", "piper", "sapi")
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class SettingsError(ValueError):
    """Raised when configuration is missing or invalid."""


class Secret:
    """Holds a secret string and refuses to reveal it accidentally."""

    __slots__ = ("_value",)

    def __init__(self, value: str | None) -> None:
        self._value = value or ""

    def get(self) -> str:
        """Return the raw value. Only call this where the value is consumed."""
        return self._value

    def is_set(self) -> bool:
        return bool(self._value)

    def __bool__(self) -> bool:
        return self.is_set()

    def __repr__(self) -> str:
        return f"Secret({MASK!r})" if self._value else "Secret(unset)"

    def __str__(self) -> str:
        return MASK if self._value else ""


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    ollama_host: str
    anthropic_api_key: Secret
    anthropic_model: str
    wake_word_model: str
    wake_word_fallback_model: str
    wake_word_threshold: float
    stt_model: str
    tts_provider: str
    tts_voice: str
    sample_rate: int
    audio_input_device: str
    audio_input_hostapi: str
    audio_block_ms: int
    vad_silence_ms: int
    vad_max_utterance_s: int
    vad_threshold: float
    vad_start_timeout_s: float
    emergency_hotkey: str
    log_level: str
    log_dir: Path
    models_dir: Path

    def summary(self) -> dict[str, str]:
        """Printable view. Secrets are shown only as set / not set."""
        out: dict[str, str] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, Secret):
                out[f.name] = "set" if value.is_set() else "not set"
            else:
                out[f.name] = str(value)
        return out


def is_loopback_url(url: str) -> bool:
    """True when the URL points at this machine only."""
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "") in LOOPBACK_HOSTS


def _get_str(env: Mapping[str, str], key: str, default: str) -> str:
    value = env.get(key, "")
    return value.strip() if value and value.strip() else default


def _get_int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = _get_str(env, key, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise SettingsError(f"{key} must be an integer, got {raw!r}") from exc


def _get_float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = _get_str(env, key, str(default))
    try:
        return float(raw)
    except ValueError as exc:
        raise SettingsError(f"{key} must be a number, got {raw!r}") from exc


def _resolve_dir(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_settings(
    env_file: Path | None = DEFAULT_ENV_FILE,
    environ: Mapping[str, str] | None = None,
    user_file: Path | None = DEFAULT_USER_FILE,
) -> Settings:
    """Build Settings from, lowest to highest priority: defaults, the user
    settings JSON, the .env file, the process environment.

    ``environ`` defaults to ``os.environ``; tests pass an explicit mapping.
    """
    from config.user_settings import load_user_settings

    user_values = load_user_settings(user_file) if user_file is not None else {}
    file_values: dict[str, str] = {}
    if env_file is not None and env_file.exists():
        file_values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
    process_values = os.environ if environ is None else environ
    env: dict[str, str] = {**user_values, **file_values, **process_values}

    settings = Settings(
        llm_provider=_get_str(env, "LLM_PROVIDER", "ollama").lower(),
        llm_model=_get_str(env, "LLM_MODEL", "qwen2.5:3b-instruct-q4_K_M"),
        ollama_host=_get_str(env, "OLLAMA_HOST", "http://127.0.0.1:11434"),
        anthropic_api_key=Secret(env.get("ANTHROPIC_API_KEY", "").strip()),
        anthropic_model=_get_str(env, "ANTHROPIC_MODEL", "claude-opus-5-5"),
        wake_word_model=_get_str(env, "WAKE_WORD_MODEL", "hey_jarvis"),
        wake_word_fallback_model=env.get("WAKE_WORD_FALLBACK_MODEL", "hey_jarvis").strip(),
        wake_word_threshold=_get_float(env, "WAKE_WORD_THRESHOLD", 0.5),
        stt_model=_get_str(env, "STT_MODEL", "base.en"),
        tts_provider=_get_str(env, "TTS_PROVIDER", "kokoro").lower(),
        tts_voice=_get_str(env, "TTS_VOICE", "af_heart"),
        sample_rate=_get_int(env, "AUDIO_SAMPLE_RATE", 16000),
        audio_input_device=_get_str(env, "AUDIO_INPUT_DEVICE", ""),
        audio_input_hostapi=_get_str(env, "AUDIO_INPUT_HOSTAPI", ""),
        audio_block_ms=_get_int(env, "AUDIO_BLOCK_MS", 20),
        vad_silence_ms=_get_int(env, "VAD_SILENCE_MS", 700),
        vad_max_utterance_s=_get_int(env, "VAD_MAX_UTTERANCE_S", 15),
        vad_threshold=_get_float(env, "VAD_THRESHOLD", 0.5),
        vad_start_timeout_s=_get_float(env, "VAD_START_TIMEOUT_S", 5.0),
        emergency_hotkey=_get_str(env, "EMERGENCY_HOTKEY", "ctrl+alt+q").lower(),
        log_level=_get_str(env, "LOG_LEVEL", "INFO").upper(),
        log_dir=_resolve_dir(_get_str(env, "LOG_DIR", "logs")),
        models_dir=_resolve_dir(_get_str(env, "MODELS_DIR", "models")),
    )
    _validate(settings)
    return settings


def _validate(s: Settings) -> None:
    if s.llm_provider not in LLM_PROVIDERS:
        raise SettingsError(f"LLM_PROVIDER must be one of {LLM_PROVIDERS}, got {s.llm_provider!r}")
    if s.tts_provider not in TTS_PROVIDERS:
        raise SettingsError(f"TTS_PROVIDER must be one of {TTS_PROVIDERS}, got {s.tts_provider!r}")
    if s.llm_provider == "anthropic" and not s.anthropic_api_key.is_set():
        raise SettingsError("LLM_PROVIDER=anthropic requires ANTHROPIC_API_KEY in .env")
    if not is_loopback_url(s.ollama_host):
        raise SettingsError(
            f"OLLAMA_HOST must be a loopback http URL (127.0.0.1 or localhost), got {s.ollama_host!r}"
        )
    if not 0.0 < s.wake_word_threshold < 1.0:
        raise SettingsError("WAKE_WORD_THRESHOLD must be between 0 and 1 (exclusive)")
    if s.sample_rate != 16000:
        raise SettingsError("AUDIO_SAMPLE_RATE must be 16000; the wake word, VAD and STT models require it")
    if not 10 <= s.audio_block_ms <= 100:
        raise SettingsError("AUDIO_BLOCK_MS must be between 10 and 100")
    if s.vad_silence_ms < 100:
        raise SettingsError("VAD_SILENCE_MS must be at least 100")
    if s.vad_max_utterance_s < 1:
        raise SettingsError("VAD_MAX_UTTERANCE_S must be at least 1")
    if not 0.15 < s.vad_threshold < 1.0:
        raise SettingsError("VAD_THRESHOLD must be between 0.15 and 1 (exclusive)")
    if s.vad_start_timeout_s <= 0:
        raise SettingsError("VAD_START_TIMEOUT_S must be positive")
    if s.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise SettingsError(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {s.log_level!r}")
