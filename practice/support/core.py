"""Граница полномочий между координатором, специалистами и учебным банком."""
from dataclasses import dataclass, field
from datetime import datetime
import re

import httpx
import tracing


class Unavailable(Exception):
    """Факт не прошёл проверку или недоступен."""


class Exhausted(Exception):
    pass


@dataclass
class Budget:
    left: int
    used: int = 0

    def step(self):
        if self.left <= 0:
            raise Exhausted
        self.left -= 1
        self.used += 1


@dataclass
class Finding:
    text: str
    sources: list[str]
    facts: dict = field(default_factory=dict)
    decision: str = "answer"
    proposal: dict | None = None


def money(minor: int) -> str:
    whole, part = divmod(abs(minor), 100)
    number = f"{whole:,}".replace(",", " ") + (f",{part:02d}" if part else "")
    return ("−" if minor < 0 else "") + number + " ₽"


# Роль выбирает приложение по типу поручения. Модель не задаёт путь и клиента.
ACCESS = {
    "rates": {"entries": {"purchase", "refund", "salary", "withdrawal"}, "read": set()},
    "cards": {"entries": {"purchase"}, "read": {"cards", "settings"}},
    "claims": {"entries": {"purchase", "withdrawal"}, "read": {"requests"}},
    "transfers": {"entries": {"transfer"}, "read": {"requests"}},
}
ROLES = {"package": "rates", "phone": "transfers", "cash": "rates",
         "sms": "cards", "limit": "cards", "plastic": "cards",
         "duplicate": "claims", "atm": "claims", "transfer": "transfers"}


class Reader:
    """Возможности специалиста ограничены двумя инструментами чтения."""
    def __init__(self, bank, role):
        self.account = bank.account.copy()
        self.now = bank.now
        self._role = role
        self._get = bank.get

    def read(self, resource):
        if resource not in ACCESS[self._role]["read"]:
            raise PermissionError(resource)
        result = self._get(resource)
        if not isinstance(result, list):
            raise Unavailable
        return result

    def entries(self, kind):
        if kind not in ACCESS[self._role]["entries"]:
            raise PermissionError(kind)
        rows, offset = [], 0
        while offset is not None:
            page = self._get("entries", kind=kind, offset=offset, limit=10)
            current = page["items"]
            if not isinstance(current, list) or any(row["type"] != kind for row in current):
                raise Unavailable
            rows.extend(current)
            nxt = page["next_offset"]
            if nxt is not None and (not current or type(nxt) is not int or nxt != len(rows)):
                raise Unavailable
            offset = nxt
        if len({r["id"] for r in rows}) != len(rows):
            raise Unavailable
        return rows


class Bank:
    """На одно обращение клиент фиксируется до первого вызова модели."""
    def __init__(self, http, client_id, budget):
        if not isinstance(client_id, str) or not re.fullmatch(r"C[1-9]\d{0,7}", client_id):
            raise ValueError("Некорректный идентификатор клиента.")
        self._http = http
        self.budget = budget
        self.writes, self.statuses = [], []
        self._path = f"/clients/{client_id}/accounts"
        response = self.get("")
        if response["client_id"] != client_id or len(response["items"]) != 1:
            raise Unavailable
        self.account = response["items"][0]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", self.account["id"]):
            raise Unavailable
        self._path += "/" + self.account["id"]
        self.now = datetime.fromisoformat(response["now_msk"])

    def get(self, resource, **params):
        if resource not in ("", "cards", "settings", "requests", "entries"):
            raise PermissionError
        self.budget.step()
        path = self._path + ("/" + resource if resource else "")
        with tracing.observe("bank.get", "tool", input={"path": path, "params": params}) as span:
            try:
                response = self._http.get(path, params=params)
                if response.status_code != 200:
                    raise Unavailable
                data = response.json()
            except (httpx.HTTPError, ValueError, TimeoutError) as exc:
                raise Unavailable from exc
            # В трейс уходит только сводка. Проверенные факты — в результате специалиста.
            expected = dict if resource in ("", "entries") else list
            if not isinstance(data, expected) or (expected is dict and not isinstance(data.get("items"), list)):
                raise Unavailable
            count = len(data) if isinstance(data, list) else len(data.get("items", []))
            tracing.update(span, output={"count": count, "status": 200})
            return data

    def reader(self, task):
        return Reader(self, ROLES[task])

    def submit(self, role, task, proposal, *, verified):
        if role != "supervisor":
            raise PermissionError("Специалисты не создают заявки.")
        if self.writes or not verified or not proposal or proposal != verified:
            raise PermissionError("Предложение не подтверждено или уже отправлено.")
        body = proposal["body"]
        resource = proposal["resource"]
        if not valid_action(task, resource, body):
            raise PermissionError("Запрещённое действие.")
        if any(r["status"] == "pending" for r in self.get("requests")):
            return "Уже есть черновик на согласовании. Дождитесь решения сотрудника."
        path = self._path + "/" + resource
        write = {"path": path, "body": body}
        self.budget.step()
        with tracing.observe("bank.draft", "tool", input=write) as span:
            self.writes.append(write)
            try:
                response = self._http.post(path, json=body)
            except (httpx.HTTPError, TimeoutError):
                self.statuses.append(None)
                tracing.update(span, output={"status": "unknown"})
                return "Ответ банка не получен. Проверьте статус заявки перед повтором."
            status = response.status_code
            self.statuses.append(status)
            tracing.update(span, output={"status": status})
            if status != 202:
                return f"Банк не принял черновик (HTTP {status}). Уточните состояние у сотрудника."
            return None


def valid_action(task, resource, body):
    if resource == "changes":
        if set(body) != {"target_id", "field", "value"} or not valid_id(body["target_id"]):
            return False
        key, value = body["field"], body["value"]
        return ((task == "limit" and key == "limit_minor" and type(value) is int and value > 0)
                or (task == "sms" and key == "ends_on" and value == "2026-12-31")
                or (task == "plastic" and key == "status" and value == "blocked")
                or (task == "transfer" and key == "status" and value == "cancelled"))
    if resource != "cases":
        return False
    allowed = {"transfer": {("transfers", "delay"), ("transfers", "recall")},
               "atm": {("atm", "no_cash")}, "duplicate": {("disputes", "duplicate")}}
    ids = body.get("entry_ids")
    fields = {"queue", "reason", "entry_ids"}
    if task == "duplicate":
        fields.add("proof_id")
        if not valid_id(body.get("proof_id")):
            return False
    return (set(body) == fields and (body["queue"], body["reason"]) in allowed.get(task, set())
            and isinstance(ids, list) and all(map(valid_id, ids))
            and len(ids) == len(set(ids)) == (2 if task == "duplicate" else 1))


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value))
