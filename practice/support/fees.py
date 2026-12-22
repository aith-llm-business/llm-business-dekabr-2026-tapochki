"""Расчёты на дату симуляции банка. Все денежные величины внутри — в копейках."""
import csv
from datetime import date, timedelta
from pathlib import Path

from .core import Finding, money


def _registry():
    folder = Path(__file__).resolve().parents[1] / "knowledge_base" / "tariffs"
    with next(folder.glob("NET-04 *.csv")).open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        next(rows)
        return [(name, network, date.fromisoformat(start), date.fromisoformat(end) if end else date.max,
                 f"NET-04:{line}") for line, (name, network, start, end, _) in enumerate(rows, 2)]


_NETWORKS = _registry()


def _network(owner, day):
    if owner == "Горизонт":
        return "собственный", "ATM-03:3"
    for bank, network, start, end, ref in _NETWORKS:
        if bank == owner and start <= day <= end:
            return network, ref
    return None, None


def _charge(amount, basis_points):
    """Ставка в сотых долях процента, округление до ближайшей копейки."""
    return (amount * basis_points + 5000) // 10000


def _positive(amount):
    return type(amount) is int and amount > 0


def _clarify(question, refs):
    return Finding(question, refs, decision="clarify")


def _change(setting, field, value, label):
    return {"resource": "changes", "label": label,
            "body": {"target_id": setting["id"], "field": field, "value": value}}


def _posted(scope, kind, start, end):
    return sum(e["amount_minor"] for e in scope.entries(kind)
               if e["status"] == "posted" and start <= date.fromisoformat(e["posted_at"][:10]) <= end)


def _package(scope):
    name = scope.account["package"]
    standard = name == "Standard"
    tariff, threshold = (9_900, 1_000_000) if standard else (199_000, 8_000_000)
    last = scope.now.date().replace(day=1) - timedelta(days=1)
    first = last.replace(day=1)
    purchases = _posted(scope, "purchase", first, last)
    refunds = _posted(scope, "refund", first, last)
    net = purchases - refunds
    salary = standard and scope.account.get("payroll_project") == "Старт" and (
        _posted(scope, "salary", first, last) > 0)
    fee = 0 if salary or net >= threshold else tariff
    reason = f"Порог для бесплатного обслуживания — {money(threshold)}."
    if salary:
        reason += " В ноябре была зарплата по проекту «Старт», поэтому обслуживание бесплатно при любом обороте."
    elif net < threshold:
        reason += f" До порога не хватило {money(threshold - net)}."
    text = (f"Плата за {name} в декабре — {money(fee)}. По дате проводки за ноябрь "
            f"покупки по всем картам составили {money(purchases)}, возвраты — {money(refunds)}, "
            f"итого {money(net)}. {reason}")
    if standard and not salary:
        text += " Зарплатная льгота не применяется."
    refs = ["CARD-01:1" if standard else "CARD-01:2", "CARD-01:3"]
    if standard:
        refs += ["BIZ-02:1", "BIZ-02:2"]
    return Finding(text, refs, dict(package_fee=fee, purchases=purchases, refunds=refunds, net=net))


def _sms(scope, args):
    refs = ["CARD-05:2"]
    rows = [s for s in scope.read("settings") if s["category"] == "sms"
            and s["card_id"] == scope.account["primary_card_id"]]
    if len(rows) != 1:
        return _clarify("Не удалось однозначно определить подписку. Уточните карту для SMS.", refs)
    sms = rows[0]
    included = scope.account["package"] == "Premium"
    fee = 7_900 if sms["enabled"] and not included else 0
    text = f"SMS по основной карте за декабрь — {money(fee)}."
    proposal = None
    if included:
        text += " В Premium SMS входят в пакет."
    if not sms["enabled"]:
        text += " SMS уже отключены, дополнительной экономии нет."
    elif sms["ends_on"]:
        end = date.fromisoformat(sms["ends_on"])
        text += (f" Отключение уже оформлено, подписка действует по {end:%d.%m.%Y} включительно."
                 f" С {end + timedelta(days=1):%d.%m.%Y} экономия — {money(fee)} в месяц.")
    elif args.get("cancel") is True:
        if args.get("only_saving") is True and fee == 0:
            text += " Экономии с января нет, отключение не требуется."
        else:
            end = (scope.now.date().replace(day=28) + timedelta(days=4)).replace(day=1)
            last = end - timedelta(days=1)
            text += (f" При согласовании SMS будут действовать по {last:%d.%m.%Y} включительно."
                     f" С {end:%d.%m.%Y} экономия — {money(fee)} в месяц.")
            proposal = _change(sms, "ends_on", last.isoformat(), "отключения SMS по основной карте")
    return Finding(text, refs, {"sms_fee": fee}, proposal=proposal)


def _phone(scope, args):
    amount, own = args.get("amount"), args.get("own")
    if not _positive(amount) or type(own) is not bool:
        return _clarify("Уточните сумму и кому переводите по телефону — себе или другому человеку?",
                        ["TR-01:1", "TR-01:2"])
    refs = ["TR-01:2" if own else "TR-01:1", "TR-05:2"]
    recipient = "self" if own else "other"
    used = sum(e["amount_minor"] for e in scope.entries("transfer")
               if e["status"] == "executed" and e["at"][:7] == scope.now.strftime("%Y-%m")
               and e["channel"] == "phone" and e["bank"] != "Горизонт" and e["recipient"] == recipient)
    quota = 50_000_000 if own else (3_000_000 if scope.account["package"] == "Standard" else 10_000_000)
    remaining = max(0, quota - used)
    once = 50_000_000 if own else 15_000_000
    title = "себе" if own else "другим людям"
    text = (f"По телефону {title} в другие банки в декабре переведено {money(used)}. "
            f"Из бесплатной квоты {money(quota)} осталось {money(remaining)}.")
    facts = dict(transfer_used=used, transfer_remaining=remaining)
    if amount > once or (own and amount > remaining):
        reason = (f"разовый предел — {money(once)}" if amount > once
                  else "сверх месячной квоты переводы себе недоступны до января")
        return Finding(text + f" Перевести {money(amount)} сейчас нельзя, {reason}.", refs, facts)
    over = max(0, amount - remaining)
    fee = _charge(over, 50)
    text += f" Перевести {money(amount)} можно, комиссия — {money(fee)}."
    if over:
        text += f" Ставка 0,5% применяется только к превышению {money(over)}."
    if own:
        text += f" Остаток квоты после перевода до конца декабря — {money(remaining - amount)}."
    facts.update(transfer_fee=fee, transfer_after=max(0, remaining - amount))
    return Finding(text, refs, facts)


def _cash(scope, args):
    amount, bank = args.get("amount"), args.get("bank")
    refs = ["REG-01:1", "ATM-03:1"]
    if not _positive(amount) or not isinstance(bank, str):
        return _clarify("Уточните сумму снятия и банк, которому принадлежит банкомат.", refs)
    names = {name.casefold(): name for name, *_ in _NETWORKS}
    names.update({"севера": "Север", "горизонта": "Горизонт", "горизонт": "Горизонт",
                  "вектора": "Вектор", "маяка": "Маяк", "северного порта": "Северный порт"})
    owner = names.get(bank.strip(" «»\"").casefold())
    day = scope.now.date()
    network, ref = _network(owner, day)
    if not network:
        return _clarify("Не удалось определить сеть банкомата. Как точно называется банк?", refs)
    refs.append(ref)
    standard = scope.account["package"] == "Standard"
    facts = {}
    if network == "партнёр":
        refs.append("ATM-03:2")
        quota, rate = (5_000_000, 150) if standard else (20_000_000, 100)
        used = 0
        for entry in scope.entries("withdrawal"):
            when = date.fromisoformat(entry["at"][:10])
            if entry["status"] != "posted" or not day.replace(day=1) <= when <= day:
                continue
            kind, source = _network(entry["owner"], when)
            if kind is None:
                return _clarify("Не удалось проверить владельца банкомата прошлой выдачи. Уточните банк.", refs)
            if source not in refs:
                refs.append(source)
            if kind == "партнёр":
                used += entry["amount_minor"]
        remaining = max(0, quota - used)
        move = max(0, amount - remaining)
        fee = _charge(move, rate)
        percent = "1,5%" if standard else "1%"
        detail = (f" В декабре у партнёров выдано {money(used)} из бесплатных {money(quota)}, "
                  f"осталось {money(remaining)}.")
        if move:
            detail += f" Комиссия {percent} начисляется на превышение {money(move)}."
        else:
            detail += " Сумма укладывается в бесплатный лимит."
        facts.update(cash_used=used, cash_remaining=remaining)
    elif network == "собственный":
        move = fee = 0
        detail = " Снятие в собственной сети бесплатно."
    else:
        refs.append("ATM-03:4")
        move, fee = amount, max(20_000, _charge(amount, 200))
        detail = " Банк вне сети, тариф 2% со всей суммы, минимум 200 ₽."
    text = f"При снятии {money(amount)} в банкомате «{owner}» комиссия «Горизонта» — {money(fee)}." + detail
    facts.update(cash_fee=fee, move=move)
    if args.get("counter") is True:
        refs.append("CASH-02:1")
        facts["counter_fee"] = _charge(amount, 70) if standard else 0
        text += f" В кассе «Горизонта» за ту же сумму — {money(facts['counter_fee'])}."
    return Finding(text, refs, facts)


def _limit(scope, args):
    refs = ["APP-01:1", "APP-01:2", "CARD-04:1", "OPS-06:1"]
    rows = [s for s in scope.read("settings") if s["category"] == "purchase" and s["period"] == "day"]
    if len(rows) != 1:
        return _clarify("Не удалось однозначно определить дневной лимит покупок. Уточните счёт.", refs)
    setting = rows[0]
    today = scope.now.date()
    spent = _posted(scope, "purchase", today, today)
    current = setting["limit_minor"]
    available = max(0, current - spent)
    text = (f"Сегодня проведено покупок по всем картам на {money(spent)}. "
            f"Дневной лимит — {money(current)}, доступно {money(available)}.")
    facts = dict(spent=spent, current_limit=current, available=available)
    purchase, target, cap = args.get("purchase"), args.get("set_limit"), args.get("cap")
    if any(v is not None and not _positive(v) for v in (purchase, target, cap)):
        return Finding(text + " Уточните положительные суммы для расчёта.", refs, facts, "clarify")
    if purchase is not None:
        gap = max(0, purchase - available)
        facts["gap"] = gap
        if gap:
            text += f" На покупку {money(purchase)} не хватает {money(gap)}."
        else:
            text += f" На покупку {money(purchase)} хватает, дефицит — 0 ₽. Повышать лимит не нужно."
            return Finding(text, refs, facts)
        if args.get("increase") is True:
            target = current + gap
    elif target is None and args.get("increase") is True:
        return Finding(text + " Какую сумму нужно установить?", refs, facts, "clarify")
    if target is None:
        return Finding(text, refs, facts)
    if target == current:
        return Finding(text + " Такой лимит уже установлен.", refs, facts)
    facts["new_limit"] = target
    if cap is not None and target > cap:
        return Finding(text + f" Требуется {money(target)}, это выше указанного предела {money(cap)}. "
                       f"Согласны увеличить лимит до {money(target)}?", refs, facts, "clarify")
    after = max(0, target - spent)
    facts["after"] = after
    text += f" После согласования лимита {money(target)} на сегодня останется {money(after)}."
    if spent > target:
        text += f" Уже потрачено на {money(spent - target)} больше нового лимита. Проведённые покупки не отменяются."
    proposal = _change(setting, "limit_minor", target, f"изменения дневного лимита покупок до {money(target)}")
    return Finding(text, refs, facts, proposal=proposal)


def execute(scope, task: str, args: dict) -> Finding:
    if scope.account.get("package") not in {"Standard", "Premium"}:
        return _clarify("Уточните пакет обслуживания для расчёта.", ["REG-01:4"])
    if task == "package":
        return _package(scope)
    handlers = {"sms": _sms, "phone": _phone, "cash": _cash, "limit": _limit}
    if task not in handlers:
        raise ValueError("Недоступная задача специалиста по тарифам")
    return handlers[task](scope, args)
