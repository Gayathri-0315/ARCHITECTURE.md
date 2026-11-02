"""Silero VAD (v4 ONNX) run directly with onnxruntime, no torch.

Input: 512 int16 samples (32 ms) at 16 kHz. Output: speech probability 0..1.
The recurrent state (h, c) is carried between calls; ``reset()`` clears it.
The model file is the one fetched with the wake word models.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

CHUNK_SAMPLES = 512  # 32 ms at 16 kHz
SAMPLE_RATE = 16000


class SileroVAD:
    def __init__(self, model_path: Path) -> None:
        if not model_path.exists():
            raise FileNotFoundError(
                f"Silero VAD model not found at {model_path}. Run: python -m scripts.download_models --wake"
            )
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        names = {i.name for i in self._session.get_inputs()}
        if names != {"input", "sr", "h", "c"}:
            raise RuntimeError(f"unsupported Silero VAD model (inputs {sorted(names)}); expected the v4 model")
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.last_inference_ms = 0.0
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def prob(self, chunk: np.ndarray) -> float:
        chunk = np.asarray(chunk).reshape(-1)
        if chunk.size != CHUNK_SAMPLES:
            raise ValueError(f"Silero VAD needs {CHUNK_SAMPLES} samples, got {chunk.size}")
        x = (chunk.astype(np.float32) / 32768.0).reshape(1, -1)
        t0 = time.perf_counter()
        out, self._h, self._c = self._session.run(None, {"input": x, "sr": self._sr, "h": self._h, "c": self._c})
        self.last_inference_ms = (time.perf_counter() - t0) * 1000.0
        return float(out[0][0])
