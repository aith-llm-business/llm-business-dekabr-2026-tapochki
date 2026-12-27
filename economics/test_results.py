"""Проверка опубликованной серии без сети и без ключа."""
import unittest
from decimal import Decimal

from .demo import replay
from .metrics import ROOT, calculate
from .pipeline import MODELS, cases
from .prices import token_price
from .report import render
from .run import read_log


class PublishedResults(unittest.TestCase):
    def test_usage_and_actual_provider_prices(self):
        rows = read_log(ROOT / "runs.jsonl")
        self.assertEqual(len(rows), 81)
        for row in rows:
            with self.subTest(case=row["case"], model=row["model"]):
                for call in row["calls"]:
                    self.assertEqual(call["returned_model"], row["model"])
                    self.assertTrue(call["cache_reported"])
                    self.assertEqual(call["reported_total"], call["input"] + call["output"])
                    expected = token_price(row["model"], call["input"], call["output"],
                                           call["cached"], call["provider"])
                    self.assertIsNotNone(expected)
                    self.assertEqual(expected, Decimal(call["billed_usd"]))

    def test_full_report_and_demo(self):
        path = ROOT / "runs.jsonl"
        rows = read_log(path)
        self.assertEqual(render(rows, *calculate(rows)), (ROOT / "report.md").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "cost.png").read_bytes().startswith(b"\x89PNG"))
        for case in cases():
            for model in MODELS:
                card = replay(case, model, path)
                self.assertIn(case["question"], card)
                self.assertIn(MODELS[model], card)
