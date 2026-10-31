"""Input device discovery and resolution.

Devices are stored in config by name plus host API, not by index, because
PortAudio indices change when a USB headset is plugged in. The pure
``resolve_input_device`` function is unit tested against fake device lists.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    hostapi: str
    channels: int
    default_samplerate: float
    is_default: bool = False

    @property
    def display_name(self) -> str:
        """Name with control characters collapsed (some Bluetooth drivers embed newlines)."""
        return " ".join(self.name.split())

    def label(self) -> str:
        star = "*" if self.is_default else " "
        return f"{star} [{self.index:>2}] {self.display_name}  ({self.hostapi}, {self.channels} ch, {self.default_samplerate:.0f} Hz)"


def list_input_devices() -> list[InputDevice]:
    """Query PortAudio for devices with at least one input channel."""
    import sounddevice as sd

    hostapis = [h["name"] for h in sd.query_hostapis()]
    default_index = sd.default.device[0]
    out: list[InputDevice] = []
    for index, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] <= 0:
            continue
        out.append(
            InputDevice(
                index=index,
                name=str(dev["name"]),
                hostapi=hostapis[dev["hostapi"]] if 0 <= dev["hostapi"] < len(hostapis) else "?",
                channels=int(dev["max_input_channels"]),
                default_samplerate=float(dev["default_samplerate"]),
                is_default=(index == default_index),
            )
        )
    return out


def resolve_input_device(
    devices: Sequence[InputDevice], name: str, hostapi: str = ""
) -> InputDevice | None:
    """Find the saved device. Exact name+hostapi first, then name on any host
    API, then a prefix match (MME truncates long names). Empty name -> default.
    """
    if not devices:
        return None
    if not name:
        return next((d for d in devices if d.is_default), devices[0])
    if hostapi:
        for d in devices:
            if d.name == name and d.hostapi == hostapi:
                return d
    for d in devices:
        if d.name == name:
            return d
    short = name[:31]
    for d in devices:
        if d.name.startswith(short) or name.startswith(d.name[:31]):
            return d
    return None


def format_device_table(devices: Sequence[InputDevice]) -> str:
    lines = ["Input devices (* = system default):"]
    lines += [d.label() for d in devices]
    return "\n".join(lines)
