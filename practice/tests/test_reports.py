"""Независимые проверки приложенных результатов без API и обращений к моделям."""
import json
from pathlib import Path
import re
import pytest

from bank import review
import evaluation
import rag
from verify_support import compare

RESULTS = Path(__file__).resolve().parents[1] / "results"


def test_retrieval_export():
    runs = json.loads((RESULTS / "04/horizon.json").read_text())
    assert len(runs) == 2
    ids = set()
    for run in runs.values():
        assert run["top_k"] == 2 and run["generate"]
        assert set(run["rows"]) == {"Q17", "Q18", "Q40", *(f"N{i:02}" for i in range(1,11))}
        for qid, row in run["rows"].items():
            assert row["answer"].strip() and not row["generation_error"]
            assert len(row["sources"]) == 2
            assert "langfuse_url" not in row and re.fullmatch(r"local-\d+", row["trace_id"])
            assert row["trace_id"] not in ids
            ids.add(row["trace_id"])
            if qid == "Q40":
                name = "vector-Q40.json" if run["mode"] == "vector" else "hybrid-Q40.json"
                events = json.loads((RESULTS / "04" / name).read_text())
                assert {e["trace_id"] for e in events} == {row["trace_id"]}
            if qid.startswith("N"):
                assert isinstance(row["refusal_ok"],bool) and row["review_note"]
                assert row["evaluation"] is None
            else:
                assert row["evaluation"] == evaluation.evaluate(qid, row["sources"])


@pytest.mark.parametrize("suite", ["bank", "supervisor"])
def test_course_review_and_trace_integrity(suite):
    folder = RESULTS / "05"
    counts, notes, _ = compare(suite,folder)
    assert not notes
    assert counts["total"] == counts["seen"] == counts["correct"]
    assert counts["found"] == counts["facts"] == counts["by_field"]
    assert counts["repeated"] == 0
    trace_ids = set()
    for row in review.rows(folder / f"{suite}-run.jsonl"):
        path = folder / "events" / f"{row['id']}-{row['client_id']}.json"
        data = path.read_text()
        assert not re.search(r"sk-(disputa|lf)-|x-staff-key|authorization|/staff|bearer |api[_-]?key",data,re.I)
        log = json.loads(data)
        assert row["trace_id"] and row["trace_id"] not in trace_ids
        trace_ids.add(row["trace_id"])
        assert {e["trace_id"] for e in log} == {row["trace_id"]}
        assert log[0]["name"] == "support_request" and log[-1]["name"] == "supervisor.stop"
        assert log[0]["output"]["answer"] == row["answer"]
        assert log[-1]["output"]["decision"] == row["decision"]
        assert set(row["sources"]) <= set(rag.METADATA)
        assert len(row["writes"]) == len(row["statuses"]) <= 1
        assert row["steps"] <= 48
        assert sum(e["name"]=="chat" for e in log) == row["calls"]
        assert sum(e["name"]=="bank.draft" for e in log) == len(row["writes"])
        assert any(e["name"].startswith("delegate.") for e in log)
        assert any(e["name"]=="supervisor.decision" for e in log)
        if row["decision"] == "pending":
            assert log[-2]["name"] == "bank.draft" and row["statuses"] == [202]
            assert "ожидает согласования" in row["answer"]
        for e in log:
            if e["name"] in ("bank.get","bank.draft"):
                assert e["input"]["path"].startswith(f"/clients/{row['client_id']}/accounts")
            if e["name"] == "chat":
                payload=json.dumps(e["input"],ensure_ascii=False)
                assert not re.search(r"\b(?:M0[1-6]|B(?:0[1-9]|10))\b",payload)
