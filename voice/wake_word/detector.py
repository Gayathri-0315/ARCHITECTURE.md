"""Wake word detector.

openWakeWord scores 80 ms chunks (1280 samples at 16 kHz). The microphone
delivers 20 ms frames, so ``FrameAccumulator`` regroups them. ``WakeTrigger``
turns the score stream into discrete detections with a consecutive-chunk
requirement and a refractory period, and the model state is reset after each
detection so the same utterance cannot fire twice.

``FrameAccumulator``, ``WakeTrigger`` and ``InferenceStats`` are pure and unit
tested; ``WakeWordDetector`` accepts an injected model for tests.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import numpy as np

from voice.wake_word.models import WakeModelSpec

log = logging.getLogger(__name__)

CHUNK_SAMPLES = 1280  # 80 ms at 16 kHz, fixed by openWakeWord


class FrameAccumulator:
    """Collects arbitrary-length int16 frames and emits fixed-size chunks."""

    def __init__(self, chunk_samples: int = CHUNK_SAMPLES) -> None:
        if chunk_samples <= 0:
            raise ValueError("chunk_samples must be positive")
        self.chunk_samples = chunk_samples
        self._parts: list[np.ndarray] = []
        self._pending = 0

    @property
    def pending(self) -> int:
        return self._pending

    def clear(self) -> None:
        self._parts.clear()
        self._pending = 0

    def push(self, frame: np.ndarray) -> list[np.ndarray]:
        frame = np.asarray(frame, dtype=np.int16).reshape(-1)
        if frame.size:
            self._parts.append(frame)
            self._pending += frame.size
        if self._pending < self.chunk_samples:
            return []
        data = np.concatenate(self._parts)
        n_chunks = data.size // self.chunk_samples
        cut = n_chunks * self.chunk_samples
        chunks = [data[i : i + self.chunk_samples].copy() for i in range(0, cut, self.chunk_samples)]
        rest = data[cut:]
        self._parts = [rest] if rest.size else []
        self._pending = rest.size
        return chunks


class WakeTrigger:
    """Score stream -> detections.

    Fires when ``patience`` consecutive scores are >= ``threshold`` and at least
    ``refractory_s`` seconds have passed since the previous detection.
    """

    def __init__(self, threshold: float, patience: int = 1, refractory_s: float = 2.0) -> None:
        if not 0.0 < threshold < 1.0:
            raise ValueError("threshold must be in (0, 1)")
        if patience < 1:
            raise ValueError("patience must be >= 1")
        self.threshold = threshold
        self.patience = patience
        self.refractory_s = refractory_s
        self._run = 0
        self._last_fire: float | None = None

    def feed(self, score: float, now: float) -> bool:
        self._run = self._run + 1 if score >= self.threshold else 0
        if self._run < self.patience:
            return False
        if self._last_fire is not None and now - self._last_fire < self.refractory_s:
            return False
        self._last_fire = now
        self._run = 0
        return True

    def reset(self) -> None:
        self._run = 0


@dataclass
class InferenceStats:
    samples_ms: list[float] = field(default_factory=list)

    def add(self, ms: float) -> None:
        self.samples_ms.append(ms)

    @property
    def count(self) -> int:
        return len(self.samples_ms)

    def mean(self) -> float:
        return float(np.mean(self.samples_ms)) if self.samples_ms else 0.0

    def p95(self) -> float:
        return float(np.percentile(self.samples_ms, 95)) if self.samples_ms else 0.0

    def max(self) -> float:
        return float(np.max(self.samples_ms)) if self.samples_ms else 0.0


@dataclass(frozen=True)
class WakeEvent:
    score: float
    at: float          # wall clock (detector clock) when the chunk was scored
    audio_s: float     # seconds of audio processed when it fired
    inference_ms: float


class ScoreModel(Protocol):
    def predict(self, chunk: np.ndarray) -> dict[str, float]: ...
    def reset(self) -> None: ...


def load_openwakeword_model(spec: WakeModelSpec) -> ScoreModel:
    missing = spec.missing_files()
    if missing:
        names = ", ".join(p.name for p in missing)
        raise FileNotFoundError(
            f"wake word model files missing ({names}). Run: python -m scripts.download_models --wake"
            if spec.pretrained or spec.model_path not in missing
            else f"custom wake word model not found: {spec.model_path}"
        )
    from openwakeword.model import Model

    return Model(
        wakeword_models=[str(spec.model_path)],
        inference_framework="onnx",
        melspec_model_path=str(spec.melspec_path),
        embedding_model_path=str(spec.embedding_path),
    )


class WakeWordDetector:
    def __init__(
        self,
        spec: WakeModelSpec,
        threshold: float,
        patience: int = 1,
        refractory_s: float = 2.0,
        model: ScoreModel | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.spec = spec
        self.model = model if model is not None else load_openwakeword_model(spec)
        self.trigger = WakeTrigger(threshold, patience, refractory_s)
        self.accumulator = FrameAccumulator()
        self.stats = InferenceStats()
        self.clock = clock
        self.last_score = 0.0
        self.max_score = 0.0
        self.detections = 0
        # Refractory timing uses audio time, not wall time, so it stays correct
        # when processing runs faster or slower than real time.
        self.audio_s = 0.0
        log.info("wake word ready: model=%s phrase=%r threshold=%.2f", spec.model_path.name, spec.display_phrase, threshold)

    def process(self, frame: np.ndarray) -> list[WakeEvent]:
        events: list[WakeEvent] = []
        for chunk in self.accumulator.push(frame):
            t0 = self.clock()
            scores = self.model.predict(chunk)
            t1 = self.clock()
            ms = (t1 - t0) * 1000.0
            self.stats.add(ms)
            self.audio_s += CHUNK_SAMPLES / 16000.0
            score = float(max(scores.values())) if scores else 0.0
            self.last_score = score
            self.max_score = max(self.max_score, score)
            if self.trigger.feed(score, self.audio_s):
                self.detections += 1
                events.append(WakeEvent(score, t1, self.audio_s, ms))
                log.info("wake detected: score=%.3f inference=%.1f ms", score, ms)
                self.reset()
                self.last_score = score  # keep the detection visible to callers
        return events

    def reset(self) -> None:
        """Clear model buffers and partial audio, e.g. after a detection or while speaking."""
        self.model.reset()
        self.accumulator.clear()
        self.trigger.reset()
        self.last_score = 0.0
