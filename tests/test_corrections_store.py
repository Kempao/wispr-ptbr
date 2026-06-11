import pytest

from corrections_store import (
    CorrectionStore,
    apply_text_corrections,
    build_prompt_addendum,
    infer_replacement_from_text_edit,
    parse_replacement_expression,
)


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
    data = {"vocabulary": ["Supabase"], "replacements": [{"from": "super base", "to": "Supabase"}]}

    assert apply_text_corrections("super base", data) == "Supabase"


def test_parse_replacement_expression_accepts_quoted_arrow_syntax():
    assert parse_replacement_expression('"lasarentinha" > "lazarentinha"') == ("lasarentinha", "lazarentinha")
    assert parse_replacement_expression("Indos -> Windows") == ("Indos", "Windows")
    assert parse_replacement_expression("uísper → Whisper") == ("uísper", "Whisper")


def test_infer_replacement_from_text_edit_uses_only_changed_word_without_punctuation():
    original = "Vamos ver se a sua lasarentinha."
    corrected = "Vamos ver se a sua lazarentinha."

    assert infer_replacement_from_text_edit(original, corrected) == ("lasarentinha", "lazarentinha")


def test_infer_replacement_from_text_edit_rejects_ambiguous_multi_span_edits():
    with pytest.raises(ValueError):
        infer_replacement_from_text_edit(
            "Vamos ver esta funcionando da forma errada.",
            "Vamos ver se está funcionando da forma certa.",
        )
