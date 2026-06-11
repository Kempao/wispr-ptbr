from __future__ import annotations

import os
import subprocess
import time
from typing import Any


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
STARTF_USESHOWWINDOW = getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
SW_HIDE = 0


def no_window_kwargs(kwargs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return subprocess kwargs adjusted so Windows console children do not flash."""
    adjusted = dict(kwargs or {})
    if os.name != "nt":
        return adjusted

    adjusted["creationflags"] = int(adjusted.get("creationflags") or 0) | CREATE_NO_WINDOW
    if adjusted.get("startupinfo") is None and hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_HIDE
        adjusted["startupinfo"] = startupinfo
    return adjusted


def run_hidden(*popenargs, **kwargs):
    """subprocess.run with CREATE_NO_WINDOW on Windows."""
    return subprocess.run(*popenargs, **no_window_kwargs(kwargs))


def popen_hidden(*popenargs, **kwargs):
    """subprocess.Popen with CREATE_NO_WINDOW on Windows."""
    return subprocess.Popen(*popenargs, **no_window_kwargs(kwargs))


def install_whisper_ffmpeg_no_window_patch(logger=None) -> bool:
    """Patch openai-whisper's ffmpeg runner so transcribe() stays background-only.

    whisper.audio imports `run` directly from subprocess, so changing our own calls is
    not enough. Rebinding whisper.audio.run keeps Whisper behavior identical while
    adding Windows no-window subprocess flags to the ffmpeg child process.
    """
    try:
        import whisper.audio as whisper_audio
    except Exception as exc:  # pragma: no cover - defensive, depends on optional dep
        if logger:
            logger.warning("Não consegui preparar patch no-window do Whisper/ffmpeg: %s", exc)
        return False

    if getattr(whisper_audio, "_wispr_no_window_patch", False):
        return False

    original_run = whisper_audio.run

    def hidden_run(*args, **kwargs):
        return run_hidden(*args, **kwargs)

    hidden_run.__name__ = "wispr_hidden_ffmpeg_run"
    hidden_run.__doc__ = "Whisper ffmpeg subprocess.run wrapper with CREATE_NO_WINDOW."
    hidden_run._wispr_original_run = original_run  # type: ignore[attr-defined]
    whisper_audio.run = hidden_run
    whisper_audio._wispr_no_window_patch = True
    if logger:
        logger.info("Patch no-window aplicado ao Whisper/ffmpeg.")
    return True


def wait_for_process_exit(pid: int, timeout_seconds: float = 12.0) -> None:
    """Wait for a process to exit without spawning powershell/cmd."""
    if pid <= 0:
        return
    if os.name != "nt":
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.15)
        return

    try:
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not handle:
            return
        try:
            result = kernel32.WaitForSingleObject(handle, int(timeout_seconds * 1000))
            if result == WAIT_TIMEOUT and timeout_seconds > 0:
                time.sleep(0.2)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        time.sleep(min(timeout_seconds, 1.0))
