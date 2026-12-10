"""Проверка заполнения текущей файловой системы. Запуск из корня: python3 -m defense.workflow.inspect_disk"""
import argparse
from datetime import datetime, timezone
import json
import os

from defense.evaluation.evaluate import template
from defense.workflow.walkthrough import describe


def used_percent(total, free):
    if total <= 0 or not 0 <= free <= total:
        return None
    return 100 * (total - free) / total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--explain", choices=("rules", "ollama", "compact"), default="rules")
    args = parser.parse_args()
    try:
        stats = os.statvfs(".")
        observed = {"used_pct": used_percent(stats.f_blocks, stats.f_bfree),
                    "inode_pct": used_percent(stats.f_files, stats.f_ffree), "age_min": 0}
    except (AttributeError, OSError):
        observed = {"used_pct": None, "inode_pct": None, "age_min": None}

    decision, evidence = template("disk", observed)
    summary = {"normal": "Оба показателя ниже порога 90%.",
               "review": "Хотя бы один показатель достиг 90%. Проверьте динамику заполнения.",
               "unknown": "Данных для решения недостаточно. Требуется повторное наблюдение."}[decision]
    fields = {key: round(value, 3) if value is not None else None for key, value in observed.items()}
    # Порог сравнивается до округления. В LLM попадают только показатели и решение.
    card = {"kind": "disk", "observation": fields, "threshold_pct": 90, "decision": decision,
            "evidence": evidence}
    report = {"observed_at": datetime.now(timezone.utc).isoformat(), **card,
              "explanation": describe(card, args.explain, summary)}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
