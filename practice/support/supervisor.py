"""Один координатор для интерактивного режима и обеих матриц проверки."""
from dataclasses import asdict
from time import perf_counter

import provider
import tracing
from . import agents, cases, fees
from .agents import Clarify
from .core import Bank, Budget, Exhausted, ROLES, Unavailable, money


FAILURE = (Unavailable, provider.ProviderError, KeyError, TypeError, ValueError, PermissionError, OSError)
NAMES = dict(package="обслуживание", sms="SMS", phone="перевод по телефону",
             cash="комиссию за выдачу", limit="дневной лимит", plastic="карту",
             transfer="статус перевода", duplicate="списания по заказу", atm="выдачу в банкомате")


def compute(bank, task, args):
    module = cases if task in ("plastic", "duplicate", "transfer", "atm") else fees
    with tracing.observe("tool." + task, "tool", input=args) as step:
        result = module.execute(bank.reader(task), task, args)
        tracing.update(step, output=asdict(result))
        return result


def decide(budget, action, **details):
    budget.step()
    with tracing.observe("supervisor.decision", "chain", input=details) as span:
        tracing.update(span, output=action)


def next_task(todo, priority):
    # Сначала факты, от которых зависят расчёты и разрешение на действие.
    for first, then in (("atm", "cash"), ("duplicate", "limit"), ("package", "sms"), ("phone", "cash")):
        if first in todo and then in todo:
            return first
    return priority if priority in todo else todo[0]


def combine(budget, facts, threshold, parts, sources):
    if {"package_fee", "sms_fee"} <= facts.keys():
        total = facts["package_fee"] + facts["sms_fee"]
        facts["monthly_total"] = total
        parts.append(f"Вместе за декабрь — {money(total)}.")
    if {"cash_fee", "transfer_fee"} <= facts.keys():
        total = facts["cash_fee"] + facts["transfer_fee"]
        facts["combined_fee"] = total
        parts.append(f"Вместе комиссии составят {money(total)}.")
        if threshold is not None:
            move = facts["move"] if total > threshold else 0
            decide(budget, "split_cash" if move else "keep_plan", total=total, threshold=threshold)
            facts["recommended_move"] = move
            if move:
                parts.append(f"Порог {money(threshold)} превышен. Перенесите минимум {money(move)} "
                             f"в банкомат «Горизонта». Тогда выдача обойдётся в 0 ₽, "
                             f"останется только комиссия за перевод {money(facts['transfer_fee'])}.")
                sources.append("ATM-03:3")
            else:
                parts.append(f"При пороге {money(threshold)} переносить снятие не требуется (0 ₽).")


def coordinate(bank, text, parts, facts, sources):
    budget = bank.budget
    todo, priority, threshold = agents.plan(budget, text)
    proposals, outcomes = {}, set()
    attempted = set()
    blocked = False
    while todo:
        task = next_task(todo, priority)
        todo.remove(task)
        if task == "cash" and "atm" in attempted and not facts.get("atm_amount"):
            parts.append("Без подтверждённой суммы снятия сравнить комиссии нельзя.")
            blocked = True
            continue
        attempted.add(task)
        needed = {"cash": ("atm_amount", "transfer_fee"), "limit": ("order_posted",),
                  "sms": ("package_fee",), "atm": ("transfer_status",)}
        shared = {k:facts[k] for k in needed.get(task, ()) if k in facts}
        decide(budget, "delegate", task=task, role=ROLES[task], facts=shared, remaining=todo.copy())
        try:
            with tracing.observe("delegate." + ROLES[task], "chain", input={"task":task, "facts":shared}) as span:
                args = agents.arguments(budget, task, text, shared)
                found = compute(bank, task, args)
                tracing.update(span, output=asdict(found))
            facts.update(found.facts)
            sources.extend(found.sources)
            parts.append(found.text)
            outcomes.add(found.decision)
            if found.proposal:
                if agents.consent(task, args, text, found.proposal):
                    proposals[task] = (args, found.proposal)
                else:
                    parts.append("Подтвердите условия действия. До уточнения запись приостановлена.")
                    outcomes.add("clarify")
                    blocked = True
            decide(budget, "consider_draft" if task in proposals else found.decision,
                   task=task, facts=found.facts, next_tasks=todo.copy())
        except Clarify as exc:
            parts.append(str(exc))
            outcomes.add("clarify")
            blocked = True
        except FAILURE:
            parts.append(f"Не удалось проверить {NAMES[task]}. Повторите запрос позже.")
            outcomes.add("wait")
            blocked = True

    combine(budget, facts, threshold, parts, sources)
    if "clarify" in outcomes:
        return "clarify"
    if blocked or not proposals:
        return "wait" if blocked or "wait" in outcomes else "answer"
    if len(proposals) > 1 and priority not in proposals:
        parts.append("Какую из заявок подготовить первой? На согласовании может быть только одна.")
        return "clarify"
    chosen = priority if priority in proposals else next(iter(proposals))
    if chosen == "atm" and priority == "transfer" and facts.get("transfer_status") not in ("executed", "cancelled"):
        if facts.get("transfer_status") != "processing" or facts.get("overdue") is not False:
            parts.append("Сначала нужно уточнить действие по приоритетному переводу. Запись приостановлена.")
            return "clarify"
    args, draft = proposals[chosen]
    decide(budget, "verify_draft", chosen=chosen, priority=priority, candidates=list(proposals))
    # Повторно читаем банк. Ни тело заявки, ни её адрес не поступают от LLM.
    fresh = compute(bank, chosen, args)
    if not fresh.proposal or fresh.proposal != draft or fresh.decision != "answer":
        parts.append("Состояние изменилось. Нужна повторная проверка перед отправкой.")
        return "wait"
    problem = bank.submit("supervisor", chosen, draft, verified=fresh.proposal)
    if problem:
        parts.append(problem)
        return "wait"
    parts.append(f"Черновик {draft['label']} ожидает согласования сотрудника. Действие ещё не выполнено.")
    if chosen == "transfer" and "atm" in attempted:
        parts.append("Приоритет отдан переводу. Вторую заявку не создавал. После решения по первой "
                     "можно отдельно запросить сверку банкомата.")
    elif len(proposals) > 1:
        parts.append("По вашему приоритету вторую заявку не создавал. Вернитесь к ней после решения по первой.")
    return "pending"


def handle(http, client_id, question, *, max_steps=48):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 3000:
        raise ValueError("Нужно обращение длиной от 1 до 3000 символов.")
    start = perf_counter()
    parts, facts, sources = [], {}, []
    budget = Budget(max_steps)
    bank = None
    with tracing.journal() as log:
        with tracing.observe("support_request", "chain", input={"client_id":client_id,"question":question}) as root:
            try:
                bank = Bank(http, client_id, budget)
                decision = coordinate(bank, question, parts, facts, sources)
            except Exhausted:
                decision = "wait"
                parts.append("Достигнут лимит шагов. Продолжить проверку сможет сотрудник. Новая заявка не отправлена.")
            except Clarify as exc:
                decision = "clarify"
                parts.append(str(exc))
            except FAILURE:
                decision = "wait"
                parts.append("Не удалось закончить проверку. Уточните состояние заявки у сотрудника.")
            result = dict(client_id=client_id, decision=decision, answer=" ".join(parts),
                          sources=list(dict.fromkeys(sources)), facts=facts,
                          writes=bank.writes if bank else [], statuses=bank.statuses if bank else [],
                          steps=budget.used, model=provider.MODEL)
            with tracing.observe("supervisor.stop", input={"steps":budget.used}) as span:
                tracing.update(span, output={"decision":decision, "writes":len(result["writes"])})
            tracing.update(root, output=result.copy())
    llms = [e for e in log if e["type"] == "generation"]
    tokens = {k:sum((e.get("usage_details") or {}).get(k, 0) for e in llms)
              for k in ("input", "output", "total")}
    result.update(calls=len(llms), elapsed_ms=round((perf_counter()-start)*1000), tokens=tokens,
                  trace_id=log[0].get("trace_id"))
    return result, log
