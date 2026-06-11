from status_overlay import clamp_audio_level


def test_clamp_audio_level_bounds_values():
    assert clamp_audio_level(-1) == 0.0
    assert clamp_audio_level(0.42) == 0.42
    assert clamp_audio_level(2) == 1.0


def test_clamp_audio_level_handles_invalid_values():
    assert clamp_audio_level("not-a-number") == 0.0
