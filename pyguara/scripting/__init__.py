"""Scripting utilities for PyGuara.

Provides coroutine-based scripting for sequential game logic.
"""

from pyguara.scripting.coroutines import (
    Coroutine,
    CoroutineManager,
    FixedStepTicker,
    WaitForFixedUpdate,
    WaitForFrames,
    WaitForSeconds,
    WaitInstruction,
    WaitUntil,
    WaitWhile,
    wait_for_fixed_update,
    wait_for_frames,
    wait_for_seconds,
    wait_until,
    wait_while,
)

__all__ = [
    "Coroutine",
    "CoroutineManager",
    "FixedStepTicker",
    "WaitForFixedUpdate",
    "WaitForFrames",
    "WaitForSeconds",
    "WaitInstruction",
    "WaitUntil",
    "WaitWhile",
    "wait_for_fixed_update",
    "wait_for_frames",
    "wait_for_seconds",
    "wait_until",
    "wait_while",
]
