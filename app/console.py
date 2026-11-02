"""Small console helpers shared by the check scripts."""

from __future__ import annotations


def enter_pressed() -> bool:
    """Non-blocking check for Enter on Windows consoles (VS Code terminal included)."""
    try:
        import msvcrt
    except ImportError:
        return False
    hit = False
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("\r", "\n"):
            hit = True
    return hit


def mmss(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"
