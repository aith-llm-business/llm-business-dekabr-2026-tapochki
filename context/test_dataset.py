"""Сверка полей реальных выходов сборщика с учебным файлом, отдельно от метрики ID."""
import json
import unittest
from datetime import datetime, timezone

from .builder import build_context, load_rows
from .evaluate import GOLD, REPORT, measure, report


class DatasetTests(unittest.TestCase):
    def test_service_transition_expires_previous_readings(self):
        rows = load_rows()
        query = dict(node="lab-a", kind="systemd", target="course-demo.service")
        # R06 разделяет два состояния, хотя предыдущая проба R05 моложе пяти минут.
        for time, ids, issues in [
            ("09:58:51", ["R01", "R03", "R04", "R05"], []),
            ("09:58:53", ["R01", "R06"], ["stale:systemd"]),
            ("09:59:00", ["R01", "R06", "R07"], []),
        ]:
            with self.subTest(time=time):
                result = build_context(dict(query, at=f"2026-12-16T{time}Z"), rows)
                self.assertCountEqual([r["id"] for r in result["context"]["records"]], ids)
                self.assertEqual(result["issues"], issues)
                self.assertEqual(result["status"], "partial" if issues else "ok")

    def test_published_results(self):
        items = list(measure())
        self.assertEqual(REPORT.read_text(encoding="utf-8"), report(items))
        self.assertEqual([r["id"] for r in items if not r["match"]], [])

    def test_payloads_against_source(self):
        # Ручная проверка исключений для этой редакции корпуса. Все остальные значения
        # обязаны передаваться дословно, включая false, 0 и результаты неудачных проб.
        omit = {"R06": "note", "R29": "inode_pct", "R31": "used_pct",
                "R45": "exit_code", "R46": "exit_code", "R48": "exit_code", "R53": "exit_code"}
        rows = load_rows()
        by_id = {r["id"]: r for r in rows}
        for line in GOLD.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            query = case["query"]
            with self.subTest(case=case["id"]):
                result = build_context(query, rows)
                self.assertEqual(result, build_context(query, rows[::-1]))
                ctx = result["context"]
                ids = case["expected"]["ids"]
                if not ids:
                    self.assertIsNone(ctx)
                    continue
                at = datetime.fromisoformat(query["at"].replace("Z", "+00:00"))
                self.assertEqual(ctx["at"], at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                self.assertEqual(ctx["node"], query.get("node", by_id[ids[0]]["node"]))
                self.assertEqual((ctx["kind"], ctx["target"]), (query["kind"], query["target"]))
                self.assertCountEqual([r["id"] for r in ctx["records"]], ids)
                for record in ctx["records"]:
                    row = by_id[record["id"]]
                    for key in ("node", "kind", "target"):
                        self.assertEqual(row[key], ctx[key])
                    expected = {k: row[k] for k in ("id", "at", "source", "until") if k in row}
                    if row["kind"] == "disk":
                        expected["unit"] = "%"
                    expected["data"] = {k: v for k, v in row["data"].items() if k != omit.get(row["id"])}
                    self.assertEqual(json.dumps(record, sort_keys=True), json.dumps(expected, sort_keys=True))
