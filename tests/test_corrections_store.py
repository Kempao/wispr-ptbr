from corrections_store import CorrectionStore, build_prompt_addendum, apply_text_corrections


def test_replacement_correction_is_case_insensitive_and_word_bounded(tmp_path):
    store = CorrectionStore(tmp_path / "corrections.json")
    store.add_replacement("Indos", "Windows")

    assert store.apply("segure contra o indos e solte") == "segure contra o Windows e solte"
    assert store.apply("indo sozinho não muda") == "indo sozinho não muda"


def test_vocabulary_forces_exact_spelling_and_casing(tmp_path):
    store = CorrectionStore(tmp_path / "corrections.json")
    store.add_vocabulary("ChatGPT")
    store.add_vocabulary("Ctrl+Win")

    assert store.apply("abri o chatgpt usando ctrl+win") == "abri o ChatGPT usando Ctrl+Win"


def test_corrections_are_persisted(tmp_path):
    path = tmp_path / "corrections.json"
    store = CorrectionStore(path)
    store.add_vocabulary("OpenAI")
    store.add_replacement("uísper", "Whisper")

    loaded = CorrectionStore(path)

    assert loaded.apply("openai uísper") == "OpenAI Whisper"


def test_prompt_addendum_mentions_vocabulary_and_replacements():
    data = {
        "vocabulary": ["Windows", "ChatGPT"],
        "replacements": [{"from": "Indos", "to": "Windows"}],
    }

    addendum = build_prompt_addendum(data)

    assert "Windows" in addendum
    assert "ChatGPT" in addendum
    assert "Indos -> Windows" in addendum


def test_apply_text_corrections_accepts_plain_data():
    data = {"vocabulary": ["AM Engenharia"], "replacements": [{"from": "a m engenharia", "to": "AM Engenharia"}]}

    assert apply_text_corrections("a m engenharia", data) == "AM Engenharia"
