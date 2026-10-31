"""Microphone capture as a stream of int16 mono frames at 16 kHz.

``Microphone`` wraps a sounddevice InputStream. The PortAudio callback copies
each block into a bounded queue; ``frames()`` yields them on the caller's
thread until the stop event is set. If the device refuses 16 kHz, the stream
opens at the device's native rate and frames are resampled.

Raw audio is never written to disk or logged by this module.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Iterator

import numpy as np

from voice.audio.buffer import ms_to_samples, resample_int16

log = logging.getLogger(__name__)

QUEUE_SECONDS = 4.0


class Microphone:
    def __init__(
        self,
        device_index: int | None,
        sample_rate: int = 16000,
        block_ms: int = 20,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.device_index = device_index
        self.sample_rate = sample_rate
        self.block_ms = block_ms
        self.stop_event = stop_event or threading.Event()
        self.actual_rate = sample_rate
        self.device_name = "?"
        self.overflows = 0
        self.dropped = 0
        self.frames_captured = 0
        self._stream = None
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=int(QUEUE_SECONDS * 1000 / block_ms))

    # -- lifecycle -----------------------------------------------------------
    def __enter__(self) -> "Microphone":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def open(self) -> None:
        import sounddevice as sd

        index = self.device_index if self.device_index is not None else sd.default.device[0]
        info = sd.query_devices(index, "input")
        self.device_name = str(info["name"])
        hostapi = str(sd.query_hostapis(info["hostapi"])["name"])
        self.actual_rate = self.sample_rate
        try:
            self._stream = self._open_stream(sd, self.sample_rate)
        except sd.PortAudioError as exc:
            self._stream = None
            if "WASAPI" in hostapi:
                # Shared-mode WASAPI only accepts the mixer rate; let Windows convert.
                try:
                    self._stream = self._open_stream(sd, self.sample_rate, sd.WasapiSettings(auto_convert=True))
                    log.info("WASAPI rejected %d Hz natively; using Windows auto-convert", self.sample_rate)
                except sd.PortAudioError:
                    self._stream = None
            if self._stream is None:
                native = int(info["default_samplerate"])
                log.warning("device rejected %d Hz (%s); opening at %d Hz with resampling", self.sample_rate, exc, native)
                import scipy.signal  # noqa: F401  load now so the first frame is not delayed

                self._stream = self._open_stream(sd, native)
                self.actual_rate = native
        self._stream.start()
        log.info(
            "mic open: device=%r rate=%d Hz block=%d ms (%d samples) resample=%s",
            self.device_name, self.actual_rate, self.block_ms,
            ms_to_samples(self.block_ms, self.actual_rate), self.actual_rate != self.sample_rate,
        )

    def _open_stream(self, sd, rate: int, extra_settings=None):
        return sd.InputStream(
            device=self.device_index,
            samplerate=rate,
            channels=1,
            dtype="int16",
            blocksize=ms_to_samples(self.block_ms, rate),
            callback=self._callback,
            extra_settings=extra_settings,
        )

    def _callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.overflows += 1
        chunk = indata[:, 0].copy()
        try:
            self._queue.put_nowait(chunk)
        except queue.Full:
            self.dropped += 1
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(chunk)
            except (queue.Empty, queue.Full):
                pass

    def stop(self) -> None:
        """Request the frame generator to end. Safe from any thread."""
        self.stop_event.set()

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            if stream.active:
                stream.stop()
        finally:
            stream.close()
        log.info("mic released: device=%r frames=%d overflows=%d dropped=%d",
                 self.device_name, self.frames_captured, self.overflows, self.dropped)

    @property
    def closed(self) -> bool:
        return self._stream is None

    # -- data ----------------------------------------------------------------
    def frames(self) -> Iterator[np.ndarray]:
        """Yield 16 kHz int16 mono frames until ``stop_event`` is set."""
        while not self.stop_event.is_set():
            try:
                chunk = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            self.frames_captured += 1
            if self.actual_rate != self.sample_rate:
                chunk = resample_int16(chunk, self.actual_rate, self.sample_rate)
            yield chunk
