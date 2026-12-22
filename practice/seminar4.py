"""Пакетная проверка тем же обработчиком и в том же формате, что в интерфейсе."""
import argparse
import json
from pathlib import Path

import app
import provider
import tracing

OUT = Path(".cache/seminar4")
CASES = ["Q40", "N01", "Q17", "Q18", *list(app.refusals)[1:]]


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def run(qids, modes):
    OUT.mkdir(exist_ok=True, parents=True)
    file = OUT / "horizon.json"
    runs = json.loads(file.read_text()) if file.exists() else {}
    for mode in modes:
        label = app.methods[mode][0]
        batch = runs.setdefault(f"{mode}/2/true", dict(
            name=f"{label} · K=2 · с ответом", mode=mode, top_k=2, generate=True,
            model=provider.MODEL, embedding=provider.EMBED, rows={}))
        if batch["model"] != provider.MODEL or batch["embedding"] != provider.EMBED:
            raise ValueError("Для новых моделей используйте отдельную папку результатов.")
        for qid in qids:
            question = app.questions[qid]["question"]
            if batch["rows"].get(qid, {}).get("answer"):
                continue
            with tracing.journal() as log:
                result = app.ask(app.Question(question=question, mode=mode, qid=qid))
            batch["rows"][qid] = dict(result, question=question)
            save(OUT / f"{mode}-{qid}.json", log)
            save(file, runs)
            print(mode, qid, result["elapsed_ms"], [r["id"] for r in result["sources"]],
                  [(e.get("usage_details"), e.get("cost_details")) for e in log if "model" in e],
                  result["generation_error"] or "OK", flush=True)
            if result["generation_error"]:
                raise RuntimeError(result["generation_error"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=app.methods)
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    try:
        run(args.ids or CASES, [args.mode] if args.mode else app.methods)
    finally:
        if tracing.client():
            tracing.client().flush()
