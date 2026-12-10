"""Verify fixture classifications offline, optionally comparing complete original events."""

import argparse
import hashlib
import json
from pathlib import Path
import sys


def levels_from_status(status):
    # С. М. Соколов, ВКР, RuleEngine.evaluate_docker. Из ветки статуса взяты
    # условие создания события и выражение для severity. Остальные ветки и поля
    # события в эту автономную проверку двух снимков не входят.
    status = status.lower()
    if status in {"exited", "dead", "created", "restarting"}:
        return ["critical" if status in {"dead", "restarting"} else "warning"]
    return []


def main():
    parser = argparse.ArgumentParser(description="Офлайн-проверка правила ВКР на двух учебных снимках Docker.")
    parser.add_argument("project", type=Path, nargs="?", help="Дополнительно сверить целые события с локальным оригиналом ВКР")
    args = parser.parse_args()
    recorded = json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))["original_component_run"]
    for case in recorded["cases"]:
        status = case["input"]["status"]
        levels = levels_from_status(status)
        expected = [event["severity"] for event in case["events"]]
        if levels != expected:
            parser.exit(1, f"{status}: количество или уровень событий отличается от записи оригинала.\n")
        print(f"{status}: событий {len(levels)}, уровни {', '.join(levels) or '—'}; совпало с оригиналом.")
    if args.project is None:
        return

    src = args.project.resolve() / "src"
    for filename, expected_hash in recorded["source_files_sha256"].items():
        path = src / filename
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            parser.exit(1, f"Остановлено: исходный файл отсутствует или версия отличается: {filename}\n")

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(src))
    from vkr_monitor.config import AppConfig
    from vkr_monitor.models import ContainerInfo, DockerSnapshot
    from vkr_monitor.rules.rule_engine import RuleEngine

    engine = RuleEngine(AppConfig())
    fields = ("severity", "source", "title", "description", "status", "recommended_action", "requires_confirmation")
    for case in recorded["cases"]:
        data = case["input"]
        state = data["status"]
        container = ContainerInfo(id="fixture-01", name=data["object"], image="demo-image", status=state, state=state)
        events = engine.evaluate_docker(DockerSnapshot(available=data["source_available"], containers=[container]))
        actual = [{key: getattr(event, key) for key in fields} for event in events]
        if actual != case["events"]:
            parser.exit(1, f"{state}: результат отличается от записи.\n")
        print(f"{state}: событий {len(actual)}, результат совпал.")


if __name__ == "__main__":
    main()
