import unittest
from decimal import Decimal
from math import floor

from .metrics import hardware, intersection, quantiles, summarize, validate


def sample(done, incoming, outgoing, cost):
    call = {"input": incoming, "output": outgoing}
    return dict(solved=done, usd=cost, seconds=2, input=incoming, output=outgoing,
                total=incoming + outgoing if incoming is not None else None, calls=[call])


class TestMetrics(unittest.TestCase):
    def test_linear_interpolation(self):
        self.assertEqual(quantiles([None, 0, 10, 20, 30, 40]), [20, 36, 38])
        self.assertEqual(quantiles([42]), [42] * 3)
        self.assertEqual(quantiles([]), [None] * 3)

    def test_cost_of_failed_runs_included_and_totals_first(self):
        group = [sample(True, 100, 1, "0.12"), sample(False, 1, 100, "0.08")]
        stats = summarize(group, 10)
        self.assertEqual(stats["budget"], 2)
        self.assertEqual(stats["full"], Decimal("0.20"))
        self.assertEqual(stats["quantiles"]["total"][-1], 101)
        self.assertNotEqual(stats["quantiles"]["input"][-1] + stats["quantiles"]["output"][-1], 101)
        self.assertEqual(summarize(group[1:])["known"], Decimal("0.08"))
        self.assertIsNone(summarize(group[1:])["rate"])
        self.assertIsNone(hardware(group[1:]))

    def test_unknown_usage_not_free(self):
        group = [sample(True, 200, 30, "0.1"), sample(False, None, None, None)]
        result = summarize(group)
        self.assertIsNone(result["rate"])
        self.assertIsNone(hardware(group))
        self.assertEqual(result["gaps"], 1)
        self.assertEqual(result["missing"]["output"], 1)
        self.assertEqual(result["quantiles"]["input"], [200] * 3)

    def test_capacity_includes_failed_calls_and_peak(self):
        group = [sample(True, 100, 45, "0.1"), sample(False, 100, 45, "0.1")]
        group[0]["calls"] *= 2
        hw = hardware(group)
        self.assertAlmostEqual(hw["per_solution"], 3 * hw["per_call"])
        self.assertEqual(hw["capacity"], floor(30 * 24 * 3600 * .95 / 2 / hw["per_solution"]))
        self.assertIsNone(intersection(0, hw))
        self.assertAlmostEqual(intersection(hw["marginal"] + 1, hw), hw["fixed"])

    def test_no_incomplete_series(self):
        with self.assertRaises(ValueError):
            validate([])
