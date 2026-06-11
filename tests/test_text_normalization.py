from wispr_hotkey import collapse_repeated_word_runs, normalize_text


def test_collapse_repeated_word_runs_removes_whisper_loop():
    text = "Dia 4, oi, oi, oi, oi, oi, oi, visão por semana faz sentido."

    assert collapse_repeated_word_runs(text) == "Dia 4, oi, visão por semana faz sentido."


def test_collapse_repeated_word_runs_keeps_normal_repetition_below_threshold():
    text = "Produto 1, tal, produto 2, tal, aí beleza."

    assert collapse_repeated_word_runs(text) == text


def test_normalize_text_applies_repetition_guard_by_default():
    text = "É simples simples simples simples de resolver"

    assert normalize_text(text, {}) == "É simples de resolver"


def test_normalize_text_can_disable_repetition_guard():
    text = "sim sim sim sim"

    assert normalize_text(text, {"collapse_repeated_words": False}) == "sim sim sim sim"
