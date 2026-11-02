import numpy as np
import pytest

from voice.vad.endpointer import EndpointConfig, Endpointer, EndReason, State, UtteranceRecorder

CFG = EndpointConfig(frame_ms=32, threshold=0.5, min_speech_ms=96, silence_ms=640, max_utterance_s=2.0, start_timeout_s=1.0)
# 96 ms = 3 frames to start, 640 ms = 20 frames of silence to end,
# 2 s = 62.5 -> 62 frames max speech, 1 s = 31.25 -> 31 frames start timeout


def feed_all(ep: Endpointer, probs):
    for p in probs:
        ep.feed(p)
    return ep


# -- Endpointer ---------------------------------------------------------------------
def test_speech_then_silence_ends_with_silence():
    ep = feed_all(Endpointer(CFG), [0.0] * 5 + [0.9] * 10 + [0.0] * 20)
    assert ep.state is State.DONE and ep.reason is EndReason.SILENCE
    assert ep.speech_start_frame == 5
    assert ep.last_speech_frame == 14
    assert ep.end_frame == 34


def test_short_blip_does_not_start_speech():
    ep = Endpointer(CFG)
    feed_all(ep, [0.9, 0.9, 0.1, 0.9, 0.9, 0.1])
    assert ep.state is State.WAITING


def test_needs_min_speech_frames():
    ep = feed_all(Endpointer(CFG), [0.9, 0.9])
    assert ep.state is State.WAITING
    ep.feed(0.9)
    assert ep.state is State.SPEAKING and ep.speech_start_frame == 0


def test_hysteresis_keeps_speaking_between_thresholds():
    # 0.4 is below threshold (0.5) but above neg threshold (0.35): counts as speech.
    ep = feed_all(Endpointer(CFG), [0.9] * 3 + [0.4] * 30)
    assert ep.state is State.SPEAKING
    assert ep.last_speech_frame == 32


def test_short_pause_inside_utterance_does_not_end_it():
    ep = feed_all(Endpointer(CFG), [0.9] * 5 + [0.0] * 19 + [0.9] * 5)
    assert ep.state is State.SPEAKING
    feed_all(ep, [0.0] * 20)
    assert ep.reason is EndReason.SILENCE


def test_no_speech_times_out():
    ep = feed_all(Endpointer(CFG), [0.1] * 31)
    assert ep.state is State.DONE and ep.reason is EndReason.NO_SPEECH
    assert ep.speech_start_frame is None


def test_max_length_cuts_long_speech():
    ep = feed_all(Endpointer(CFG), [0.9] * 100)
    assert ep.reason is EndReason.MAX_LENGTH
    assert ep.end_frame - ep.speech_start_frame + 1 == 62


def test_done_is_sticky_and_cancel():
    ep = feed_all(Endpointer(CFG), [0.1] * 31)
    frame = ep.frame
    ep.feed(0.9)
    assert ep.frame == frame and ep.reason is EndReason.NO_SPEECH
    ep2 = Endpointer(CFG)
    ep2.cancel()
    assert ep2.reason is EndReason.CANCELLED


def test_reset_clears_everything():
    ep = feed_all(Endpointer(CFG), [0.9] * 10 + [0.0] * 20)
    ep.reset()
    assert ep.state is State.WAITING and ep.reason is None and ep.speech_start_frame is None and ep.frame == -1


# -- UtteranceRecorder with a scripted VAD --------------------------------------------
class ScriptVAD:
    """Returns probabilities from a list; counts resets."""

    def __init__(self, probs):
        self.probs = list(probs)
        self.i = 0
        self.resets = 0

    def prob(self, chunk):
        assert chunk.size == 512
        p = self.probs[self.i] if self.i < len(self.probs) else 0.0
        self.i += 1
        return p

    def reset(self):
        self.resets += 1
        self.i = 0


def run_recorder(probs, idle_samples=0, preroll_ms=300.0, tail_ms=0.0):
    rec = UtteranceRecorder(ScriptVAD(probs), CFG, preroll_ms=preroll_ms, tail_ms=tail_ms)
    # Idle audio is marked with -1 so it can be recognised in the output.
    for _ in range(idle_samples // 320):
        rec.feed_idle(np.full(320, -1, dtype=np.int16))
    rec.begin()
    # Live audio: each 512-sample chunk k is filled with value k.
    stream = np.concatenate([np.full(512, k, dtype=np.int16) for k in range(len(probs) + 40)])
    for i in range(0, stream.size, 320):
        utt = rec.feed(stream[i : i + 320])
        if utt is not None:
            return rec, utt
    raise AssertionError("recorder never finished")


def test_recorder_returns_speech_with_preroll():
    probs = [0.0] * 20 + [0.9] * 10 + [0.0] * 20
    rec, utt = run_recorder(probs)
    assert utt.reason is EndReason.SILENCE and utt.has_speech
    # pre-roll 300 ms = 4800 samples = 9.375 chunks before chunk 20
    assert utt.audio[0] == 10 and utt.audio[-1] == 29
    assert utt.audio.size == 4800 + 10 * 512
    assert utt.wait_ms == 20 * 32
    assert utt.speech_ms == 10 * 32
    assert utt.endpoint_delay_ms == 20 * 32
    assert rec.vad.resets == 1 and not rec.listening


def test_recorder_tail_adds_trailing_audio():
    probs = [0.0] * 20 + [0.9] * 10 + [0.0] * 20
    _, utt = run_recorder(probs, tail_ms=64)
    assert utt.audio[-1] == 31 and utt.audio.size == 4800 + 12 * 512


def test_recorder_borrows_idle_preroll_when_speech_starts_immediately():
    probs = [0.9] * 10 + [0.0] * 20
    _, utt = run_recorder(probs, idle_samples=16000)
    assert utt.audio[0] == -1  # idle audio from before begin() is included
    assert int(np.sum(utt.audio == -1)) == 4800
    assert utt.audio[-1] == 9


def test_recorder_no_speech_returns_empty_audio():
    _, utt = run_recorder([0.1] * 40)
    assert utt.reason is EndReason.NO_SPEECH
    assert utt.audio.size == 0 and not utt.has_speech


def test_recorder_requires_begin_and_cancel_works():
    rec = UtteranceRecorder(ScriptVAD([]), CFG)
    with pytest.raises(RuntimeError):
        rec.feed(np.zeros(320, dtype=np.int16))
    rec.begin()
    utt = rec.cancel()
    assert utt.reason is EndReason.CANCELLED and not rec.listening


def test_idle_buffer_is_bounded_and_cleared_on_begin():
    rec = UtteranceRecorder(ScriptVAD([]), CFG, preroll_ms=100)
    for _ in range(100):
        rec.feed_idle(np.zeros(320, dtype=np.int16))
    assert len(rec.preroll) == 1600
    rec.begin()
    assert len(rec.preroll) == 0


def test_config_neg_threshold():
    assert EndpointConfig(threshold=0.5).neg_threshold == pytest.approx(0.35)
    assert EndpointConfig(threshold=0.1).neg_threshold == 0.01
