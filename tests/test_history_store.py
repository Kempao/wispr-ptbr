from datetime import datetime, timezone

from history_store import HistoryStore


def test_history_store_saves_and_lists_newest_first(tmp_path):
    db_path = tmp_path / "history.sqlite3"
    store = HistoryStore(db_path)

    first_id = store.add(
        text="primeira transcrição",
        duration_seconds=1.25,
        model="base",
        language="pt",
        source_audio="a.wav",
        pasted=True,
        created_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
    )
    second_id = store.add(
        text="segunda transcrição com English terms",
        duration_seconds=2.5,
        model="base",
        language="pt",
        source_audio=None,
        pasted=False,
        created_at=datetime(2026, 1, 1, 10, 1, tzinfo=timezone.utc),
    )

    rows = store.list(limit=10)

    assert [row["id"] for row in rows] == [second_id, first_id]
    assert rows[0]["text"] == "segunda transcrição com English terms"
    assert rows[0]["pasted"] is False
    assert rows[1]["duration_seconds"] == 1.25
    assert rows[1]["source_audio"] == "a.wav"


def test_history_store_search_filters_text_case_insensitive(tmp_path):
    store = HistoryStore(tmp_path / "history.sqlite3")
    store.add(text="Relatório NR-13 da caldeira", duration_seconds=1, model="base", language="pt", source_audio=None, pasted=True)
    store.add(text="meeting notes about pipeline", duration_seconds=1, model="base", language="pt", source_audio=None, pasted=True)

    rows = store.search("nr-13")

    assert len(rows) == 1
    assert rows[0]["text"] == "Relatório NR-13 da caldeira"


def test_history_store_exports_csv(tmp_path):
    store = HistoryStore(tmp_path / "history.sqlite3")
    store.add(text="texto com, vírgula", duration_seconds=3, model="base", language="pt", source_audio=None, pasted=True)
    csv_path = tmp_path / "history.csv"

    store.export_csv(csv_path)

    exported = csv_path.read_text(encoding="utf-8-sig")
    assert "created_at,text,duration_seconds,model,language,pasted,source_audio" in exported
    assert '"texto com, vírgula"' in exported
