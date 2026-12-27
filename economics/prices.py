"""Цены в USD за миллион токенов. Промежуточные расчёты без округления до центов."""
from decimal import Decimal as D

# Вход, выход, чтение кэша. Если цена чтения неизвестна, не имитируем её.
PRICES = {
    "amazon/nova-micro-v1": ("0.035", "0.14", None),
    "amazon/nova-lite-v1": ("0.06", "0.24", None),
    "openai/gpt-oss-20b": ("0.017", "0.085", "0.0085"),
}


def token_price(model, incoming, outgoing, cached):
    if incoming is None or outgoing is None:
        return None
    if not 0 <= cached <= incoming or outgoing < 0:
        raise ValueError("Невозможные счётчики токенов")
    pin, pout, read = PRICES[model]
    if cached and read is None:
        return None
    return ((incoming - cached) * D(pin) + outgoing * D(pout) + cached * D(read or 0)) / 1_000_000


def cost(model, call):
    if call["billed_usd"] is not None:
        return D(call["billed_usd"])
    return token_price(model, call["input"], call["output"], call["cached"])


def totals(model, calls):
    def complete_sum(values):
        return None if None in values else sum(values)

    tin = complete_sum([c["input"] for c in calls])
    tout = complete_sum([c["output"] for c in calls])
    price = complete_sum([cost(model, c) for c in calls])
    return {"call_count": len(calls), "input": tin, "output": tout,
            "total": complete_sum([tin, tout]), "usd": str(price) if price is not None else None}
