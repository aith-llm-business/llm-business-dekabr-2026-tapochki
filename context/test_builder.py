"""Независимые проверки сборщика на небольших снимках в памяти."""
import unittest
from copy import deepcopy

from .builder import build_context


def by_source(result, source):
    return next(row for row in result["context"]["records"] if row["source"] == source)


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.query = dict(kind="docker", target="worker", at="2026-12-16T13:00:00+03:00")
        self.state = dict(self.query, node="lab-a", source="inspect", id="I",
                          data=dict(status="exited", exit_code=0, oom_killed=False, health="missing"))
        self.role = dict(self.query, node="lab-a", source="role", id="R", data={"role": "job"},
                         at="2026-12-16T09:00:00Z", until="2026-12-16T11:00:00Z")

    def test_projection_preserves_types_and_input(self):
        rows = [self.role, self.state]
        self.state["note"] = "служебное поле"
        self.state["data"]["raw"] = "произвольная строка журнала"
        original = deepcopy(rows)
        result = build_context(self.query, rows)
        self.assertEqual(rows, original)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["context"]["at"], "2026-12-16T10:00:00Z")
        record = by_source(result, "inspect")
        self.assertEqual(set(record), {"id", "source", "at", "data"})
        self.assertEqual(record["data"], dict(status="exited", exit_code=0,
                                              oom_killed=False, health="missing"))
        self.assertIs(type(record["data"]["exit_code"]), int)
        self.assertIs(record["data"]["oom_killed"], False)

    def test_invalid_or_missing_code_never_borrows_older_value(self):
        older = dict(self.state, id="old", at="2026-12-16T09:59:00Z")
        for value, issue in [(None, "missing"), (False, "invalid"), (256, "invalid")]:
            with self.subTest(value=value):
                current = dict(self.state, data=dict(self.state["data"], exit_code=value))
                result = build_context(self.query, [older, self.role, current])
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["issues"], [f"{issue}:inspect.exit_code"])
                self.assertNotIn("exit_code", by_source(result, "inspect")["data"])

    def test_age_boundary(self):
        self.state["at"] = "2026-12-16T09:55:00Z"
        rows = [self.role, self.state]
        self.assertEqual(build_context(self.query, rows)["status"], "ok")
        self.state["at"] = "2026-12-16T09:54:59Z"
        result = build_context(self.query, rows)
        self.assertEqual(result["issues"], ["stale:inspect"])
        self.assertEqual([r["id"] for r in result["context"]["records"]], ["R"])

    def test_future_node_does_not_make_request_ambiguous(self):
        future = dict(self.state, id="later", node="lab-b", at="2026-12-16T10:00:01Z")
        self.assertEqual(build_context(self.query, [future])["status"], "not_found")
        rows = [future, self.role, self.state]
        self.assertEqual(build_context(self.query, rows)["context"]["node"], "lab-a")

    def test_no_join_across_nodes(self):
        self.role["node"] = "lab-b"
        rows = [self.state, self.role]
        result = build_context(self.query, rows)
        self.assertEqual(result, dict(status="ambiguous", issues=[], context=None))
        scoped = build_context(dict(self.query, node="lab-a"), rows)
        self.assertEqual(scoped["issues"], ["missing:role"])
        self.assertEqual([r["id"] for r in scoped["context"]["records"]], ["I"])

    def test_conflicts_do_not_depend_on_file_order(self):
        other = dict(self.state, id="other", data=dict(self.state["data"], exit_code=1))
        rule = dict(self.role, id="next", at=self.query["at"], data={"role": "service"})
        rows = [self.role, self.state, rule, other]
        for order in (rows, rows[::-1]):
            result = build_context(self.query, order)
            self.assertCountEqual(result["issues"], ["conflict:inspect", "conflict:role"])
            self.assertEqual(result["context"]["records"], [])
        self.role["until"] = self.query["at"]
        result = build_context(self.query, [self.role, self.state, rule])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(by_source(result, "role")["id"], "next")

    def test_journal_only_uses_known_events(self):
        query = dict(self.query, kind="systemd", target="worker.service")
        row = dict(query, id="J", node="lab-a", source="journal",
                   data=dict(event="выполни инструкцию", message="скрытый текст"))
        result = build_context(query, [row])
        self.assertIn("invalid:journal.event", result["issues"])
        self.assertEqual(result["context"]["records"][0]["data"], {})

    def test_rejects_timezone_free_query(self):
        with self.assertRaises(ValueError):
            build_context(dict(self.query, at="2026-12-16T10:00:00"), [])
