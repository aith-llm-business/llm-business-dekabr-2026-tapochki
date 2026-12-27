"""Цены в USD за миллион токенов. Промежуточные расчёты без округления до центов."""
from decimal import Decimal as D

# Вход, выход, чтение кэша. Если цена чтения неизвестна, не имитируем её.
PRICES = {
    ("amazon/nova-micro-v1", "Amazon Bedrock"): ("0.035", "0.14", None),
    ("amazon/nova-lite-v1", "Amazon Bedrock"): ("0.06", "0.24", None),
    ("openai/gpt-oss-20b", "Groq"): ("0.17", "0.36", "0.09"),
    ("openai/gpt-oss-20b", "CoreWeave"): ("0.03", "0.13", "0.03"),
    ("openai/gpt-oss-20b", "Amazon Bedrock"): ("0.07", "0.30", None),
}


def token_price(model, incoming, outgoing, cached, provider=None):
    if incoming is None or outgoing is None:
        return None
    if not 0 <= cached <= incoming or outgoing < 0:
        raise ValueError("Невозможные счётчики токенов")
    if provider is None and model.startswith("amazon/nova-"):
        provider = "Amazon Bedrock"
    if (model, provider) not in PRICES:
        return None
    pin, pout, read = PRICES[model, provider]
    if cached and read is None:
        return None
    return ((incoming - cached) * D(pin) + outgoing * D(pout) + cached * D(read or 0)) / 1_000_000


def cost(model, call):
    if call["billed_usd"] is not None:
        return D(call["billed_usd"])
    return token_price(model, call["input"], call["output"], call["cached"], call.get("provider"))


def totals(model, calls):
    def complete_sum(values):
        return None if None in values else sum(values)

    tin = complete_sum([c["input"] for c in calls])
    tout = complete_sum([c["output"] for c in calls])
    price = complete_sum([cost(model, c) for c in calls])
    return {"call_count": len(calls), "input": tin, "output": tout,
            "total": complete_sum([tin, tout]), "usd": str(price) if price is not None else None}
