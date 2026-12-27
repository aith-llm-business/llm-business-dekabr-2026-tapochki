"""Прикрепить замечания к текстам конкретного прогона без изменения исходного файла."""
import argparse
import json
from pathlib import Path
from .run import fingerprint, read_log
from .metrics import validate


def apply(rows, notes):
    validate(rows)
    pending = dict(notes)
    for row in rows:
        key = row["case"] + " " + row["model"]
        if key in pending:
            reason = pending.pop(key)
            if not isinstance(reason, str) or not reason.strip() or row["status"] != "ok":
                raise ValueError(f"Недопустимое замечание для {key}")
            row.update(status="review", solved=False, objection=reason,
                       reviewed_sha256=fingerprint(row["calls"][-1]["text"]))
    if pending:
        raise ValueError("Неизвестные пары — " + ", ".join(pending))
    validate(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("notes", type=Path, help="Словарь JSON, ключ — ID и модель через пробел")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    rows = apply(read_log(args.log), json.loads(args.notes.read_text(encoding="utf-8")))
    with args.out.open("x", encoding="utf-8") as file:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=file)


if __name__ == "__main__":
    main()
