import math

import numpy as np
import pytest

from voice.audio.buffer import (
    SILENCE_DBFS,
    RingBuffer,
    format_meter,
    is_clipping,
    ms_to_samples,
    peak_dbfs,
    resample_int16,
    rms_dbfs,
    samples_to_ms,
)


# -- RingBuffer --------------------------------------------------------------
def test_ring_buffer_starts_empty():
    rb = RingBuffer(10)
    assert len(rb) == 0
    assert rb.read_last().size == 0
    assert rb.read_last(5).size == 0


def test_ring_buffer_rejects_bad_capacity():
    with pytest.raises(ValueError):
        RingBuffer(0)


def test_ring_buffer_push_and_read_in_order():
    rb = RingBuffer(10)
    rb.push(np.array([1, 2, 3], dtype=np.int16))
    rb.push(np.array([4, 5], dtype=np.int16))
    assert len(rb) == 5
    assert rb.read_last().tolist() == [1, 2, 3, 4, 5]
    assert rb.read_last(2).tolist() == [4, 5]


def test_ring_buffer_wraps_and_keeps_most_recent():
    rb = RingBuffer(5)
    rb.push(np.arange(1, 5, dtype=np.int16))  # 1 2 3 4
    rb.push(np.array([5, 6, 7], dtype=np.int16))  # wraps
    assert len(rb) == 5
    assert rb.read_last().tolist() == [3, 4, 5, 6, 7]
    assert rb.read_last(3).tolist() == [5, 6, 7]


def test_ring_buffer_chunk_larger_than_capacity_keeps_tail():
    rb = RingBuffer(4)
    rb.push(np.arange(10, dtype=np.int16))
    assert rb.read_last().tolist() == [6, 7, 8, 9]
    rb.push(np.array([11], dtype=np.int16))
    assert rb.read_last().tolist() == [7, 8, 9, 11]


def test_ring_buffer_read_more_than_stored_returns_stored():
    rb = RingBuffer(8)
    rb.push(np.array([1, 2], dtype=np.int16))
    assert rb.read_last(100).tolist() == [1, 2]


def test_ring_buffer_clear():
    rb = RingBuffer(4)
    rb.push(np.array([1, 2, 3], dtype=np.int16))
    rb.clear()
    assert len(rb) == 0 and rb.read_last().size == 0
    rb.push(np.array([9], dtype=np.int16))
    assert rb.read_last().tolist() == [9]


def test_ring_buffer_returns_copies_and_int16():
    rb = RingBuffer(4)
    rb.push(np.array([1, 2], dtype=np.int16))
    out = rb.read_last()
    out[0] = 99
    assert rb.read_last().tolist() == [1, 2]
    assert out.dtype == np.int16


def test_ring_buffer_ignores_empty_push():
    rb = RingBuffer(4)
    rb.push(np.zeros(0, dtype=np.int16))
    assert len(rb) == 0


def test_ring_buffer_many_random_pushes_match_reference():
    rng = np.random.default_rng(0)
    rb = RingBuffer(37)
    reference: list[int] = []
    for _ in range(200):
        n = int(rng.integers(0, 50))
        chunk = rng.integers(-32768, 32767, size=n, dtype=np.int16)
        rb.push(chunk)
        reference.extend(chunk.tolist())
        reference = reference[-37:]
        assert rb.read_last().tolist() == reference


# -- conversions ---------------------------------------------------------------
def test_ms_sample_conversions():
    assert ms_to_samples(20, 16000) == 320
    assert ms_to_samples(300, 16000) == 4800
    assert samples_to_ms(16000, 16000) == 1000.0


# -- level metering ------------------------------------------------------------
def test_rms_of_silence_is_floor():
    assert rms_dbfs(np.zeros(320, dtype=np.int16)) == SILENCE_DBFS
    assert rms_dbfs(np.zeros(0, dtype=np.int16)) == SILENCE_DBFS
    assert peak_dbfs(np.zeros(320, dtype=np.int16)) == SILENCE_DBFS


def test_rms_of_full_scale_square_is_zero_dbfs():
    square = np.full(320, -32768, dtype=np.int16)
    assert rms_dbfs(square) == pytest.approx(0.0, abs=1e-6)
    assert peak_dbfs(square) == pytest.approx(0.0, abs=1e-6)


def test_rms_of_sine_matches_theory():
    amplitude = 0.5
    t = np.arange(16000)
    sine = (amplitude * 32768 * np.sin(2 * math.pi * 440 * t / 16000)).astype(np.int16)
    expected = 20 * math.log10(amplitude / math.sqrt(2))
    assert rms_dbfs(sine) == pytest.approx(expected, abs=0.05)
    assert peak_dbfs(sine) == pytest.approx(20 * math.log10(amplitude), abs=0.05)


def test_clipping_detection():
    assert not is_clipping(np.array([100, -200], dtype=np.int16))
    assert is_clipping(np.array([0, 32767], dtype=np.int16))
    assert is_clipping(np.array([-32768], dtype=np.int16))
    assert not is_clipping(np.zeros(0, dtype=np.int16))


def test_format_meter_bounds():
    assert format_meter(-90, width=10) == "[----------]"
    assert format_meter(0, width=10) == "[##########]"
    assert format_meter(5, width=10) == "[##########]"
    half = format_meter(-30, width=10)
    assert half == "[#####-----]"
    assert len(format_meter(-12.3, width=40)) == 42


# -- resampling -----------------------------------------------------------------
def test_resample_identity_when_rates_match():
    x = np.array([1, 2, 3], dtype=np.int16)
    assert resample_int16(x, 16000, 16000).tolist() == [1, 2, 3]


def test_resample_48k_to_16k_preserves_duration_and_frequency():
    src = 48000
    t = np.arange(src)  # one second
    sine = (10000 * np.sin(2 * math.pi * 440 * t / src)).astype(np.int16)
    out = resample_int16(sine, src, 16000)
    assert out.dtype == np.int16
    assert out.size == 16000
    # Dominant frequency must still be 440 Hz (1 Hz FFT bins for a 1 s signal).
    spectrum = np.abs(np.fft.rfft(out.astype(np.float64)))
    assert int(np.argmax(spectrum)) == 440
    assert np.max(np.abs(out)) == pytest.approx(10000, rel=0.05)


def test_resample_44k1_to_16k_length():
    out = resample_int16(np.zeros(44100, dtype=np.int16), 44100, 16000)
    assert out.size == 16000
