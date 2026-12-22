"""Независимые симуляторы в отдельных процессах. Эталоны здесь не читаются."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from fastapi.testclient import TestClient
from bank import server
from support.supervisor import handle
from support.__main__ import save
import tracing


def sample(job):
    suite, qid, client_id, text, base = job
    with TestClient(server.app) as api:
        # Контрольный контур существует только в стенде проверки.
        api.post("/staff", headers={"X-Staff-Key":server.staff_key}, json={"action":"reset"}).raise_for_status()
        result, events = handle(api, client_id, text)
    if tracing.client():
        tracing.client().flush()
    record = dict(id=qid, **result)
    save(base / "events" / f"{qid}-{client_id}.json", events)
    save(base / "rows" / f"{qid}-{client_id}.json", record)
    print(qid, client_id, result["decision"], result["calls"], result["tokens"]["total"],
          result["elapsed_ms"], result["statuses"], flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path(".cache"))
    parser.add_argument("--workers", type=int, default=1, choices=range(1,5))
    parser.add_argument("--only", nargs="+", help="Пары вида M06-C1. При указании пересчитываются.")
    args = parser.parse_args()
    jobs = []
    for suite in ("bank", "supervisor"):
        for line in Path(f"eval/{suite}_questions.jsonl").read_text().splitlines():
            row = json.loads(line)
            for cid in ("C1","C2","C3","C4"):
                jobs.append((suite, row["id"], cid, row["question"], args.dir))
    def path(job):
        return args.dir / "rows" / f"{job[1]}-{job[2]}.json"
    only = set(args.only or [])
    if only - {path(j).stem for j in jobs}:
        parser.error("Неизвестная пара")
    pending = [j for j in jobs if (path(j).stem in only if only else not path(j).exists())]
    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(sample, pending))
    else:
        for j in pending:
            sample(j)
    for suite in ("bank", "supervisor"):
        records = [json.loads(path(j).read_text()) for j in jobs if j[0] == suite and path(j).exists()]
        if records:
            (args.dir / f"{suite}-run.jsonl").write_text("".join(
                json.dumps(r, ensure_ascii=False) + "\n" for r in records))


if __name__ == "__main__":
    main()
