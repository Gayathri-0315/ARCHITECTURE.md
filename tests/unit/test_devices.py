from voice.audio.devices import InputDevice, format_device_table, resolve_input_device

LONG = "Microphone Array (Realtek(R) Audio) with a very long name"
DEVICES = [
    InputDevice(1, LONG[:31], "MME", 2, 44100.0, is_default=True),
    InputDevice(5, LONG, "Windows WASAPI", 2, 48000.0),
    InputDevice(7, LONG, "Windows DirectSound", 2, 44100.0),
    InputDevice(9, "USB Headset", "Windows WASAPI", 1, 48000.0),
]


def test_empty_name_returns_default():
    assert resolve_input_device(DEVICES, "").index == 1


def test_empty_name_falls_back_to_first_when_no_default():
    devs = [InputDevice(3, "A", "MME", 1, 16000.0), InputDevice(4, "B", "MME", 1, 16000.0)]
    assert resolve_input_device(devs, "").index == 3


def test_exact_name_and_hostapi_wins():
    assert resolve_input_device(DEVICES, LONG, "Windows DirectSound").index == 7
    assert resolve_input_device(DEVICES, LONG, "Windows WASAPI").index == 5


def test_name_only_matches_first_with_that_name():
    assert resolve_input_device(DEVICES, LONG).index == 5
    assert resolve_input_device(DEVICES, "USB Headset", "MME").index == 9  # hostapi miss, name hit


def test_truncated_mme_name_matches_full_name():
    # Saved from WASAPI, but only the MME entry is present now.
    only_mme = [DEVICES[0]]
    assert resolve_input_device(only_mme, LONG, "Windows WASAPI").index == 1
    # Saved from MME (truncated), full-name entries present.
    no_mme = DEVICES[1:]
    assert resolve_input_device(no_mme, LONG[:31], "MME").index == 5


def test_unknown_device_returns_none():
    assert resolve_input_device(DEVICES, "Bluetooth Mic") is None
    assert resolve_input_device([], "anything") is None


def test_label_collapses_embedded_newlines_but_name_is_kept():
    dev = InputDevice(22, "Headset (Hands-Free%0\n;(ZEB-VITA))", "Windows WDM-KS", 1, 8000.0)
    assert "\n" not in dev.label()
    assert "Hands-Free%0 ;(ZEB-VITA)" in dev.label()
    assert resolve_input_device([dev], dev.name).index == 22


def test_table_marks_default():
    text = format_device_table(DEVICES)
    assert "* [ 1]" in text
    assert "[ 9] USB Headset" in text
    assert "48000 Hz" in text
