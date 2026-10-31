import io
import logging
from pathlib import Path

from config.logging import REDACTED, RedactingFormatter, redact, setup_logging

FAKE_KEY = "sk-ant-api03-FAKEKEYFAKEKEYFAKEKEY1234"


def test_redact_removes_anthropic_key_pattern():
    out = redact(f"using {FAKE_KEY} now")
    assert FAKE_KEY not in out
    assert REDACTED in out


def test_redact_removes_registered_secret_value():
    out = redact("token=verysecretvalue", secrets=["verysecretvalue"])
    assert "verysecretvalue" not in out


def test_redact_removes_labelled_tokens():
    out = redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123")
    assert "abcdefghijklmnopqrstuvwxyz0123" not in out
    out = redact('api_key="abcdefghijklmnopqrstuvwxyz0123"')
    assert "abcdefghijklmnopqrstuvwxyz0123" not in out


def test_redact_leaves_ordinary_text_alone():
    text = "transcript: open the window please"
    assert redact(text) == text


def test_formatter_redacts_message_and_args():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter(fmt="%(message)s", secrets=["hunter2secret"]))
    logger = logging.getLogger("test.redact")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)

    logger.info("key is %s and password %s", FAKE_KEY, "hunter2secret")
    text = stream.getvalue()
    assert FAKE_KEY not in text
    assert "hunter2secret" not in text
    assert text.count(REDACTED) == 2


def test_setup_logging_writes_redacted_file(tmp_path: Path):
    root = setup_logging("INFO", tmp_path, secrets=["topsecretvalue"])
    logging.getLogger("x").info("value %s and %s", FAKE_KEY, "topsecretvalue")
    for h in root.handlers:
        h.flush()
    content = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert FAKE_KEY not in content
    assert "topsecretvalue" not in content
    assert REDACTED in content
    # Clean up so later tests do not write into tmp_path after it is removed.
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()


def test_setup_logging_is_idempotent(tmp_path: Path):
    setup_logging("INFO", tmp_path)
    root = setup_logging("DEBUG", tmp_path)
    assert len(root.handlers) == 2
    assert root.level == logging.DEBUG
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
