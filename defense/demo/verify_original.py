"""Verify fixture classifications offline, optionally comparing complete original events."""

import argparse
import hashlib
from importlib import import_module
import json
from pathlib import Path
import sys


def levels_from_status(status):
    # С. М. Соколов, RuleEngine.evaluate_docker. Из ветки статуса взяты
    # условие создания события и выражение для severity. Остальные ветки и поля
    # события в эту автономную проверку двух снимков не входят.
    status = status.lower()
    if status in {"exited", "dead", "created", "restarting"}:
        return ["critical" if status in {"dead", "restarting"} else "warning"]
    return []


def main():
    parser = argparse.ArgumentParser(description="Офлайн-проверка правила на двух учебных снимках Docker.")
    parser.add_argument("project", type=Path, nargs="?", help="Дополнительно сверить целые события с локальным исходным проектом")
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
    packages = [entry.parent.parent for entry in src.glob("*/rules/rule_engine.py")
                if hashlib.sha256(entry.read_bytes()).hexdigest() == recorded["source_sha256"]]
    if len(packages) != 1:
        parser.exit(1, "Остановлено: нужен один пакет с проверенной версией модуля правил.\n")
    package = packages[0]
    for filename, expected_hash in recorded["source_files_sha256"].items():
        path = package / filename
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            parser.exit(1, f"Остановлено: исходный файл отсутствует или версия отличается: {filename}\n")

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(src))
    config = import_module(f"{package.name}.config")
    models = import_module(f"{package.name}.models")
    rules = import_module(f"{package.name}.rules.rule_engine")

    engine = rules.RuleEngine(config.AppConfig())
    fields = ("severity", "source", "title", "description", "status", "recommended_action", "requires_confirmation")
    for case in recorded["cases"]:
        data = case["input"]
        state = data["status"]
        container = models.ContainerInfo(id="fixture-01", name=data["object"], image="demo-image", status=state, state=state)
        events = engine.evaluate_docker(models.DockerSnapshot(available=data["source_available"], containers=[container]))
        actual = [{key: getattr(event, key) for key in fields} for event in events]
        if actual != case["events"]:
            parser.exit(1, f"{state}: результат отличается от записи.\n")
        print(f"{state}: событий {len(actual)}, результат совпал.")


if __name__ == "__main__":
    main()
