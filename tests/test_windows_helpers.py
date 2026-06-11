import os

import pytest

import windows_helpers


def test_no_window_kwargs_adds_create_no_window_on_windows():
    result = windows_helpers.no_window_kwargs({"creationflags": 0})
    if os.name == "nt":
        assert result["creationflags"] & windows_helpers.CREATE_NO_WINDOW
        assert "startupinfo" in result
    else:
        assert result == {"creationflags": 0}


def test_run_hidden_delegates_with_no_window_kwargs(monkeypatch):
    captured = {}

    def fake_run(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return "ok"

    monkeypatch.setattr(windows_helpers.subprocess, "run", fake_run)

    assert windows_helpers.run_hidden(["ffmpeg", "-version"], capture_output=True) == "ok"
    assert captured["args"] == (["ffmpeg", "-version"],)
    assert captured["kwargs"]["capture_output"] is True
    if os.name == "nt":
        assert captured["kwargs"]["creationflags"] & windows_helpers.CREATE_NO_WINDOW


def test_install_whisper_ffmpeg_no_window_patch_rebinds_direct_run_import():
    whisper_audio = pytest.importorskip("whisper.audio")

    original_run = getattr(whisper_audio.run, "_wispr_original_run", whisper_audio.run)
    had_patch = getattr(whisper_audio, "_wispr_no_window_patch", False)
    old_run = whisper_audio.run
    try:
        whisper_audio.run = original_run
        whisper_audio._wispr_no_window_patch = False

        changed = windows_helpers.install_whisper_ffmpeg_no_window_patch()

        assert changed is True
        assert whisper_audio.run is not original_run
        assert getattr(whisper_audio.run, "_wispr_original_run") is original_run
    finally:
        whisper_audio.run = old_run if had_patch else original_run
        whisper_audio._wispr_no_window_patch = had_patch
