"""Wake word acceptance test logic (pure, unit tested).

Positive phase: the user is cued N times; a detection inside the response
window after a cue is a hit, no detection is a miss. Detections outside any
window are counted separately as unprompted.

Negative phase: every detection during the listening period is a false trigger.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class Phase(str, Enum):
    GAP = "gap"
    OPEN = "open"
    DONE = "done"


@dataclass(frozen=True)
class AttemptResult:
    index: int
    hit: bool
    latency_s: float | None
    best_score: float


class AttemptTracker:
    """Drives the cue / window / gap cycle for the positive phase."""

    def __init__(self, attempts: int = 20, window_s: float = 4.0, gap_s: float = 2.0, start_at: float = 0.0) -> None:
        if attempts < 1 or window_s <= 0 or gap_s < 0:
            raise ValueError("attempts >= 1, window_s > 0, gap_s >= 0 required")
        self.attempts = attempts
        self.window_s = window_s
        self.gap_s = gap_s
        self.phase = Phase.GAP
        self.results: list[AttemptResult] = []
        self.unprompted: list[tuple[float, float]] = []
        self._next_cue = start_at
        self._opened_at = 0.0
        self._best = 0.0

    @property
    def current(self) -> int:
        """1-based number of the attempt that is open or next."""
        return len(self.results) + 1

    @property
    def hits(self) -> int:
        return sum(r.hit for r in self.results)

    def observe(self, score: float) -> None:
        if self.phase is Phase.OPEN:
            self._best = max(self._best, score)

    def tick(self, now: float) -> str | None:
        """Advance time. Returns 'cue', 'miss', 'done' or None."""
        if self.phase is Phase.DONE:
            return None
        if self.phase is Phase.GAP and now >= self._next_cue:
            if len(self.results) >= self.attempts:
                self.phase = Phase.DONE
                return "done"
            self.phase = Phase.OPEN
            self._opened_at = now
            self._best = 0.0
            return "cue"
        if self.phase is Phase.OPEN and now - self._opened_at >= self.window_s:
            self._close(AttemptResult(self.current, False, None, self._best), now)
            return "miss"
        return None

    def on_detection(self, now: float, score: float) -> str:
        """Returns 'hit' if inside an open window, else 'unprompted'."""
        if self.phase is Phase.OPEN:
            self._best = max(self._best, score)
            self._close(AttemptResult(self.current, True, now - self._opened_at, self._best), now)
            return "hit"
        self.unprompted.append((now, score))
        return "unprompted"

    def _close(self, result: AttemptResult, now: float) -> None:
        self.results.append(result)
        self.phase = Phase.GAP
        self._next_cue = now + self.gap_s


@dataclass
class EvalResult:
    model_file: str
    threshold: float
    attempts: int = 0
    hits: int = 0
    unprompted: int = 0
    negative_seconds: float = 0.0
    false_triggers: int = 0
    max_negative_score: float = 0.0
    complete: bool = False
    min_hits: int = 18
    max_false: int = 0
    hit_scores: list[float] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return self.hits / self.attempts if self.attempts else 0.0

    @property
    def false_per_hour(self) -> float:
        return self.false_triggers * 3600.0 / self.negative_seconds if self.negative_seconds else 0.0

    @property
    def positive_pass(self) -> bool:
        return self.attempts > 0 and self.hits >= self.min_hits

    @property
    def negative_pass(self) -> bool:
        return self.negative_seconds > 0 and self.false_triggers <= self.max_false

    @property
    def passed(self) -> bool:
        return self.complete and self.positive_pass and self.negative_pass

    def to_record(self) -> dict:
        rec = asdict(self)
        rec.update(recall=round(self.recall, 3), false_per_hour=round(self.false_per_hour, 2), passed=self.passed)
        return rec

    def summary_lines(self) -> list[str]:
        lines = []
        if self.attempts:
            lines.append(f"Detections: {self.hits}/{self.attempts} ({self.recall:.0%}), need {self.min_hits}  "
                         f"-> {'PASS' if self.positive_pass else 'FAIL'}")
            if self.unprompted:
                lines.append(f"  (plus {self.unprompted} detection(s) outside the cue windows)")
        if self.negative_seconds:
            lines.append(f"False triggers: {self.false_triggers} in {self.negative_seconds / 60:.1f} min "
                         f"({self.false_per_hour:.1f}/hour), allowed {self.max_false}, "
                         f"max score {self.max_negative_score:.2f}  -> {'PASS' if self.negative_pass else 'FAIL'}")
        verdict = "PASSED" if self.passed else ("INCOMPLETE" if not self.complete else "FAILED")
        lines.append(f"Overall: {verdict}")
        return lines
