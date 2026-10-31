from pathlib import Path

from app.selftest import (
    CheckResult,
    check_dir_writable,
    check_ollama_host_setting,
    check_ollama_loopback,
    check_python,
    check_redaction,
    format_results,
    has_failures,
    loopback_only,
    run_selftest,
)
from config.settings import load_settings


def settings(**env):
    return load_settings(env_file=None, environ=env)


def test_loopback_only_accepts_loopback_listeners():
    ok, msg = loopback_only([("127.0.0.1", 11434), ("::1", 11434), ("0.0.0.0", 80)], 11434)
    assert ok is True
    assert "11434" in msg


def test_loopback_only_rejects_exposed_listener():
    ok, msg = loopback_only([("127.0.0.1", 11434), ("0.0.0.0", 11434)], 11434)
    assert ok is False
    assert "0.0.0.0" in msg


def test_loopback_only_reports_nothing_listening():
    ok, msg = loopback_only([("127.0.0.1", 8080)], 11434)
    assert ok is None
    assert "nothing" in msg


def test_ollama_check_not_running_is_warning_unless_required():
    s = settings()
    r = check_ollama_loopback(s, listeners=[], required=False)
    assert r.ok is False and r.required is False and r.status == "WARN"
    r = check_ollama_loopback(s, listeners=[], required=True)
    assert r.status == "FAIL"


def test_ollama_check_exposed_is_always_failure():
    r = check_ollama_loopback(settings(), listeners=[("0.0.0.0", 11434)], required=False)
    assert r.ok is False and r.required is True and r.status == "FAIL"


def test_ollama_check_loopback_passes():
    r = check_ollama_loopback(settings(), listeners=[("127.0.0.1", 11434)])
    assert r.ok is True and r.status == "PASS"


def test_ollama_check_uses_configured_port():
    r = check_ollama_loopback(settings(OLLAMA_HOST="http://127.0.0.1:12345"), listeners=[("127.0.0.1", 12345)])
    assert r.ok is True


def test_ollama_host_setting_check():
    assert check_ollama_host_setting(settings()).ok is True


def test_python_check_passes_here():
    assert check_python().ok is True


def test_redaction_check():
    assert check_redaction().ok is True


def test_dir_writable(tmp_path: Path):
    assert check_dir_writable("log_dir", tmp_path / "new").ok is True


def test_run_selftest_and_formatting(monkeypatch):
    monkeypatch.setattr("app.selftest.ollama_listeners", lambda: [("127.0.0.1", 11434)])
    results = run_selftest(settings())
    names = [r.name for r in results]
    assert names == [
        "wake_model",
        "python",
        "settings",
        "log_dir",
        "models_dir",
        "log_redaction",
        "ollama_host_config",
        "ollama_loopback",
    ]
    assert not has_failures(results)
    text = format_results(results)
    assert "[PASS] python" in text
    assert "anthropic_key=not set" in text


def test_wake_model_check_missing_is_warning(tmp_path: Path):
    from app.selftest import check_wake_model

    r = check_wake_model(settings(MODELS_DIR=str(tmp_path)))
    assert r.status == "WARN" and "download_models --wake" in r.detail
    r = check_wake_model(settings(WAKE_WORD_MODEL="hey_siri"))
    assert r.status == "FAIL"


def test_has_failures_ignores_optional_checks():
    results = [CheckResult("a", True, ""), CheckResult("b", False, "", required=False)]
    assert not has_failures(results)
    results.append(CheckResult("c", False, ""))
    assert has_failures(results)
