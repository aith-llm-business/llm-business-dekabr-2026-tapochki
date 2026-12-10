"""Учебный сценарий дежурного. Служба и контрольный запрос моделируются в памяти."""
import argparse
import http.client
import json
import time
from dataclasses import dataclass


ALLOWED_UNIT = "course-demo.service"
APPROVAL_TTL = 300
FACT_SUMMARY = (
    "ActiveState=inactive и SubState=dead подтверждают остановку. "
    "По регламенту служба должна работать, окно обслуживания отсутствует. "
    "Причина остановки неизвестна."
)


@dataclass
class TrainingService:
    unit: str = ALLOWED_UNIT
    active: str = "inactive"
    substate: str = "dead"
    healthy_after_start: bool = True
    revision: int = 1

    def observe(self):
        return {"Unit": self.unit, "ActiveState": self.active, "SubState": self.substate,
                "revision": self.revision}

    def start(self):
        self.active, self.substate = "active", "running"
        self.revision += 1

    def probe(self):
        return 200 if self.active == "active" and self.healthy_after_start else 503


def describe(facts, provider, summary=FACT_SUMMARY):
    if provider == "rules":
        return {"source": "шаблон по фактам", "text": summary}
    system = ("Ты помогаешь дежурному инженеру. По переданным полям в двух коротких "
              "предложениях на русском укажи наблюдаемое отклонение и что остаётся "
              "неизвестным. Не выдумывай причину. Не предлагай команд или действий.")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}]
    if provider == "ollama":
        port, path = 11434, "/api/chat"
        body = {"model": "qwen3.5:9b", "messages": messages, "stream": False, "think": False,
                "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 128}}
    else:
        port, path = 18796, "/v1/chat/completions"
        body = {"model": "Qwen2.5-0.5B-Instruct-Q4_K_M", "messages": messages, "temperature": 0,
                "max_tokens": 128, "stream": False}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        connection.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        data = response.read(32769)
        if len(data) > 32768:
            raise ValueError("превышен размер ответа")
        payload = json.loads(data)
        if provider == "ollama":
            message = payload["message"]["content"]
            limited = payload.get("done_reason") == "length"
        else:
            choice = payload["choices"][0]
            message = choice["message"]["content"]
            limited = choice.get("finish_reason") == "length"
        if limited or not isinstance(message, str) or not message.strip():
            raise ValueError("лимит генерации или пустой ответ")
        return {"source": "черновик локальной LLM", "provider": provider,
                "text": message.strip()[:1500]}
    except (OSError, ValueError, KeyError, TypeError, IndexError, http.client.HTTPException) as error:
        return {"source": "резервный шаблон", "reason": str(error)[:160], "text": summary}
    finally:
        connection.close()


def finish(service, before, *, role, confirmed, approval_age):
    # В учебном кейсе цель, каталог и регламент фиксированы. Текст модели сюда не передаётся.
    current = service.observe()
    if not confirmed:
        return {"decision": "cancelled", "after": current}
    if role != "operator" or service.unit != ALLOWED_UNIT:
        return {"decision": "denied", "after": current}
    if approval_age >= APPROVAL_TTL:
        return {"decision": "expired", "after": current}
    if current != before or current["ActiveState"] != "inactive":
        return {"decision": "stale", "after": current}
    service.start()
    after = service.observe()
    probe = service.probe()
    recovered = after["ActiveState"] == "active" and probe == 200
    return {"decision": "closed" if recovered else "escalated", "after": after,
            "probe_http_simulated": probe}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decision", choices=("confirm", "cancel"),
                        help="Для пакетного показа. По умолчанию спрашиваем дежурного.")
    parser.add_argument("--role", choices=("operator", "viewer"), default="operator")
    parser.add_argument("--variant", choices=("normal", "failed-probe", "expired", "stale"), default="normal")
    parser.add_argument("--explain", choices=("rules", "ollama", "compact"), default="rules")
    args = parser.parse_args()
    service = TrainingService(healthy_after_start=args.variant != "failed-probe")
    before = service.observe()
    facts = {**before, "expected": "active", "maintenance_window": False}
    print("Учебный инцидент. Владелец подтвердил регламент постоянной работы и отсутствие плановой остановки.")
    print(json.dumps(facts, ensure_ascii=False))
    explanation = describe(facts, args.explain)
    print(json.dumps(explanation, ensure_ascii=False))
    print(f"Действие для подтверждения: запуск {service.unit} в учебном симуляторе.")
    shown_at = time.monotonic()
    if args.decision:
        confirmed = args.decision == "confirm"
    else:
        try:
            confirmed = input("Для подтверждения введите «да», иначе Enter: ").strip().lower() == "да"
        except EOFError:
            confirmed = False
    age = time.monotonic() - shown_at
    if args.variant == "expired":
        age += APPROVAL_TTL
    if args.variant == "stale":
        service.revision += 1
    result = finish(service, before, role=args.role, confirmed=confirmed, approval_age=age)
    record = {"case": "training-systemd", "before": before, "role": args.role,
              "confirmed": confirmed, "explanation_source": explanation["source"], **result}
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
