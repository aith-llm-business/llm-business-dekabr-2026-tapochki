"""Офлайн-проверка протокола. Вместо сетевого клиента всегда передаём заглушку."""
import json
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from . import run
from .pipeline import MODELS, OPEN, card_for, cases, prepare
from .prices import token_price, totals

MICRO = "amazon/nova-micro-v1"
ANSWER = {"mode": "answer", "summary": "Служба остановлена, инициатор неизвестен.",
          "next": "Сверить журнал с графиком работ.", "sources": ["R06", "R07"]}


def reply(finish="stop"):
    return {"model": MICRO, "usage": {"prompt_tokens": 200, "completion_tokens": 50,
                                      "total_tokens": 250},
            "choices": [{"finish_reason": finish,
                         "message": {"content": json.dumps(ANSWER), "reasoning": "private-trace"}}],
            "headers": {"Authorization": "private-header"}}


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.examples = {item["id"]: item for item in cases()}

    def facts(self, case_id):
        case = self.examples[case_id]
        return prepare(case["question"], case["query"])[0]

    def test_schedule_covers_each_pair_once(self):
        plan = [(case["id"], model) for case, model in run.schedule()]
        self.assertCountEqual(plan, [(c, m) for c in self.examples for m in MODELS])
        self.assertEqual(len(plan), 81)

    def test_input_and_log_exclude_gold_headers_and_private_trace(self):
        case = dict(self.examples["S01"], why="private-comment", api_key="private-field")
        send = Mock(return_value=(reply(), None))
        row = run.measure(case, MICRO, send=send)
        send.assert_called_once()
        body, = send.call_args.args
        card = json.loads(body["messages"][1]["content"])
        self.assertEqual(card, {"query": case["query"], "question": case["question"],
                                **self.facts("S01")})
        self.assertNotIn("private-", json.dumps([body, row]))
        self.assertNotIn("Authorization", json.dumps([body, row]))
        self.assertTrue(row["solved"])
        self.assertEqual(row["request_sha256"], run.fingerprint(body))
        # Переразметка меняет только оценку, а не тело API-запроса.
        changed = run.measure(dict(case, expected={}), MICRO, send=send)
        self.assertEqual(row["request_sha256"], changed["request_sha256"])
        self.assertEqual(changed["status"], "retrieval")
        self.assertFalse(changed["solved"])

    def test_full_timer_includes_context_and_validation(self):
        with patch.object(run, "time") as clock:
            clock.perf_counter.side_effect = [10.0, 10.25, 11.25, 11.5]
            row = run.measure(self.examples["S01"], MICRO, send=lambda _: (reply(), None))
        self.assertEqual(row["seconds"], 1.5)
        self.assertEqual(row["calls"][0]["seconds"], 1.0)

    def test_missing_data_needs_a_question_and_only_available_sources(self):
        for case_id, ids, question in [
            ("S05", [], "Какой узел нужен?"),
            ("D10", [], "На каком узле находится раздел?"),
            ("C06", ["R48"], "Какой код выхода зафиксирован в последнем снимке?"),
        ]:
            with self.subTest(case=case_id):
                facts = self.facts(case_id)
                draft = {"mode": "clarify", "summary": "Недостаточно данных.",
                         "next": question, "sources": ids}
                self.assertEqual(card_for(facts, json.dumps(draft), "stop")["draft"], draft)
                for change, reason in [({"next": "Проверьте данные."}, "question"),
                                       ({"mode": "answer"}, "mode"),
                                       ({"sources": ["R47"]}, "sources")]:
                    card = card_for(facts, json.dumps({**draft, **change}), "stop")
                    self.assertEqual(card["status"], reason)
                    self.assertIsNone(card["draft"])

    def test_rejected_drafts_keep_facts_for_manual_review(self):
        facts = self.facts("S01")
        for text, reason in [
            ("", "empty"), ("{", "invalid_json"), ("[]", "schema"),
            (json.dumps(dict(ANSWER, sources=[])), "sources"),
            (json.dumps(dict(ANSWER, sources=["R07", "R12"])), "sources"),
            (json.dumps(dict(ANSWER, summary=" ")), "empty_or_language"),
            (json.dumps(dict(ANSWER, next="Перезапустите службу.")), "action"),
        ]:
            with self.subTest(reason=reason):
                card = card_for(facts, text, "stop")
                self.assertEqual(card["status"], reason)
                self.assertEqual(card["facts"], facts)
                self.assertIsNone(card["draft"])
                self.assertIn(reason, card["fallback"])

    def test_network_failure_does_not_invent_zero_cost_or_usage(self):
        for reason in ("timeout", "network", "http_429", "bad_json"):
            with self.subTest(reason=reason):
                row = run.measure(self.examples["S01"], MICRO, send=lambda _: ({}, reason))
                self.assertEqual(row["status"], reason)
                self.assertFalse(row["solved"])
                self.assertEqual(row["call_count"], 1)
                for field in ("input", "output", "total", "usd"):
                    self.assertIsNone(row[field])

    def test_truncated_response_is_paid_but_unsolved(self):
        row = run.measure(self.examples["S01"], MICRO, send=lambda _: (reply("length"), None))
        self.assertFalse(row["solved"])
        self.assertEqual(row["status"], "length")
        self.assertEqual(row["total"], 250)
        self.assertEqual(Decimal(row["usd"]), Decimal("0.000014"))


class PriceTests(unittest.TestCase):
    def test_cache_is_part_of_input_and_not_billed_twice(self):
        # 60 обычных, 40 кэшированных, 20 выходных.
        self.assertEqual(token_price(OPEN, 100, 20, 40, "Groq"), Decimal("0.00002100"))
        self.assertIsNone(token_price(MICRO, 100, 20, 40))
        with self.assertRaises(ValueError):
            token_price(OPEN, 100, 20, 101)

    def test_paid_retry_and_prior_failed_call_both_count(self):
        first = run.extract(reply("length"), None, 2)
        second = run.extract(reply(), None, 1)
        second["billed_usd"] = "0.000011"
        result = totals(MICRO, [first, second])
        self.assertEqual(result["call_count"], 2)
        self.assertEqual((result["input"], result["output"], result["total"]), (400, 100, 500))
        self.assertEqual(Decimal(result["usd"]), Decimal("0.000025"))

    def test_unknown_counts_do_not_erase_a_known_bill(self):
        unknown = run.extract({"usage": {"cost": "0.000010"}}, "bad_response", 1)
        result = totals(MICRO, [unknown, run.extract(reply(), None, 1)])
        self.assertIsNone(result["total"])
        self.assertEqual(Decimal(result["usd"]), Decimal("0.000024"))
