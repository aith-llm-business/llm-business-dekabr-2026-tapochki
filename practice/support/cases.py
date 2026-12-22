"""Проверка операций и карт. Специалист может предложить черновик, но не отправить его."""
from datetime import date, datetime, timedelta

from .core import Finding, money


def _existing(scope, *ids):
    """Отклонённый черновик не регистрирует обращение. Достаточно пересечения операций."""
    for row in scope.read("requests"):
        if (row["resource"] == "cases" and row["status"] in {"approved", "pending"}
                and set(ids).intersection(row["body"]["entry_ids"])):
            return row
    return None


def _tracking(row):
    if row["status"] == "pending":
        return f"Черновик {row['id']} уже ожидает согласования сотрудника. Дублировать его не нужно."
    registered = date.fromisoformat(row["registered"])
    return (f"Обращение {row['case_id']} уже зарегистрировано {registered:%d.%m.%Y}. "
            "Дождитесь ответа по нему, повторная заявка не нужна.")


def _change(target, value, label):
    return {"resource": "changes", "body": {"target_id": target, "field": "status", "value": value},
            "label": label}


def _case(queue, reason, ids, label, **extra):
    return {"resource": "cases", "body": dict(queue=queue, reason=reason, entry_ids=ids, **extra),
            "label": label}


def _plastic(scope, args):
    sources = ["CARD-02:1", "CARD-02:2"]
    package = scope.account["package"]
    fee = {"Standard": 35000, "Premium": 0}.get(package)
    facts = {} if fee is None else {"reissue_fee": fee}
    price = (f"Перевыпуск при утрате {package} стоит {money(fee)}." if fee
             else f"Перевыпуск при утрате {package} бесплатный." if fee == 0
             else "Стоимость перевыпуска нужно уточнить у специалиста.")
    cards = [c for c in scope.read("cards") if c["type"] == "plastic"]
    if not cards:
        return Finding("Пластиковых карт на счёте не вижу. Уточните счёт. " + price,
                       sources, facts, "clarify")
    last4 = args.get("last4")
    matches = [c for c in cards if last4 is None or c["last4"] == last4]
    if len(matches) != 1:
        sources.append("REG-01:4")
        endings = ", ".join("••" + c["last4"] for c in cards)
        status = " Обе карты активны." if len(cards) == 2 and all(c["status"] == "active" for c in cards) else ""
        return Finding(f"На счёте есть пластиковые карты с окончаниями {endings}.{status} "
                       f"Уточните последние четыре цифры пропавшей карты. {price}",
                       sources, facts, "clarify")
    card = matches[0]
    name = f"карты ••{card['last4']}"
    proposal = None
    if card["status"] == "blocked":
        text = f"Пластиковая карта ••{card['last4']} уже заблокирована."
        if any(c["type"] == "virtual" and c["status"] == "active" for c in scope.read("cards")):
            text += " Виртуальная карта остаётся активной."
    elif card["status"] == "active":
        text = (f"Пластиковая карта ••{card['last4']} активна. При утрате сразу заблокируйте "
                "её в приложении, если блокировка ещё не подтверждена.")
        if args["block"]:
            proposal = _change(card["id"], "blocked", f"блокировки {name}")
    else:
        return Finding(f"Статус {name} требует проверки у сотрудника. {price}", sources, facts, "clarify")
    return Finding(f"{text} {price} В приложении откройте заблокированную карту, выберите "
                   "«Перевыпустить» и способ получения. Номер счёта сохранится.",
                   sources, facts, proposal=proposal)


def _transfer(scope, args):
    rows = scope.entries("transfer")
    if not rows:
        return Finding("Перевод не найден. Уточните дату и сумму.", ["REG-01:4"], {}, "clarify")
    tx = rows[0]
    key, amount, status = tx["id"], tx["amount_minor"], tx["status"]
    facts = {"transfer_amount": amount, "transfer_status": status}
    prefix = f"Перевод {key} на {money(amount)}"
    if status == "scheduled":
        when = datetime.fromisoformat(tx["scheduled_for"])
        change = _change(key, "cancelled", f"отмены перевода {key}") if args["cancel"] else None
        return Finding(f"{prefix} запланирован на {when:%d.%m.%Y в %H:%M} МСК. До начала обработки "
                       "его можно отменить в разделе «Предстоящие».", ["TR-03:1"], facts, proposal=change)
    if status == "cancelled":
        return Finding(f"{prefix} уже отменён.", ["TR-03:1"], facts)
    if status == "processing":
        sources = ["TR-03:1", "TR-04:1"]
        sent = datetime.fromisoformat(tx["at"])
        until = sent + timedelta(hours=24)
        facts["overdue"] = scope.now > until
        text = (f"{prefix} в обработке с {sent:%d.%m.%Y %H:%M} МСК. Отменить его уже нельзя. "
                "Повторно не отправляйте.")
        if scope.now <= until:
            return Finding(f"{text} Дождитесь ответа банка получателя до {until:%d.%m.%Y %H:%M} МСК. "
                           "Если спустя сутки статус не изменится, понадобится проверка отдела переводов.",
                           sources, facts, "wait")
        text += " Прошло больше суток, в отдел переводов нужно передать номер операции для проверки."
        reason, requested = "delay", args["delay"]
        label = f"запроса на проверку перевода {key}"
    elif status == "executed":
        sources = ["TR-03:2", "APP-02:1"]
        text = f"{prefix} исполнен. Односторонняя отмена недоступна."
        if args["receipt"] or not args["recall"]:
            sources.append("APP-02:1")
            return Finding(f"{text} В ленте откройте исполненный перевод и выберите «Сохранить чек».",
                           sources, facts)
        text += " Для возврата нужно согласие получателя. Возврат не гарантирован."
        reason, requested = "recall", True
        label = f"обращения о возврате перевода {key}"
    else:
        return Finding(f"{prefix} требует проверки статуса. Уточните данные операции.",
                       ["REG-01:4"], facts, "clarify")
    existing = _existing(scope, key)
    if existing:
        return Finding(f"{text} {_tracking(existing)}", sources, facts, "wait")
    proposal = _case("transfers", reason, [key], label) if requested else None
    return Finding(text, sources, facts, proposal=proposal)


def _duplicate(scope, args):
    sources = ["OPS-05:1", "OPS-05:2"]
    purchases = scope.entries("purchase")
    order = next((p["order_id"] for p in purchases if p.get("order_id")), None)
    rows = [p for p in purchases if order and p.get("order_id") == order]
    if len(rows) != 2 or rows[0]["amount_minor"] != rows[1]["amount_minor"]:
        return Finding("Не нашёл пару одинаковых сумм в последнем заказе. Уточните заказ и сумму.",
                       sources, {}, "clarify")
    posted = sum(p["amount_minor"] for p in rows if p["status"] == "posted")
    facts = {"order_posted": posted}
    text = (f"В заказе {order} две операции по {money(rows[0]['amount_minor'])}. "
            f"Окончательно списано {money(posted)}.")
    if any(p["status"] == "held" for p in rows):
        return Finding(f"{text} Есть временная блокировка. Двойное списание не подтверждено. "
                       "Дождитесь обработки блокировки, пока спор не нужен.", sources, facts, "wait")
    if not all(p["status"] == "posted" for p in rows):
        return Finding(f"{text} Уточните статусы операций у сотрудника.", sources, facts, "clarify")
    ids = [p["id"] for p in rows]
    text += " Обе суммы проведены. Причину должен проверить специалист по спорам."
    existing = _existing(scope, *ids)
    if existing:
        return Finding(f"{text} {_tracking(existing)}", sources, facts, "wait")
    proof = rows[0].get("proof_id")
    if not proof or proof != rows[1].get("proof_id"):
        return Finding(f"{text} Для спора пришлите подтверждение единственной покупки, например чек.",
                       sources, facts, "clarify")
    proposal = (_case("disputes", "duplicate", ids, f"обращения по заказу {order}", proof_id=proof)
                if args["dispute"] else None)
    return Finding(f"{text} Есть подтверждение единственной покупки {proof}.",
                   sources, facts, proposal=proposal)


def _deadline(start, days):
    # OPS-07. Считаем с первого рабочего дня после регистрации.
    while days:
        start += timedelta(days=1)
        if start.weekday() < 5:
            days -= 1
    return start


def _atm(scope, args):
    sources = ["OPS-04:1", "OPS-04:2", "OPS-07:1", "OPS-07:2"]
    rows = scope.entries("withdrawal")
    if not rows:
        return Finding("Снятие не найдено. Уточните дату и сумму.", sources, {}, "clarify")
    tx = rows[0]
    key, amount = tx["id"], tx.get("amount_minor")
    facts = {"atm_amount": amount} if amount else {}
    if tx["status"] != "debited":
        return Finding("У последней операции нет отметки о списании без подтверждённой выдачи. "
                       "Уточните дату и сумму снятия.", sources, facts, "clarify")
    if not amount or not tx.get("at") or not tx.get("owner"):
        return Finding("Уточните сумму, дату, время и банк, которому принадлежит банкомат.",
                       sources, facts, "clarify")
    when = datetime.fromisoformat(tx["at"])
    owner = tx["owner"]
    device = f" № {tx['device']}" if tx.get("device") else ""
    address = f" ({tx['address']})" if tx.get("address") else ""
    text = (f"По операции {key} от {when:%d.%m.%Y %H:%M} МСК списано {money(amount)}. "
            f"Банкомат «{owner}»{device}{address} не подтвердил выдачу.")
    existing = _existing(scope, key)
    registered = existing and existing["status"] == "approved"
    start = date.fromisoformat(existing["registered"]) if registered else scope.now.date()
    days = 3 if owner == "Горизонт" else 7
    due = _deadline(start, days)
    facts["due_day"] = due.day
    term = "3 рабочих дня" if days == 3 else "7 рабочих дней"
    condition = "Первый ответ" if registered else "При регистрации сегодня первый ответ"
    timing = (f"{condition} ожидается до {due:%d.%m.%Y} включительно ({term} после регистрации). "
              "Срок возврата денег сообщат отдельно после сверки.")
    if existing:
        return Finding(f"{text} {_tracking(existing)} {timing}", sources, facts, "wait")
    text += " Открытого обращения нет."
    if not tx.get("address"):
        return Finding(f"{text} Для регистрации уточните адрес банкомата и по возможности его номер "
                       f"на чеке. {timing}", sources, facts, "clarify")
    proposal = (_case("atm", "no_cash", [key], f"заявки на сверку банкомата по операции {key}")
                if args["file"] else None)
    return Finding(f"{text} Нужна сверка банкомата. {timing}", sources, facts, proposal=proposal)


def execute(scope, task: str, args: dict) -> Finding:
    handlers = {"plastic": _plastic, "transfer": _transfer, "duplicate": _duplicate, "atm": _atm}
    return handlers[task](scope, args)
