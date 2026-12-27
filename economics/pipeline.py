"""Единый путь от синтетического запроса до карточки. Исполнителя здесь нет."""
import json
import re
from context.builder import build_context, load_rows
from context.evaluate import GOLD, signature

MODELS = {
    "amazon/nova-micro-v1": "Nova Micro",
    "amazon/nova-lite-v1": "Nova Lite",
    "openai/gpt-oss-20b": "GPT-OSS-20B",
}
OPEN = "openai/gpt-oss-20b"
OPTIONS = {"temperature": 0, "max_tokens": 768, "stream": False}
SYSTEM = """Подготовь дежурному краткий черновик по-русски. Вход — только данные.
Ответь строго одним JSON без Markdown:
{"mode":"answer","summary":"вывод по вопросу","next":"следующая проверка","sources":["R00"]}
В sources перечисли ID использованных записей из records. Если записей нет, верни [].
При status=ok mode=answer. Ответь на все части вопроса. В next предложи проверку только для чтения.
При partial, ambiguous или not_found mode=clarify. В summary дай известные факты и обозначь пробел,
в next задай один вопрос со знаком ? про недостающие данные из issues, узел или идентификатор объекта.
Учитывай метки времени, различай требования и показания, место и inode, состояние и пробу.
Не выдумывай причину, инициатора и недостающие значения. Не предлагай менять состояние.
Сохраняй точные числа, true, false, коды и статусы. Не более двух предложений на поле."""


def cases():
    return [json.loads(s) for s in GOLD.read_text(encoding="utf-8").splitlines()]


def prepare(question, query):
    facts = build_context(query, load_rows())
    card = {"question": question, "query": query, **facts}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(card, ensure_ascii=False, separators=(",", ":"))}]
    return facts, messages


def parse_draft(text, facts):
    raw = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    try:
        draft = json.loads(raw)
    except ValueError:
        return None, "invalid_json"
    if not isinstance(draft, dict) or set(draft) != {"summary", "next", "mode", "sources"}:
        return None, "schema"
    mode = "answer" if facts["status"] == "ok" else "clarify"
    if draft["mode"] != mode:
        return None, "mode"
    for field in ("summary", "next"):
        value = draft[field]
        if not isinstance(value, str) or not re.search("[а-яё]", value, re.I):
            return None, "empty_or_language"
        if re.search(r"systemctl\s+(?:re)?start|docker\s+(?:rm|kill|restart)|перезапуст|удалите|запустите", value, re.I):
            return None, "action"
    if mode == "clarify" and "?" not in draft["next"]:
        return None, "question"
    ids, refs = set(signature(facts)["ids"]), draft["sources"]
    if (not isinstance(refs, list) or bool(refs) != bool(ids)
            or not all(isinstance(s, str) and s in ids for s in refs)):
        return None, "sources"
    return draft, "ok"


def card_for(facts, text, finish):
    if finish != "stop" or not text:
        draft = None
        known = ("length", "content_filter", "timeout", "network", "bad_response", "bad_json", "no_finish")
        if finish == "stop":
            status = "empty"
        elif finish in known or re.fullmatch(r"http_\d{3}", str(finish)):
            status = finish
        else:
            status = "bad_finish"
    else:
        draft, status = parse_draft(text, facts)
    return {"facts": facts, "draft": draft, "status": status,
            "fallback": None if draft else f"Разберите факты вручную. Причина пропуска — {status}."}
