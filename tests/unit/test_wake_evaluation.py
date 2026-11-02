import pytest

from voice.wake_word.evaluation import AttemptTracker, EvalResult, Phase


def test_cue_hit_gap_cycle():
    tr = AttemptTracker(attempts=2, window_s=4.0, gap_s=2.0, start_at=1.0)
    assert tr.tick(0.5) is None
    assert tr.tick(1.0) == "cue" and tr.current == 1
    tr.observe(0.3)
    assert tr.on_detection(2.5, 0.9) == "hit"
    r = tr.results[0]
    assert r.hit and r.latency_s == pytest.approx(1.5) and r.best_score == 0.9
    assert tr.tick(3.0) is None          # still in the 2 s gap
    assert tr.tick(4.5) == "cue" and tr.current == 2


def test_window_timeout_is_a_miss_with_best_score():
    tr = AttemptTracker(attempts=1, window_s=4.0, gap_s=0.0)
    tr.tick(0.0)
    tr.observe(0.2)
    tr.observe(0.41)
    assert tr.tick(3.9) is None
    assert tr.tick(4.0) == "miss"
    assert tr.results[0] == tr.results[0].__class__(1, False, None, 0.41)
    assert tr.tick(4.0) == "done" and tr.phase is Phase.DONE
    assert tr.tick(10.0) is None


def test_detection_outside_window_is_unprompted():
    tr = AttemptTracker(attempts=1, window_s=4.0, gap_s=2.0, start_at=5.0)
    assert tr.on_detection(1.0, 0.8) == "unprompted"
    assert tr.unprompted == [(1.0, 0.8)]
    assert tr.results == []


def test_counts_over_full_run():
    tr = AttemptTracker(attempts=20, window_s=4.0, gap_s=1.0)
    t = 0.0
    for i in range(20):
        assert tr.tick(t) == "cue"
        if i % 5 == 4:              # every fifth attempt missed
            t += 4.0
            assert tr.tick(t) == "miss"
        else:
            t += 1.0
            tr.on_detection(t, 0.9)
        t += 1.0
    assert tr.tick(t) == "done"
    assert tr.hits == 16 and len(tr.results) == 20


@pytest.mark.parametrize("kwargs", [{"attempts": 0}, {"window_s": 0}, {"gap_s": -1}])
def test_tracker_validates(kwargs):
    with pytest.raises(ValueError):
        AttemptTracker(**kwargs)


def test_eval_result_pass_rules():
    r = EvalResult("m.onnx", 0.5, attempts=20, hits=18, negative_seconds=300, false_triggers=0, complete=True)
    assert r.positive_pass and r.negative_pass and r.passed
    assert r.recall == 0.9 and r.false_per_hour == 0.0

    r.hits = 17
    assert not r.positive_pass and not r.passed

    r = EvalResult("m.onnx", 0.5, attempts=20, hits=20, negative_seconds=300, false_triggers=1, complete=True)
    assert not r.negative_pass and r.false_per_hour == pytest.approx(12.0)


def test_incomplete_never_passes():
    r = EvalResult("m.onnx", 0.5, attempts=20, hits=20, negative_seconds=300, complete=False)
    assert not r.passed
    assert r.summary_lines()[-1] == "Overall: INCOMPLETE"


def test_record_and_summary_contain_only_counts():
    r = EvalResult("m.onnx", 0.5, attempts=20, hits=19, negative_seconds=300, false_triggers=0,
                   complete=True, hit_scores=[0.9])
    rec = r.to_record()
    assert rec["passed"] is True and rec["recall"] == 0.95
    assert set(rec) >= {"model_file", "threshold", "attempts", "hits", "false_triggers", "negative_seconds"}
    text = "\n".join(r.summary_lines())
    assert "19/20" in text and "PASSED" in text
