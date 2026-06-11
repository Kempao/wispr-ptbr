import logging
import time
import wave
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from wispr_hotkey import AudioRecorder, ChunkedTranscriptionSession


def test_audio_recorder_emits_segment_when_pause_chunking_triggers(tmp_path):
    captured = []
    config = {
        "pause_chunking_enabled": True,
        "pause_chunk_silence_seconds": 0.001,
        "pause_chunk_silence_rms": 0.001,
        "pause_chunk_min_seconds": 0.05,
        "pause_chunk_max_seconds": 10,
        "recordings_dir": str(tmp_path),
    }
    recorder = AudioRecorder(
        config,
        logging.getLogger("test"),
        segment_callback=lambda path, duration, index, final, reason: captured.append(
            (Path(path), duration, index, final, reason)
        ),
    )
    recorder.sample_rate = 1000
    recorder._reset_segment_locked(0)

    recorder._callback(np.full((100, 1), 0.1, dtype="float32"), 100, None, None)
    time.sleep(0.01)
    recorder._callback(np.zeros((100, 1), dtype="float32"), 100, None, None)
    recorder.wait_for_segment_saves()

    assert len(captured) == 1
    path, duration, index, final, reason = captured[0]
    assert path.exists()
    assert duration == 0.2
    assert index == 1
    assert final is False
    assert reason == "pause_detected"
    with wave.open(str(path), "rb") as wf:
        assert wf.getframerate() == 1000
        assert wf.getnframes() == 200


def test_chunked_transcription_session_joins_segments_by_index(tmp_path):
    class FakeEngine:
        backend = "fake"

        def transcribe(self, path, context_text=None):
            return Path(path).stem

    first = tmp_path / "primeiro.wav"
    second = tmp_path / "segundo.wav"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    session = ChunkedTranscriptionSession(config={"keep_recordings": False}, logger=logging.getLogger("test"), engine=FakeEngine())

    session.enqueue(second, 1.0, 2, False, "pause")
    session.enqueue(first, 1.0, 1, False, "pause")

    assert session.finish_text() == "primeiro segundo"
    assert not first.exists()
    assert not second.exists()


def _write_tiny_wav(path: Path, *, sample_rate: int = 1000, frames: int = 100) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)


def test_chunked_transcription_session_groups_short_pause_segments_before_transcribing(tmp_path):
    class FakeEngine:
        backend = "fake"

        def __init__(self):
            self.calls = []

        def transcribe(self, path, context_text=None):
            self.calls.append((Path(path), context_text))
            return f"grupo {len(self.calls)}"

    engine = FakeEngine()
    first = tmp_path / "primeiro.wav"
    second = tmp_path / "segundo.wav"
    _write_tiny_wav(first)
    _write_tiny_wav(second)
    session = ChunkedTranscriptionSession(
        config={
            "keep_recordings": False,
            "pause_chunk_group_segments": 2,
            "pause_chunk_group_min_seconds": 4.5,
        },
        logger=logging.getLogger("test"),
        engine=engine,
    )

    session.enqueue(first, 1.0, 1, False, "pause_detected")
    time.sleep(0.05)
    assert engine.calls == []

    session.enqueue(second, 1.0, 2, False, "pause_detected")

    assert session.finish_text() == "grupo 1"
    assert len(engine.calls) == 1
    merged_path, context_text = engine.calls[0]
    assert merged_path.name.startswith("wispr-group")
    assert context_text is None
    assert not first.exists()
    assert not second.exists()


def test_chunked_transcription_session_passes_previous_group_context(tmp_path):
    class FakeEngine:
        backend = "fake"

        def __init__(self):
            self.calls = []

        def transcribe(self, path, context_text=None):
            self.calls.append(context_text)
            return "primeiro contexto" if len(self.calls) == 1 else "segundo contexto"

    engine = FakeEngine()
    first = tmp_path / "primeiro.wav"
    second = tmp_path / "segundo.wav"
    _write_tiny_wav(first)
    _write_tiny_wav(second)
    session = ChunkedTranscriptionSession(
        config={
            "keep_recordings": False,
            "pause_chunk_group_segments": 1,
            "pause_chunk_context_words": 2,
        },
        logger=logging.getLogger("test"),
        engine=engine,
    )

    session.enqueue(first, 1.0, 1, False, "pause_detected")
    session.enqueue(second, 1.0, 2, True, "hotkey_released")

    assert session.finish_text() == "primeiro contexto segundo contexto"
    assert engine.calls == [None, "primeiro contexto"]
