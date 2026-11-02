"""Startup self-test.

Pure check functions return ``CheckResult``; ``run_selftest`` collects them.
The Ollama check confirms the local server listens on loopback only, so no
other machine can reach the model, and that our configured host is loopback.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from config.logging import redact
from config.settings import LOOPBACK_HOSTS, Settings, is_loopback_url

MIN_PYTHON = (3, 11)


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    required: bool = True

    @property
    def status(self) -> str:
        if self.ok:
            return "PASS"
        return "FAIL" if self.required else "WARN"


def check_python() -> CheckResult:
    version = sys.version_info[:3]
    text = ".".join(map(str, version))
    return CheckResult("python", version >= MIN_PYTHON, f"Python {text}")


def check_settings(settings: Settings) -> CheckResult:
    key_state = "set" if settings.anthropic_api_key.is_set() else "not set"
    detail = (
        f"llm={settings.llm_provider}/{settings.llm_model} tts={settings.tts_provider}/{settings.tts_voice} "
        f"stt={settings.stt_model} wake={settings.wake_word_model} anthropic_key={key_state}"
    )
    return CheckResult("settings", True, detail)


def check_dir_writable(name: str, path: Path) -> CheckResult:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return CheckResult(name, True, str(path))
    except OSError as exc:
        return CheckResult(name, False, f"{path}: {exc.__class__.__name__}")


def check_redaction() -> CheckResult:
    sample = "key sk-ant-api03-ABCDEFGHIJKLMNOP1234 and api_key=abcdefghijklmnopqrstuvwxyz"
    cleaned = redact(sample)
    ok = "sk-ant-api03" not in cleaned and "abcdefghijklmnop" not in cleaned
    return CheckResult("log_redaction", ok, "patterns removed" if ok else "redaction failed")


def check_ollama_host_setting(settings: Settings) -> CheckResult:
    ok = is_loopback_url(settings.ollama_host)
    return CheckResult("ollama_host_config", ok, settings.ollama_host)


def loopback_only(listeners: Iterable[tuple[str, int]], port: int) -> tuple[bool | None, str]:
    """Judge a list of (address, port) LISTEN sockets.

    Returns (True, msg) if every listener on ``port`` is loopback, (False, msg)
    if any is not, and (None, msg) if nothing listens on ``port``.
    """
    addresses = sorted({addr for addr, p in listeners if p == port})
    if not addresses:
        return None, f"nothing is listening on port {port}"
    exposed = [a for a in addresses if a not in LOOPBACK_HOSTS]
    if exposed:
        return False, f"port {port} is exposed on {', '.join(exposed)}; set OLLAMA_HOST=127.0.0.1 for the server"
    return True, f"port {port} listens on {', '.join(addresses)} only"


def ollama_listeners() -> list[tuple[str, int]]:
    """Live TCP LISTEN sockets as (address, port). Requires psutil."""
    import psutil

    out: list[tuple[str, int]] = []
    for conn in psutil.net_connections(kind="tcp"):
        if conn.status == psutil.CONN_LISTEN and conn.laddr:
            out.append((conn.laddr.ip, conn.laddr.port))
    return out


def check_ollama_loopback(settings: Settings, listeners: Iterable[tuple[str, int]] | None = None,
                          required: bool = False) -> CheckResult:
    port = urlparse(settings.ollama_host).port or 11434
    try:
        found = list(listeners) if listeners is not None else ollama_listeners()
    except Exception as exc:  # psutil access errors
        return CheckResult("ollama_loopback", False, f"could not list sockets: {exc.__class__.__name__}", required)
    verdict, message = loopback_only(found, port)
    if verdict is None:
        return CheckResult("ollama_loopback", False, message, required)
    # Exposure on a non-loopback interface is always a hard failure.
    return CheckResult("ollama_loopback", verdict, message, required=True if not verdict else required)


def check_wake_model(settings: Settings) -> CheckResult:
    from voice.wake_word.models import WakeModelError, select_wake_model

    try:
        sel = select_wake_model(settings.wake_word_model, settings.wake_word_fallback_model, settings.models_dir)
    except WakeModelError as exc:
        return CheckResult("wake_model", False, str(exc))
    spec = sel.spec
    missing = spec.missing_files()
    if missing:
        hint = "run: python -m scripts.download_models --wake" if spec.pretrained else f"missing {spec.model_path}"
        return CheckResult("wake_model", False, f"{', '.join(p.name for p in missing)} not found; {hint}", required=False)
    if sel.fallback_used:
        return CheckResult("wake_model", False, sel.note, required=False)
    return CheckResult("wake_model", True, f"{spec.model_path.name} (say '{spec.display_phrase}')")


def run_selftest(settings: Settings, require_ollama: bool = False) -> list[CheckResult]:
    return [
        check_wake_model(settings),
        check_python(),
        check_settings(settings),
        check_dir_writable("log_dir", settings.log_dir),
        check_dir_writable("models_dir", settings.models_dir),
        check_redaction(),
        check_ollama_host_setting(settings),
        check_ollama_loopback(settings, required=require_ollama),
    ]


def has_failures(results: Iterable[CheckResult]) -> bool:
    return any(not r.ok and r.required for r in results)


def format_results(results: Iterable[CheckResult]) -> str:
    lines = ["self-test"]
    for r in results:
        lines.append(f"  [{r.status}] {r.name:<20} {r.detail}")
    return "\n".join(lines)
