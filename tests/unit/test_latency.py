import json
from pathlib import Path

import pytest

from app.latency import BUDGETS_MS, DERIVED, STAGES, LatencyLog, TurnTimer


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def __call__(self) -> float:
        return self.t


def make_turn() -> tuple[TurnTimer, FakeClock]:
    clock = FakeClock()
    timer = TurnTimer(turn_id=1, clock=clock)
    timer.mark("wake_detected")
    clock.advance(0.5)
    timer.mark("speech_start")
    clock.advance(2.0)
    timer.mark("speech_end")
    clock.advance(0.6)
    timer.mark("stt_done")
    clock.advance(0.4)
    timer.mark_once("llm_first_token")
    clock.advance(0.5)
    timer.mark_once("llm_first_sentence")
    clock.advance(0.3)
    timer.mark("tts_first_audio")
    clock.advance(1.0)
    timer.mark("llm_done")
    clock.advance(1.0)
    timer.mark("tts_done")
    clock.advance(0.3)
    timer.mark("listening_again")
    return timer, clock


def test_metrics_are_derived_from_marks():
    timer, _ = make_turn()
    m = timer.metrics()
    assert m["stt_ms"] == 600.0
    assert m["llm_first_token_ms"] == 400.0
    assert m["llm_first_sentence_ms"] == 900.0
    assert m["tts_start_ms"] == 300.0
    assert m["response_ms"] == pytest.approx(1800.0)
    assert m["turn_total_ms"] == pytest.approx(4100.0)
    assert set(m) == set(DERIVED)


def test_missing_marks_are_omitted_not_errors():
    timer = TurnTimer(turn_id=2, clock=FakeClock())
    timer.mark("speech_end")
    assert timer.metrics() == {}
    assert timer.duration_ms("speech_end", "stt_done") is None


def test_unknown_stage_rejected():
    timer = TurnTimer(turn_id=3, clock=FakeClock())
    with pytest.raises(ValueError, match="unknown stage"):
        timer.mark("coffee_break")


def test_mark_once_keeps_first_value():
    clock = FakeClock()
    timer = TurnTimer(turn_id=4, clock=clock)
    first = timer.mark_once("llm_first_token")
    clock.advance(1.0)
    second = timer.mark_once("llm_first_token")
    assert first == second == 100.0
    clock.advance(1.0)
    assert timer.mark("llm_first_token") == 102.0


def test_table_flags_budget_overrun():
    timer, _ = make_turn()
    timer.extra["ram_mb"] = 512
    table = timer.format_table()
    assert "response_ms" in table and "OK" in table
    assert "ram_mb" in table
    assert "OVER" not in table

    slow = TurnTimer(turn_id=5, clock=(clock := FakeClock()))
    slow.mark("speech_end")
    clock.advance(BUDGETS_MS["stt_ms"] / 1000.0 + 1.0)
    slow.mark("stt_done")
    assert "OVER" in slow.format_table()


def test_record_is_json_serialisable_and_relative(tmp_path: Path):
    timer, _ = make_turn()
    timer.extra["model"] = "qwen2.5:3b"
    rec = timer.record()
    assert rec["turn"] == 1
    assert rec["marks_ms"]["wake_detected"] == 0.0
    assert rec["marks_ms"]["speech_end"] == 2500.0
    assert rec["extra"]["model"] == "qwen2.5:3b"
    json.dumps(rec)

    log = LatencyLog(tmp_path / "nested" / "latency.jsonl")
    log.append(rec)
    log.append(rec)
    lines = (tmp_path / "nested" / "latency.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["metrics"]["response_ms"] == pytest.approx(1800.0)


def test_every_derived_metric_uses_known_stages():
    for start, end in DERIVED.values():
        assert start in STAGES and end in STAGES
