"""Явный онлайн-запуск. Из ключей читается только DISPUTA_API_KEY."""
import argparse
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from context.evaluate import signature
from .pipeline import MODELS, OPEN, OPTIONS, cases, prepare, card_for
from .prices import totals

ENDPOINT = "https://disputa.ru/api/llm/v1/chat/completions"
TIMEOUT = 45
MAX_BUDGET = Decimal("0.10")


def payload(model, messages):
    params = dict(model=model, messages=messages, **OPTIONS)
    if model == OPEN:
        params["reasoning"] = {"effort": "low"}
    return params


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def query_api(body):
    import httpx

    try:
        response = httpx.post(ENDPOINT, json=body, timeout=TIMEOUT, follow_redirects=False,
                              headers={"Authorization": "Bearer " + os.environ["DISPUTA_API_KEY"]})
        if response.status_code != 200:
            return {}, f"http_{response.status_code}"
        result = response.json()
        return (result, None) if isinstance(result, dict) else ({}, "bad_response")
    except httpx.TimeoutException:
        return {}, "timeout"
    except httpx.HTTPError:
        return {}, "network"
    except ValueError:
        return {}, "bad_json"


def extract(data, error, seconds):
    usage = data.get("usage") or {}
    if not isinstance(usage, dict):
        usage, error = {}, "bad_response"
    details = usage.get("prompt_tokens_details")
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
        choice, error = {}, error or "bad_response"
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    bill = usage.get("cost")
    content = (choice.get("message") or {}).get("content") or ""
    return {"returned_model": data.get("model"), "provider": data.get("provider"),
            "finish": error or choice.get("finish_reason") or "no_finish",
            "seconds": seconds, "input": usage.get("prompt_tokens"),
            "output": usage.get("completion_tokens"), "cached": cached or 0,
            "cache_reported": cached is not None, "reported_total": usage.get("total_tokens"),
            "billed_usd": str(bill) if bill is not None else None,
            "text": content if isinstance(content, str) else ""}


def measure(case, model, send=query_api):
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    start = time.perf_counter()
    facts, messages = prepare(case["question"], case["query"])
    body = payload(model, messages)
    before_call = time.perf_counter()
    data, error = send(body)
    call = extract(data, error, round(time.perf_counter() - before_call, 6))
    card = card_for(facts, call["text"], call["finish"])
    elapsed = round(time.perf_counter() - start, 6)
    actual = signature(facts)
    status = card["status"] if actual == case["expected"] else "retrieval"
    return {"case": case["id"], "model": model, "started_utc": stamp, "seconds": elapsed,
            "request_sha256": fingerprint(body), "retrieved": actual,
            "status": status, "solved": status == "ok", **totals(model, [call]), "calls": [call]}


def schedule():
    models = list(MODELS)
    for i, case in enumerate(cases()):
        offset = i % len(models)
        for model in models[offset:] + models[:offset]:
            yield case, model


def read_log(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=81, help="Сколько новых запусков сделать")
    args = parser.parse_args()
    if not os.environ.get("DISPUTA_API_KEY"):
        parser.error("Нужна переменная DISPUTA_API_KEY")
    import httpx  # импорт до включения таймера
    if args.limit < 1:
        parser.error("Нужен положительный лимит")
    plan = list(schedule())
    previous = read_log(args.out) if args.resume else []
    for row, (case, model) in zip(previous, plan):
        _, messages = prepare(case["question"], case["query"])
        if (row["case"], row["model"], row["request_sha256"]) != (
                case["id"], model, fingerprint(payload(model, messages))):
            parser.error("Изменился эксперимент. Используйте новый файл.")
    # При неизвестном списании резервируем 0,001 USD. Это ограничитель, а не тариф.
    spent = sum(Decimal(r["usd"] or "0.001") for r in previous)
    with args.out.open("a" if args.resume else "x", encoding="utf-8") as log:
        next_start = 0.0
        for case, model in plan[len(previous):len(previous) + args.limit]:
            if spent + Decimal("0.001") > MAX_BUDGET:
                raise SystemExit("Остановлено по лимиту расходов")
            # Квота курса — 60 в минуту. Интервал между независимыми задачами вне таймера.
            time.sleep(max(0, next_start - time.monotonic()))
            next_start = time.monotonic() + 1.1
            row = measure(case, model)
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=log, flush=True)
            print(case["id"], model, row["status"], row["seconds"], row["usd"], flush=True)
            spent += Decimal(row["usd"] or "0.001")
            if row["status"].startswith("http_") or row["status"] in ("timeout", "network", "bad_json"):
                raise SystemExit("Проверьте доступность API до продолжения")


if __name__ == "__main__":
    main()
