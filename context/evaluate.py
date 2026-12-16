"""Воспроизводимый замер отбора записей. Разметка доступна только здесь."""
import argparse
import json
from pathlib import Path

from .builder import build_context, load_rows

ROOT = Path(__file__).parent
GOLD = ROOT / "gold.jsonl"
REPORT = ROOT / "report.md"
GROUPS = {"typical": "Типичные", "hard": "Сложные", "edge": "Пограничные"}
KINDS = {"systemd": "Службы systemd", "disk": "Диски Linux", "docker": "Контейнеры Docker"}


def signature(result):
    records = (result["context"] or {}).get("records", [])
    return {"status": result["status"], "ids": sorted(r["id"] for r in records),
            "issues": sorted(result["issues"])}


def measure():
    rows = load_rows()
    by_id = {r["id"]: r for r in rows}
    cases = [json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines()]
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Набор пуст или номера тестов повторяются.")
    for case in cases:
        query, gold = case["query"], case["expected"]
        ids = gold["ids"]
        if len(set(ids)) != len(ids) or set(ids) - by_id.keys() or case["group"] not in GROUPS:
            raise ValueError(f"Проверьте разметку {case['id']}.")
        expected = {"status": gold["status"], "ids": sorted(ids), "issues": sorted(gold["issues"])}
        actual = signature(build_context(query, rows))
        base = signature(build_context(query, rows, latest_only=True))
        yield {**case, "expected": expected, "actual": actual, "base": base,
               "match": actual == expected, "base_match": base == expected}


def score(items, field):
    hits = sum(item[field] for item in items)
    return f"{hits}/{len(items)} ({hits / len(items):.1%})".replace(".", ",")


def label(selection):
    parts = [selection["status"], *selection["ids"], *selection["issues"]]
    return " ".join(f"`{part}`" for part in parts)


def report(items):
    lines = ["# Проверка сборки контекста", "",
             "Результат команды `python3 -m context.evaluate`. "
             "[Запросы и разметка](gold.jsonl) · [Источники](observations.jsonl) · "
             "[Методика и выводы](README.md)", "",
             "Зачёт требует точного совпадения статуса, ID записей и признаков нехватки данных. "
             "Порядок не влияет. Лишняя запись, пропуск или дубль считаются ошибкой.", "",
             "| Набор | Последняя запись | Сборщик |", "|---|---:|---:|"]
    for title, subset in [("Все запросы", items)] + [
        (title, [r for r in items if r["group"] == key]) for key, title in GROUPS.items()
    ]:
        if subset:
            lines.append(f"| {title} | {score(subset, 'base_match')} | {score(subset, 'match')} |")
    for kind, title in KINDS.items():
        lines.extend(["", f"## {title}", "",
                      "| ID | Запрос дежурного | Эталон | Последняя запись | Сборщик | Зачёт сборщика |",
                      "|---|---|---|---|---|---|"])
        for r in items:
            if r["query"]["kind"] != kind:
                continue
            question = r["question"].replace("|", "\\|")
            verdict = "да" if r["match"] else "нет"
            lines.append(f"| {r['id']} | {question} | {label(r['expected'])} | "
                         f"{label(r['base'])} | {label(r['actual'])} | {verdict} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="обновить report.md")
    mode.add_argument("--check", action="store_true", help="проверить соответствие report.md")
    mode.add_argument("--json", action="store_true", help="вывести все сравнения в JSON")
    args = parser.parse_args()
    items = list(measure())
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return
    text = report(items)
    for field, name in (("base_match", "Последняя запись"), ("match", "Сборщик")):
        misses = [item["id"] for item in items if not item[field]]
        print(f"{name} — {score(items, field)}. Расхождения — {', '.join(misses) or 'нет'}.")
    if args.write:
        REPORT.write_text(text, encoding="utf-8")
    elif args.check and REPORT.read_text(encoding="utf-8") != text:
        raise SystemExit("Повторный замер отличается от report.md.")
    if not all(item["match"] for item in items):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
