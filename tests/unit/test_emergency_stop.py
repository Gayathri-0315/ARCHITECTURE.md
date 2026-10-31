import sys
import threading
import time

import pytest

from security.emergency_stop import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    EmergencyStop,
    HotkeyError,
    parse_hotkey,
    simulate_hotkey_press,
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


# -- parsing ------------------------------------------------------------------
def test_parse_default_hotkey():
    assert parse_hotkey("ctrl+alt+q") == (MOD_CONTROL | MOD_ALT, ord("Q"))


def test_parse_is_case_and_space_insensitive():
    assert parse_hotkey(" Ctrl + Shift + F9 ") == (MOD_CONTROL | MOD_SHIFT, 0x78)
    assert parse_hotkey("alt+space") == (MOD_ALT, 0x20)
    assert parse_hotkey("ctrl+1") == (MOD_CONTROL, ord("1"))


@pytest.mark.parametrize("spec", ["q", "ctrl+", "hyper+q", "ctrl+bogus", ""])
def test_parse_rejects_invalid(spec):
    with pytest.raises(HotkeyError):
        parse_hotkey(spec)


# -- press handling (no OS) -----------------------------------------------------
def test_single_press_sets_triggered_and_runs_callbacks_immediately():
    clock = FakeClock()
    estop = EmergencyStop("ctrl+alt+q", clock=clock)
    calls: list[str] = []
    estop.on_trigger(lambda: calls.append("stop_audio"))
    estop.on_trigger(lambda: calls.append("cancel_llm"))

    estop._handle_press()
    assert estop.triggered.is_set()
    assert not estop.exit_requested.is_set()
    assert calls == ["stop_audio", "cancel_llm"]
    assert estop.press_count == 1


def test_failing_callback_does_not_block_others():
    estop = EmergencyStop(clock=FakeClock())
    calls: list[str] = []

    def boom() -> None:
        raise RuntimeError("bad callback")

    estop.on_trigger(boom)
    estop.on_trigger(lambda: calls.append("ok"))
    estop._handle_press()
    assert calls == ["ok"]
    assert estop.triggered.is_set()


def test_double_press_within_window_requests_exit():
    clock = FakeClock()
    estop = EmergencyStop(double_press_s=2.0, clock=clock)
    estop._handle_press()
    clock.t = 1.5
    estop._handle_press()
    assert estop.exit_requested.is_set()


def test_two_slow_presses_do_not_request_exit():
    clock = FakeClock()
    estop = EmergencyStop(double_press_s=2.0, clock=clock)
    estop._handle_press()
    clock.t = 2.5
    estop._handle_press()
    assert not estop.exit_requested.is_set()
    assert estop.press_count == 2


def test_reset_clears_triggered_only():
    estop = EmergencyStop(clock=FakeClock())
    estop._handle_press()
    estop.reset()
    assert not estop.triggered.is_set()
    assert estop.press_count == 1


def test_stop_without_start_is_safe():
    EmergencyStop().stop()


# -- live Windows hotkey ------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="RegisterHotKey is Windows-only")
def test_live_hotkey_registers_fires_and_releases():
    # Use an unusual combination so the test never collides with the real binding.
    estop = EmergencyStop("ctrl+alt+shift+f12")
    fired = threading.Event()
    estop.on_trigger(fired.set)
    assert estop.start(timeout=3.0), estop.error
    try:
        simulate_hotkey_press("ctrl+alt+shift+f12")
        assert fired.wait(3.0), "hotkey press was not delivered"
        assert estop.triggered.is_set()
    finally:
        estop.stop()
    assert estop._thread is None

    # The binding must be free again: a second listener on the same keys registers fine.
    again = EmergencyStop("ctrl+alt+shift+f12")
    assert again.start(timeout=3.0), again.error
    again.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="RegisterHotKey is Windows-only")
def test_live_hotkey_conflict_is_reported_not_raised():
    first = EmergencyStop("ctrl+alt+shift+f11")
    assert first.start(timeout=3.0), first.error
    try:
        second = EmergencyStop("ctrl+alt+shift+f11")
        assert second.start(timeout=3.0) is False
        assert second.error and "RegisterHotKey failed" in second.error
        second.stop()
    finally:
        first.stop()
    time.sleep(0.1)
