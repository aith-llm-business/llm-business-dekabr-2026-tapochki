"""Данные тестов существуют только в памяти и не входят в эксперимент."""
import json
import unittest
from .metrics import calculate
from .report import render
from .run import schedule, measure


def stub(body):
    data = json.loads(body["messages"][1]["content"])
    refs = [r["id"] for r in (data["context"] or {}).get("records", [])]
    draft = {"mode": "answer" if data["status"] == "ok" else "clarify",
             "summary": "Тестовое сообщение", "next": "Какие сведения доступны?", "sources": refs}
    return {"model": body["model"], "usage": {"prompt_tokens": 500, "completion_tokens": 100,
                                              "total_tokens": 600},
            "choices": [{"message": {"content": json.dumps(draft)}, "finish_reason": "stop"}]}, None


class ReportTests(unittest.TestCase):
    def test_roundtrip_and_tampering(self):
        rows = [measure(c, m, send=stub) for c, m in schedule()]
        stats, hw = calculate(rows)
        self.assertEqual(hw["calls"], 27)
        self.assertIn("C09", render(rows, stats, hw))
        for field in ("usd", "request_sha256", "status", "case", "input"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                calculate([{**rows[0], field: "invalid"}, *rows[1:]])

    def test_unexpected_api_shape(self):
        case, model = next(schedule())
        for data in ({"choices": [None]}, {"usage": "bad"}, {"choices": [{"message": "bad"}]}):
            self.assertEqual(measure(case, model, lambda _: (data, None))["status"], "bad_response")
        response = {}
        response["choices"] = [{"finish_reason": "ok", "message": {"content": "{}"}}]
        self.assertFalse(measure(case, model, lambda _: (response, None))["solved"])

    def test_review_bound_to_output_and_charge_preserved(self):
        from .review import apply
        rows = [measure(c, m, send=stub) for c, m in schedule()]
        key = rows[0]["case"] + " " + rows[0]["model"]
        before = rows[0]["usd"]
        checked = apply(rows, {key: "Не отвечает на вопрос"})
        self.assertFalse(checked[0]["solved"])
        self.assertEqual(checked[0]["usd"], before)
        self.assertEqual(calculate(checked)[0][rows[0]["model"]]["done"], 26)
        rows[0]["calls"][0]["text"] += " "
        with self.assertRaises(ValueError):
            calculate(rows)
