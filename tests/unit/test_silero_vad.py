"""Runs the real Silero ONNX model on synthetic audio. Skipped if the model
file has not been downloaded. No microphone, no network."""

import numpy as np
import pytest

from config.settings import load_settings
from voice.vad.silero import CHUNK_SAMPLES, SileroVAD

MODEL = load_settings(env_file=None, environ={}, user_file=None).models_dir / "openwakeword" / "silero_vad.onnx"
pytestmark = pytest.mark.skipif(not MODEL.exists(), reason="silero_vad.onnx not downloaded")


def test_silence_has_low_probability():
    vad = SileroVAD(MODEL)
    probs = [vad.prob(np.zeros(CHUNK_SAMPLES, dtype=np.int16)) for _ in range(20)]
    assert max(probs) < 0.2


def test_rejects_wrong_chunk_size():
    vad = SileroVAD(MODEL)
    with pytest.raises(ValueError, match="512"):
        vad.prob(np.zeros(320, dtype=np.int16))


def test_reset_makes_runs_repeatable():
    vad = SileroVAD(MODEL)
    rng = np.random.default_rng(3)
    audio = rng.normal(0, 3000, CHUNK_SAMPLES * 10).astype(np.int16)
    first = [vad.prob(audio[i : i + CHUNK_SAMPLES]) for i in range(0, audio.size, CHUNK_SAMPLES)]
    vad.reset()
    second = [vad.prob(audio[i : i + CHUNK_SAMPLES]) for i in range(0, audio.size, CHUNK_SAMPLES)]
    assert first == pytest.approx(second, abs=1e-6)
    assert vad.last_inference_ms >= 0


def test_missing_model_gives_download_hint(tmp_path):
    with pytest.raises(FileNotFoundError, match="download_models --wake"):
        SileroVAD(tmp_path / "nope.onnx")
