from pathlib import Path

import numpy as np
import pytest

from voice.audio.buffer import FrameAccumulator
from voice.wake_word.detector import (
    CHUNK_SAMPLES,
    InferenceStats,
    WakeTrigger,
    WakeWordDetector,
    load_openwakeword_model,
)
from voice.wake_word.models import resolve_wake_model


# -- FrameAccumulator ---------------------------------------------------------------
def test_accumulator_regroups_20ms_frames_into_80ms_chunks():
    acc = FrameAccumulator(CHUNK_SAMPLES)
    frames = [np.full(320, i, dtype=np.int16) for i in range(8)]
    out = []
    for f in frames:
        out += acc.push(f)
    assert len(out) == 2
    assert all(c.size == CHUNK_SAMPLES for c in out)
    assert out[0][:320].tolist() == [0] * 320 and out[0][-320:].tolist() == [3] * 320
    assert out[1][:320].tolist() == [4] * 320
    assert acc.pending == 0


def test_accumulator_keeps_remainder_and_order():
    acc = FrameAccumulator(chunk_samples=4)
    assert acc.push(np.array([1, 2, 3], dtype=np.int16)) == []
    chunks = acc.push(np.array([4, 5, 6, 7, 8, 9], dtype=np.int16))
    assert [c.tolist() for c in chunks] == [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert acc.pending == 1
    assert acc.push(np.array([10, 11, 12], dtype=np.int16))[0].tolist() == [9, 10, 11, 12]


def test_accumulator_clear_and_empty_push():
    acc = FrameAccumulator(chunk_samples=4)
    acc.push(np.array([1, 2], dtype=np.int16))
    acc.clear()
    assert acc.pending == 0
    assert acc.push(np.zeros(0, dtype=np.int16)) == []
    with pytest.raises(ValueError):
        FrameAccumulator(0)


def test_accumulator_random_sizes_preserve_stream():
    rng = np.random.default_rng(1)
    acc = FrameAccumulator(chunk_samples=1280)
    sent, received = [], []
    for _ in range(300):
        f = rng.integers(-1000, 1000, size=int(rng.integers(0, 700)), dtype=np.int16)
        sent.append(f)
        received += acc.push(f)
    stream = np.concatenate(sent)
    got = np.concatenate(received)
    assert got.tolist() == stream[: got.size].tolist()
    assert stream.size - got.size == acc.pending < 1280


# -- WakeTrigger ----------------------------------------------------------------------
def test_trigger_fires_on_threshold():
    tr = WakeTrigger(0.5)
    assert not tr.feed(0.49, 0.0)
    assert tr.feed(0.5, 0.08)


def test_trigger_refractory_blocks_repeat():
    tr = WakeTrigger(0.5, refractory_s=2.0)
    assert tr.feed(0.9, 1.0)
    assert not tr.feed(0.9, 1.5)
    assert not tr.feed(0.9, 2.9)
    assert tr.feed(0.9, 3.1)


def test_trigger_patience_requires_consecutive_chunks():
    tr = WakeTrigger(0.5, patience=3)
    assert not tr.feed(0.9, 0.00)
    assert not tr.feed(0.9, 0.08)
    assert not tr.feed(0.1, 0.16)  # streak broken
    assert not tr.feed(0.9, 0.24)
    assert not tr.feed(0.9, 0.32)
    assert tr.feed(0.9, 0.40)


@pytest.mark.parametrize("kwargs", [{"threshold": 0}, {"threshold": 1}, {"threshold": 0.5, "patience": 0}])
def test_trigger_validates(kwargs):
    with pytest.raises(ValueError):
        WakeTrigger(**kwargs)


# -- InferenceStats ---------------------------------------------------------------------
def test_inference_stats():
    st = InferenceStats()
    assert st.mean() == st.p95() == st.max() == 0.0
    for ms in [1, 2, 3, 4, 100]:
        st.add(ms)
    assert st.count == 5
    assert st.mean() == 22.0
    assert st.max() == 100.0
    assert 4 < st.p95() <= 100


# -- WakeWordDetector with a fake model -------------------------------------------------
class FakeModel:
    def __init__(self, scores):
        self.scores = list(scores)
        self.calls = 0
        self.resets = 0
        self.chunk_sizes = []

    def predict(self, chunk):
        self.chunk_sizes.append(chunk.size)
        s = self.scores[self.calls] if self.calls < len(self.scores) else 0.0
        self.calls += 1
        return {"hey_jarvis_v0.1": s}

    def reset(self):
        self.resets += 1


class StepClock:
    def __init__(self, step=0.08):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step / 2  # two clock reads per predict
        return self.t


def make_detector(scores, tmp_path: Path, **kw):
    spec = resolve_wake_model("hey_jarvis", tmp_path)
    model = FakeModel(scores)
    return WakeWordDetector(spec, threshold=0.5, model=model, clock=StepClock(), **kw), model


def test_detector_feeds_full_chunks_and_detects(tmp_path: Path):
    det, model = make_detector([0.1, 0.2, 0.9, 0.1], tmp_path)
    events = []
    for _ in range(16):  # 16 x 20 ms = 4 chunks
        events += det.process(np.zeros(320, dtype=np.int16))
    assert model.chunk_sizes == [CHUNK_SAMPLES] * 4
    assert len(events) == 1 and events[0].score == 0.9
    assert det.detections == 1
    assert model.resets == 1  # model state cleared after the detection
    assert det.stats.count == 4


def test_detector_refractory_prevents_double_fire(tmp_path: Path):
    det, _ = make_detector([0.9, 0.9, 0.9], tmp_path, refractory_s=2.0)
    events = []
    for _ in range(12):
        events += det.process(np.zeros(320, dtype=np.int16))
    assert len(events) == 1


def test_refractory_uses_audio_time_not_wall_clock(tmp_path: Path):
    # Frozen wall clock (offline processing): detections 3 s of audio apart must both fire.
    spec = resolve_wake_model("hey_jarvis", tmp_path)
    scores = [0.9] + [0.0] * 37 + [0.9]  # chunk 0 and chunk 38 (= 3.04 s later)
    det = WakeWordDetector(spec, 0.5, model=FakeModel(scores), clock=lambda: 0.0, refractory_s=2.0)
    events = []
    for _ in range(39 * 4):
        events += det.process(np.zeros(320, dtype=np.int16))
    assert len(events) == 2
    assert events[1].audio_s - events[0].audio_s == pytest.approx(3.04)


def test_detection_score_stays_visible_after_reset(tmp_path: Path):
    det, _ = make_detector([0.97], tmp_path)
    for _ in range(4):
        det.process(np.zeros(320, dtype=np.int16))
    assert det.last_score == 0.97 and det.max_score == 0.97


def test_detector_reset_drops_partial_audio(tmp_path: Path):
    det, model = make_detector([0.0] * 10, tmp_path)
    det.process(np.zeros(640, dtype=np.int16))
    assert det.accumulator.pending == 640
    det.reset()
    assert det.accumulator.pending == 0 and model.resets == 1


def test_missing_model_files_give_download_hint(tmp_path: Path):
    spec = resolve_wake_model("hey_jarvis", tmp_path)
    with pytest.raises(FileNotFoundError, match="download_models --wake"):
        load_openwakeword_model(spec)


def test_missing_custom_model_names_the_file(tmp_path: Path):
    d = tmp_path / "openwakeword"
    d.mkdir()
    (d / "melspectrogram.onnx").write_bytes(b"x")
    (d / "embedding_model.onnx").write_bytes(b"x")
    spec = resolve_wake_model(str(tmp_path / "my_wake_word.onnx"), tmp_path)
    with pytest.raises(FileNotFoundError, match="custom wake word model not found"):
        load_openwakeword_model(spec)
