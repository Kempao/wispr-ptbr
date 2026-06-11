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

        def transcribe(self, path):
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
