"""Показать карточку дежурного с фактами и сохранённым ответом, без сети."""
import argparse
import json
from pathlib import Path
from .pipeline import MODELS, OPEN, prepare, cases, card_for
from .run import read_log, fingerprint, payload


def replay(case, model, log):
    facts, messages = prepare(case["question"], case["query"])
    row = next(r for r in read_log(log) if (r["case"], r["model"]) == (case["id"], model))
    if fingerprint(payload(model, messages)) != row["request_sha256"]:
        raise ValueError("Вход изменился после прогона")
    last = row["calls"][-1]
    card = card_for(facts, last["text"], last["finish"])
    lines = [case["question"], f'{MODELS[model]} · {row["seconds"]:.3f} с · {row["status"]}', ""]
    for record in (facts["context"] or {}).get("records", []):
        data = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in record["data"].items())
        lines.append(f'{record["id"]}  {record["at"]}  {record["source"]}  {data} {record.get("unit", "")}'.rstrip())
    if facts["status"] != "ok":
        lines.append(" · ".join([facts["status"], *facts["issues"]]))
    if row["solved"] and card["draft"]:
        draft = card["draft"]
        lines.extend(["", "Черновик для проверки", draft["summary"], draft["next"]])
        if draft["sources"]:
            lines.append("Ссылки модели — " + ", ".join(draft["sources"]))
    else:
        lines.extend(["", card["fallback"] or "Передано на ручной разбор.", row.get("objection", "")])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = {case["id"]: case for case in cases()}
    parser.add_argument("case", choices=source)
    parser.add_argument("--model", default=OPEN, choices=MODELS)
    parser.add_argument("--log", type=Path, default=Path(__file__).with_name("runs.jsonl"))
    args = parser.parse_args()
    print(replay(source[args.case], args.model, args.log))


if __name__ == "__main__":
    main()
