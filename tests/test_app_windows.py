from datetime import datetime, timezone

from app_windows import build_history_stats, format_compact_number, format_dictionary_entries


def test_build_history_stats_counts_words_days_and_wpm():
    rows = [
        {
            "text": "uma transcrição curta",
            "duration_seconds": 3.0,
            "created_at": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc).isoformat(),
        },
        {
            "text": "segunda frase com termos em English",
            "duration_seconds": 6.0,
            "created_at": datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc).isoformat(),
        },
    ]

    stats = build_history_stats(rows)

    assert stats.total_words == 9
    assert stats.average_wpm == 60
    assert stats.active_days == 2
    assert stats.total_entries == 2


def test_format_dictionary_entries_combines_vocabulary_and_replacements():
    entries = format_dictionary_entries(
        {
            "vocabulary": ["Windows", "AM Engenharia"],
            "replacements": [{"from": "Indos", "to": "Windows"}],
        }
    )

    labels = [entry.label for entry in entries]

    assert "Windows ✨" in labels
    assert "AM Engenharia ✨" in labels
    assert "Indos → Windows" in labels


def test_format_compact_number_matches_flow_style():
    assert format_compact_number(64_400) == "64.4K"
    assert format_compact_number(1_000) == "1K"
    assert format_compact_number(999) == "999"
