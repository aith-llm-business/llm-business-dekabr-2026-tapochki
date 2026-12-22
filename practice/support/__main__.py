"""Запуск на локальном банке, отдельная история на каждый запрос."""
import argparse
import json
from pathlib import Path
from uuid import uuid4

import httpx
import tracing
from .supervisor import handle


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client")
    parser.add_argument("question")
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:8005", timeout=5, trust_env=False) as http:
        result, log = handle(http, args.client, args.question)
    path = Path(".cache/requests") / f"{uuid4().hex}.json"
    save(path, {"result": result, "events": log})
    print(result["answer"])
    print("Регламенты", ", ".join(result["sources"]))
    print(result["decision"], "·", result["calls"], "вызовов модели ·", result["elapsed_ms"], "мс ·", path)
    if tracing.client():
        tracing.client().flush()


if __name__ == "__main__":
    main()
