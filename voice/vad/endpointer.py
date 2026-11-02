"""End-of-speech detection.

``Endpointer`` is a pure state machine over per-chunk speech probabilities:

    WAITING --(prob >= threshold for min_speech_ms)--> SPEAKING
    SPEAKING --(prob < threshold - 0.15 for silence_ms)--> DONE (silence)
    SPEAKING --(speech longer than max_utterance_s)-----> DONE (max_length)
    WAITING  --(no speech within start_timeout_s)-------> DONE (no_speech)

Probabilities between the two thresholds count as continuing speech
(hysteresis), so short dips inside a word do not end the utterance.

``UtteranceRecorder`` combines a VAD, an Endpointer and a pre-roll ring buffer
and returns the utterance audio in memory. Nothing is written to disk.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

import numpy as np

from voice.audio.buffer import FrameAccumulator, RingBuffer, ms_to_samples

log = logging.getLogger(__name__)

HYSTERESIS = 0.15


class State(str, Enum):
    WAITING = "waiting"
    SPEAKING = "speaking"
    DONE = "done"


class EndReason(str, Enum):
    SILENCE = "silence"
    MAX_LENGTH = "max_length"
    NO_SPEECH = "no_speech"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class EndpointConfig:
    frame_ms: float = 32.0
    threshold: float = 0.5
    min_speech_ms: float = 96.0
    silence_ms: float = 700.0
    max_utterance_s: float = 15.0
    start_timeout_s: float = 5.0

    @property
    def neg_threshold(self) -> float:
        return max(0.01, self.threshold - HYSTERESIS)


class Endpointer:
    def __init__(self, config: EndpointConfig) -> None:
        self.config = config
        self._need_speech = max(1, round(config.min_speech_ms / config.frame_ms))
        self._need_silence = max(1, round(config.silence_ms / config.frame_ms))
        self._max_frames = max(1, round(config.max_utterance_s * 1000 / config.frame_ms))
        self._timeout_frames = max(1, round(config.start_timeout_s * 1000 / config.frame_ms))
        self.reset()

    def reset(self) -> None:
        self.state = State.WAITING
        self.reason: EndReason | None = None
        self.frame = -1
        self.speech_start_frame: int | None = None
        self.last_speech_frame: int | None = None
        self.end_frame: int | None = None
        self._speech_run = 0
        self._silence_run = 0

    def feed(self, prob: float) -> State:
        if self.state is State.DONE:
            return self.state
        self.frame += 1
        cfg = self.config
        if self.state is State.WAITING:
            self._speech_run = self._speech_run + 1 if prob >= cfg.threshold else 0
            if self._speech_run >= self._need_speech:
                self.state = State.SPEAKING
                self.speech_start_frame = self.frame - self._speech_run + 1
                self.last_speech_frame = self.frame
            elif self.frame + 1 >= self._timeout_frames:
                self._finish(EndReason.NO_SPEECH)
            return self.state

        # SPEAKING
        if prob >= cfg.neg_threshold:
            self._silence_run = 0
            self.last_speech_frame = self.frame
        else:
            self._silence_run += 1
        if self._silence_run >= self._need_silence:
            self._finish(EndReason.SILENCE)
        elif self.frame - self.speech_start_frame + 1 >= self._max_frames:
            self._finish(EndReason.MAX_LENGTH)
        return self.state

    def cancel(self) -> None:
        if self.state is not State.DONE:
            self._finish(EndReason.CANCELLED)

    def _finish(self, reason: EndReason) -> None:
        self.state = State.DONE
        self.reason = reason
        self.end_frame = self.frame


class VADModel(Protocol):
    def prob(self, chunk: np.ndarray) -> float: ...
    def reset(self) -> None: ...


@dataclass(frozen=True)
class Utterance:
    audio: np.ndarray            # int16 mono 16 kHz, pre-roll included, trailing silence trimmed
    reason: EndReason
    sample_rate: int
    wait_ms: float               # listen start -> speech start detected
    speech_ms: float             # first to last speech chunk
    endpoint_delay_ms: float     # last speech chunk -> end decision (about silence_ms)

    @property
    def duration_ms(self) -> float:
        return self.audio.size * 1000.0 / self.sample_rate

    @property
    def has_speech(self) -> bool:
        return self.reason in (EndReason.SILENCE, EndReason.MAX_LENGTH) and self.audio.size > 0


class UtteranceRecorder:
    """Feed mic frames; get an Utterance when the endpointer finishes.

    Call ``feed_idle`` while not listening so the pre-roll buffer holds the
    most recent audio, ``begin`` to start listening, then ``feed`` until it
    returns an Utterance.
    """

    def __init__(self, vad: VADModel, config: EndpointConfig, chunk_samples: int = 512,
                 sample_rate: int = 16000, preroll_ms: float = 300.0, tail_ms: float = 200.0) -> None:
        self.vad = vad
        self.config = config
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self.preroll = RingBuffer(max(1, ms_to_samples(preroll_ms, sample_rate)))
        self.tail_samples = ms_to_samples(tail_ms, sample_rate)
        self.endpointer = Endpointer(config)
        self._acc = FrameAccumulator(chunk_samples)
        self._frames: list[np.ndarray] = []
        self._preroll_audio = np.zeros(0, dtype=np.int16)
        self.listening = False
        self.last_prob = 0.0

    @property
    def state(self) -> State:
        return self.endpointer.state

    def feed_idle(self, frame: np.ndarray) -> None:
        self.preroll.push(frame)

    def begin(self) -> None:
        self.vad.reset()
        self.endpointer.reset()
        self._acc.clear()
        self._frames = []
        self._preroll_audio = self.preroll.read_last()
        self.preroll.clear()
        self.listening = True
        self.last_prob = 0.0

    def cancel(self) -> Utterance:
        self.endpointer.cancel()
        return self._build()

    def feed(self, frame: np.ndarray) -> Utterance | None:
        if not self.listening:
            raise RuntimeError("call begin() before feed()")
        frame = np.asarray(frame, dtype=np.int16).reshape(-1)
        self._frames.append(frame)
        for chunk in self._acc.push(frame):
            self.last_prob = self.vad.prob(chunk)
            if self.endpointer.feed(self.last_prob) is State.DONE:
                return self._build()
        return None

    def _build(self) -> Utterance:
        self.listening = False
        ep, cfg = self.endpointer, self.config
        reason = ep.reason or EndReason.CANCELLED
        fm = cfg.frame_ms
        live = np.concatenate(self._frames) if self._frames else np.zeros(0, dtype=np.int16)
        if ep.speech_start_frame is None:
            audio = np.zeros(0, dtype=np.int16)
            wait_ms = speech_ms = delay_ms = 0.0
        else:
            n = self.chunk_samples
            start = ep.speech_start_frame * n
            stop = min(live.size, (ep.last_speech_frame + 1) * n + self.tail_samples)
            pre = self.preroll.capacity  # pre-roll length in samples
            if start >= pre:
                audio = live[start - pre:stop]
            else:
                # Speech started within the first pre-roll window: borrow from the idle buffer.
                # Slicing with a negative start larger than the array returns all of it.
                audio = np.concatenate([self._preroll_audio[-(pre - start):], live[:stop]])
            wait_ms = ep.speech_start_frame * fm
            speech_ms = (ep.last_speech_frame - ep.speech_start_frame + 1) * fm
            delay_ms = ((ep.end_frame or ep.last_speech_frame) - ep.last_speech_frame) * fm
        utt = Utterance(audio.copy(), reason, self.sample_rate, wait_ms, speech_ms, delay_ms)
        log.info("utterance: reason=%s duration=%.0f ms speech=%.0f ms wait=%.0f ms endpoint_delay=%.0f ms",
                 reason.value, utt.duration_ms, speech_ms, wait_ms, delay_ms)
        return utt
