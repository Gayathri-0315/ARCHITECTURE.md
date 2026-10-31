"""Pure audio helpers: ring buffer, level metering, resampling.

Everything here is numpy-only and unit tested. No hardware access.
All audio is int16 mono unless stated otherwise.
"""

from __future__ import annotations

import math

import numpy as np

INT16_FULL_SCALE = 32768.0
SILENCE_DBFS = -90.0


class RingBuffer:
    """Fixed-capacity int16 buffer that keeps the most recent samples.

    Used to hold a short pre-roll so the start of an utterance is not clipped
    when voice activity is detected a few frames late.
    """

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._data = np.zeros(capacity, dtype=np.int16)
        self._write = 0
        self._count = 0

    def __len__(self) -> int:
        return self._count

    def clear(self) -> None:
        self._write = 0
        self._count = 0

    def push(self, chunk: np.ndarray) -> None:
        chunk = np.asarray(chunk, dtype=np.int16).reshape(-1)
        n = chunk.size
        if n == 0:
            return
        if n >= self.capacity:
            self._data[:] = chunk[-self.capacity:]
            self._write = 0
            self._count = self.capacity
            return
        end = self._write + n
        if end <= self.capacity:
            self._data[self._write:end] = chunk
        else:
            first = self.capacity - self._write
            self._data[self._write:] = chunk[:first]
            self._data[: n - first] = chunk[first:]
        self._write = end % self.capacity
        self._count = min(self.capacity, self._count + n)

    def read_last(self, n: int | None = None) -> np.ndarray:
        """Return the most recent ``n`` samples in time order (all if ``n`` is None)."""
        n = self._count if n is None else min(n, self._count)
        if n <= 0:
            return np.zeros(0, dtype=np.int16)
        start = (self._write - n) % self.capacity
        if start + n <= self.capacity:
            return self._data[start : start + n].copy()
        return np.concatenate((self._data[start:], self._data[: (start + n) % self.capacity]))


def ms_to_samples(ms: float, sample_rate: int) -> int:
    return int(round(ms * sample_rate / 1000.0))


def samples_to_ms(samples: int, sample_rate: int) -> float:
    return samples * 1000.0 / sample_rate


def rms_dbfs(chunk: np.ndarray) -> float:
    """Root-mean-square level in dB relative to int16 full scale. Silence -> -90."""
    chunk = np.asarray(chunk)
    if chunk.size == 0:
        return SILENCE_DBFS
    x = chunk.astype(np.float64) / INT16_FULL_SCALE
    rms = math.sqrt(float(np.mean(x * x)))
    if rms <= 0.0:
        return SILENCE_DBFS
    return max(SILENCE_DBFS, 20.0 * math.log10(rms))


def peak_dbfs(chunk: np.ndarray) -> float:
    chunk = np.asarray(chunk)
    if chunk.size == 0:
        return SILENCE_DBFS
    peak = float(np.max(np.abs(chunk.astype(np.float64)))) / INT16_FULL_SCALE
    if peak <= 0.0:
        return SILENCE_DBFS
    return max(SILENCE_DBFS, 20.0 * math.log10(peak))


def is_clipping(chunk: np.ndarray, threshold: int = 32000) -> bool:
    chunk = np.asarray(chunk)
    return bool(chunk.size) and int(np.max(np.abs(chunk.astype(np.int32)))) >= threshold


def format_meter(level_dbfs: float, width: int = 40, floor_dbfs: float = -60.0) -> str:
    """Render a text bar for ``level_dbfs`` between ``floor_dbfs`` and 0 dBFS."""
    span = -floor_dbfs
    fraction = (min(0.0, max(floor_dbfs, level_dbfs)) - floor_dbfs) / span
    filled = int(round(fraction * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def resample_int16(chunk: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Polyphase resample of an int16 mono signal. Identity when rates match."""
    if src_rate == dst_rate:
        return np.asarray(chunk, dtype=np.int16).reshape(-1)
    from scipy.signal import resample_poly

    g = math.gcd(src_rate, dst_rate)
    up, down = dst_rate // g, src_rate // g
    x = np.asarray(chunk, dtype=np.float32).reshape(-1)
    y = resample_poly(x, up, down)
    return np.clip(np.round(y), -32768, 32767).astype(np.int16)
