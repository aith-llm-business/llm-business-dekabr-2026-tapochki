"""Проверки учебных ветвей дежурного, выполняются без сетевого подключения."""
import unittest
from unittest.mock import patch

from defense.workflow.inspect_disk import used_percent
from defense.workflow.walkthrough import APPROVAL_TTL, TrainingService, describe, finish


class WalkthroughTests(unittest.TestCase):
    def setUp(self):
        self.service = TrainingService()
        self.before = self.service.observe()

    def resolve(self, *, role="operator", confirmed=True, age=0):
        return finish(self.service, self.before, role=role, confirmed=confirmed, approval_age=age)

    def test_confirmed_healthy_service_closes(self):
        result = self.resolve()
        self.assertEqual((result["decision"], result["probe_http_simulated"]), ("closed", 200))
        self.assertEqual(result["after"]["ActiveState"], "active")

    def test_active_service_with_failed_probe_is_escalated(self):
        self.service.healthy_after_start = False
        result = self.resolve()
        self.assertEqual((result["decision"], result["probe_http_simulated"]), ("escalated", 503))
        self.assertEqual(result["after"]["ActiveState"], "active")

    def test_denial_keeps_state(self):
        for args, decision in [({"role": "viewer"}, "denied"), ({"confirmed": False}, "cancelled"),
                               ({"age": APPROVAL_TTL}, "expired")]:
            with self.subTest(decision=decision):
                result = self.resolve(**args)
                self.assertEqual(result, {"decision": decision, "after": self.before})

    def test_updated_snapshot_invalidates_approval(self):
        self.service.revision += 1
        self.assertEqual(self.resolve()["decision"], "stale")
        self.assertEqual(self.service.active, "inactive")

    def test_other_unit_is_denied(self):
        self.service.unit = "other-demo.service"
        self.assertEqual(self.resolve()["decision"], "denied")
        self.assertEqual(self.service.active, "inactive")

    def test_same_approval_cannot_start_twice(self):
        self.assertEqual(self.resolve()["decision"], "closed")
        self.assertEqual(self.resolve()["decision"], "stale")
        self.assertEqual(self.service.revision, 2)

    def test_unavailable_model_keeps_the_facts(self):
        with patch("http.client.HTTPConnection.request", side_effect=ConnectionRefusedError("отказ")):
            answer = describe(self.before, "ollama", "Наблюдаемые факты")
        self.assertEqual(answer["source"], "резервный шаблон")
        self.assertEqual(answer["text"], "Наблюдаемые факты")

    def test_disk_ratio_keeps_zero_and_marks_missing_data(self):
        self.assertEqual(used_percent(1000, 1000), 0)
        self.assertEqual(used_percent(1000, 0), 100)
        self.assertIsNone(used_percent(0, 0))


if __name__ == "__main__":
    unittest.main()
