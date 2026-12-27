"""Пересчёт по детализации запусков. Внешние запросы не нужны."""
import json
from decimal import Decimal as D
from math import floor
from pathlib import Path
from statistics import mean

from context.evaluate import signature
from .pipeline import card_for, MODELS, OPEN, prepare
from .prices import totals
from .run import fingerprint, payload, schedule

ROOT = Path(__file__).parent
PLAN = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
LOAD = sum(PLAN["monthly_tasks"].values())
FIELDS = {"seconds": "Время, с", "input": "Входные токены", "output": "Выходные токены",
          "total": "Всего токенов"}


def validate(rows):
    """Проверяем каждую пару модели и примера до расчётов, включая отвергнутые ответы."""
    for row, (case, model) in zip(rows, schedule(), strict=True):
        facts, messages = prepare(case["question"], case["query"])
        calls = row["calls"]
        if (row["case"] != case["id"] or row["model"] != model or not calls
                or row["retrieved"] != signature(facts)
                or row["request_sha256"] != fingerprint(payload(model, messages))):
            raise ValueError(f"{case['id']} • {model} — изменились входы или состав набора")
        for c in calls:
            if c["reported_total"] is not None and c["reported_total"] != c["input"] + c["output"]:
                raise ValueError("Разошлись счётчики API")
            if c["seconds"] < 0 or c["seconds"] > row["seconds"]:
                raise ValueError("Проверьте длительность вызова")
        if any(row[k] != v for k, v in totals(model, calls).items()):
            raise ValueError("Итоги не совпадают с детализацией")
        last = calls[-1]
        status = card_for(facts, last["text"], last["finish"])["status"]
        if signature(facts) != case["expected"]:
            status = "retrieval"
        if row.get("objection"):
            if status != "ok" or row.get("reviewed_sha256") != fingerprint(last["text"]):
                raise ValueError("Замечание не относится к данному ответу")
            status = "review"
        if row["status"] != status or row["solved"] is not (status == "ok"):
            raise ValueError(f"{case['id']} • {model} — проверьте исход")


def quantiles(values):
    """Линейная интерполяция по индексу p*(n-1), аналог PERCENTILE.INC."""
    ordered = sorted(x for x in values if x is not None)
    if not ordered:
        return [None] * 3

    def at(p):
        i, rest = divmod((len(ordered) - 1) * p, 100)
        return ordered[i] + rest / 100 * (ordered[i + 1] - ordered[i]) if rest else ordered[i]
    return [at(p) for p in (50, 90, 95)]


def summarize(rows, load=LOAD):
    done = sum(row["solved"] for row in rows)
    known = sum((D(row["usd"]) for row in rows if row["usd"] is not None), D(0))
    gaps = sum(row["usd"] is None for row in rows)
    rate = known / done if done and not gaps else None
    budget = load * rate + D(str(PLAN["api_fixed_usd"])) if rate is not None else None
    return dict(n=len(rows), done=done, known=known, gaps=gaps, rate=rate, budget=budget,
                full=budget / load if load and budget is not None else None,
                quantiles={k: quantiles(r[k] for r in rows) for k in FIELDS},
                missing={k: sum(r[k] is None for r in rows) for k in FIELDS})


def hardware(rows, p=PLAN):
    """Экстраполяция фактических длин и частоты неудач на один прогретый поток."""
    done = sum(r["solved"] for r in rows)
    calls = [c for r in rows for c in r["calls"]]
    if not done or any(c[k] is None for c in calls for k in ("input", "output")):
        return None
    seconds = [c["input"] / p["input_per_s"] + c["output"] / p["output_per_s"]
               + p["overhead_per_call_s"] for c in calls]
    per_solution = sum(seconds) / done
    hours = p["days"] * 24
    effective = hours * p["availability"] / p["peak_factor"]
    capacity = floor(effective * 3600 / per_solution)
    base_power = p["idle_w"] / 1000 * hours * p["electricity_usd_per_kwh"]
    fixed = (p["purchase_usd"] / p["months"] + p["placement_month_usd"]
             + p["support_month_usd"] + base_power)
    marginal = ((p["busy_w"] - p["idle_w"]) / 1000
                * per_solution / 3600 * p["electricity_usd_per_kwh"])
    return dict(calls=len(calls), per_call=mean(seconds), per_solution=per_solution,
                hours=hours, effective=effective, capacity=capacity, base_power=base_power,
                fixed=fixed, marginal=marginal, max_context=max(c["input"] + c["output"] for c in calls),
                mean_input=mean(c["input"] for c in calls), mean_output=mean(c["output"] for c in calls))


def intersection(rate, hw):
    if rate is None or hw is None or float(rate) <= hw["marginal"]:
        return None
    return (hw["fixed"] - PLAN["api_fixed_usd"]) / (float(rate) - hw["marginal"])


def calculate(rows):
    validate(rows)
    groups = {m: [r for r in rows if r["model"] == m] for m in MODELS}
    return {m: summarize(g) for m, g in groups.items()}, hardware(groups[OPEN])
