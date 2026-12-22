import rag
import student
import tracing


def test_context_and_archive_dates(monkeypatch):
    monkeypatch.setattr(rag, "vectors", lambda q, texts: ([1], [[1]] * len(texts)))
    assert student.version("Тариф с 01.09.2026 по 31.12.2026", student.month_at("в декабре 2026 года")) == 1
    assert student.version("Тариф с 01.01.2027", student.month_at("в декабре 2026 года")) == -1
    assert student.version("Без даты", student.month_at("в мае 2026")) == 0
    before = [c.copy() for c in rag.CHUNKS]
    result = student.hybrid("Какой тариф в декабре 2026 года?", k=3)
    assert len(result) == 3 and rag.CHUNKS == before
    for hit in result:
        original = next(c for c in before if c["id"] == hit["id"])
        assert hit["text"] == original["text"] and hit["url"] == original["url"]
        assert rag.METADATA[hit["id"]][0] in hit["title"]


def test_local_log_without_sdk(monkeypatch):
    monkeypatch.setattr(tracing, "client", lambda: None)
    with tracing.journal() as log:
        with tracing.observe("test") as outer:
            with tracing.observe("chat", "generation") as inner:
                tracing.model_result(inner, "result", {"usage": {"total_tokens": 15}, "extra": "private"})
            tracing.update(outer, output="summary")
    assert len(log) == 2 and "private" not in repr(log)
    assert log[0]["output"] == "summary" and log[1]["usage_details"] == {"total": 15}
    assert log[0]["ms"] >= log[1]["ms"]
