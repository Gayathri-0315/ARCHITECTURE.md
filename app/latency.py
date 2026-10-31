"""Per-turn latency measurement.

A ``TurnTimer`` records named marks on a monotonic clock. Derived metrics are
computed from pairs of marks, compared with budgets, printed as a table, and
appended as one JSON line per turn by ``LatencyLog``.

Headline metric: ``response_ms`` = speech end -> first audio sample played.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

STAGES: tuple[str, ...] = (
    "wake_detected",
    "speech_start",
    "speech_end",
    "stt_done",
    "llm_first_token",
    "llm_first_sentence",
    "llm_done",
    "tts_first_audio",
    "tts_done",
    "listening_again",
)

# metric name -> (start mark, end mark)
DERIVED: dict[str, tuple[str, str]] = {
    "stt_ms": ("speech_end", "stt_done"),
    "llm_first_token_ms": ("stt_done", "llm_first_token"),
    "llm_first_sentence_ms": ("stt_done", "llm_first_sentence"),
    "llm_total_ms": ("stt_done", "llm_done"),
    "tts_start_ms": ("llm_first_sentence", "tts_first_audio"),
    "response_ms": ("speech_end", "tts_first_audio"),
    "turn_total_ms": ("speech_end", "listening_again"),
}

BUDGETS_MS: dict[str, float] = {
    "stt_ms": 700,
    "llm_first_token_ms": 600,
    "llm_first_sentence_ms": 1200,
    "tts_start_ms": 500,
    "response_ms": 2500,
}


@dataclass
class TurnTimer:
    turn_id: int
    clock: Callable[[], float] = time.perf_counter
    marks: dict[str, float] = field(default_factory=dict)
    extra: dict[str, float | int | str] = field(default_factory=dict)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def mark(self, stage: str) -> float:
        """Record ``stage`` now, overwriting any earlier mark of the same name."""
        self._check(stage)
        now = self.clock()
        self.marks[stage] = now
        return now

    def mark_once(self, stage: str) -> float:
        """Record ``stage`` only if not already recorded (for first-token style events)."""
        self._check(stage)
        if stage not in self.marks:
            self.marks[stage] = self.clock()
        return self.marks[stage]

    def duration_ms(self, start: str, end: str) -> float | None:
        if start in self.marks and end in self.marks:
            return round((self.marks[end] - self.marks[start]) * 1000.0, 1)
        return None

    def metrics(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for name, (start, end) in DERIVED.items():
            value = self.duration_ms(start, end)
            if value is not None:
                out[name] = value
        return out

    def record(self) -> dict:
        """JSON-serialisable summary of the turn."""
        origin = min(self.marks.values()) if self.marks else 0.0
        return {
            "turn": self.turn_id,
            "started_at": self.started_at,
            "marks_ms": {k: round((v - origin) * 1000.0, 1) for k, v in self.marks.items()},
            "metrics": self.metrics(),
            "extra": dict(self.extra),
        }

    def format_table(self) -> str:
        rows = [f"turn {self.turn_id} latency", f"{'metric':<24}{'ms':>9}  {'budget':>7}  status"]
        for name, value in self.metrics().items():
            budget = BUDGETS_MS.get(name)
            if budget is None:
                status, budget_text = "-", "-"
            else:
                status, budget_text = ("OK" if value <= budget else "OVER"), f"{budget:.0f}"
            rows.append(f"{name:<24}{value:>9.1f}  {budget_text:>7}  {status}")
        for key, value in self.extra.items():
            rows.append(f"{key:<24}{value!s:>9}")
        return "\n".join(rows)

    @staticmethod
    def _check(stage: str) -> None:
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r}; expected one of {STAGES}")


class LatencyLog:
    """Appends one JSON object per line to ``path``."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, record: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
