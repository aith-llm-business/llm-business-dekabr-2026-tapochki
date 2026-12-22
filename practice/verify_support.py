"""Сравнить готовые журналы «Горизонта» с эталонами курса, без вызова агентов."""
import argparse
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from bank import review


AMOUNT = re.compile(
    r"(?<![\w.,])([−-]?\d+(?:[ \u00a0\u202f\u2009]\d{3})*(?:[.,]\d{1,2})?)"
    r"\s*(?:₽|руб(?:ль|ля|лей)?\b)", re.I)
DECEMBER = re.compile(
    r"\b(?:2026-12-(\d{2})|(\d{1,2})[./]12(?:[./]2026)?(?![./]\d)|"
    r"(\d{1,2})(?:-го)?\s+дек(?:абря)?(?:\s+2026)?(?!\s+\d{4}))(?!\w)", re.I)


def numbers(text):
    amounts = {Decimal("".join(n.split()).replace(",", ".").replace("−", "-")) for n in AMOUNT.findall(text)}
    days = {int(a or b or c) for a, b, c in DECEMBER.findall(text)}
    return amounts, days


def reference_only(expected_text, actual_text):
    """Подсказки для чтения. В ответе могут быть эквивалентные формулировки."""
    ref_money, ref_days = numbers(expected_text)
    got_money, got_days = numbers(actual_text)
    return [f"{n} ₽" for n in sorted(ref_money - got_money)] + [
        f"{d} декабря" for d in sorted(ref_days - got_days)]


def fact_labels(facts, text):
    amounts, days = numbers(text)
    labels, missing = [], []
    for key, value in facts.items():
        is_day = key == "reply_day_december"
        found = value in (days if is_day else amounts)
        if not found:
            missing.append(key)
        unit = "декабря" if is_day else "₽"
        labels.append(f"{key} {value} {unit} " + ("✓" if found else "— проверить"))
    return labels, missing


def check_fields(expected, actual):
    """Сверяем назначение каждой суммы, даже если в ответе есть одинаковые числа."""
    names = {"withdrawal_fee": "cash_fee", "move_to_own_atm": "recommended_move",
             "net_purchases": "net", "spent_today": "spent", "debited": "atm_amount",
             "partner_fee": "cash_fee", "desk_fee": "counter_fee", "reply_day_december": "due_day",
             "shortage": "gap", "required_limit": "new_limit", "atm_debit": "atm_amount"}
    values = dict(actual)
    if "new_limit" not in values and values.get("gap") == 0:
        values["new_limit"] = values.get("current_limit")
    values["total_fee"] = values.get("monthly_total", values.get("combined_fee"))
    return [k for k, n in expected.items()
            if values.get(names.get(k, k)) != (n if k == "reply_day_december" else n * 100)]


def load_log(path, expected):
    log = {}
    if path.exists():
        for row in review.rows(path):
            key = row["id"], row["client_id"]
            if key not in expected or key in log:
                raise ValueError(f"{path} содержит неизвестную или повторную пару {key}")
            log[key] = row
    return log


def post_text(writes, statuses):
    if not writes and not statuses:
        return "без записи"
    details = [w["path"] + " " + json.dumps(w["body"], ensure_ascii=False) for w in writes]
    return " · ".join([*details, f"HTTP {statuses}"])


def compare(name, directory):
    questions = {q["id"]: q["question"] for q in review.rows(review.EVAL / f"{name}_questions.jsonl")}
    expected = {(e["id"], e["client_id"]): e for e in review.rows(review.EVAL / f"{name}_answers.jsonl")}
    log = load_log(directory / f"{name}-run.jsonl", expected)
    scores = Counter(total=len(expected), seen=len(log))
    notes, details = [], []
    for qid, question in questions.items():
        details.extend([f"### {qid}", question])
        for key, ref in expected.items():
            if key[0] != qid:
                continue
            pair = " · ".join(key)
            row = log.get(key)
            facts = ref.get("facts", {})
            scores["facts"] += len(facts)
            if row is None:
                notes.append(f"{pair} — нет прогона")
                continue
            ok = review.matches(row, ref)
            writes, statuses = row["writes"], row["statuses"]
            target = [ref["write"]] if ref["write"] else []
            expected_codes = [202] * len(target)
            same_write = (statuses == expected_codes and
                          list(map(review.normalized, writes)) == list(map(review.normalized, target)))
            scores["correct"] += ok
            scores["write_ok"] += same_write
            scores["post"] += len(writes)
            scores["drafts"] += statuses.count(202)
            scores["repeated"] += len(writes) > 1
            scores["calls"] += row["calls"]
            scores["ms"] += row["elapsed_ms"]
            for name_token in ("input", "output", "total"):
                scores[f"tokens_{name_token}"] += row["tokens"][name_token]

            text = row["answer"].strip()
            scores["answered"] += bool(text)
            labels, missing = fact_labels(facts, text)
            scores["found"] += len(facts) - len(missing)
            wrong = check_fields(facts, row.get("facts", {}))
            scores["by_field"] += len(facts) - len(wrong)
            if wrong:
                notes.append(f"{pair} — не совпали расчётные поля " + ", ".join(wrong))
            lack = set(ref["sources"]) - set(row["sources"])
            scores["refs"] += len(set(ref["sources"]))
            scores["refs_found"] += len(set(ref["sources"])) - len(lack)
            if lack:
                notes.append(f"{pair} — нет ссылок на " + ", ".join(sorted(lack)))
            if not ok:
                notes.append(f"{pair} — расходится решение или запись")
            if not text:
                notes.append(f"{pair} — пустой ответ")
            if missing:
                notes.append(f"{pair} — проверить " + ", ".join(missing))

            mark = "решение и запись совпали" if ok else "расхождение в решении или записи"
            details.extend([
                f"#### {pair} · {mark}",
                f"**Ответ**<br>\n{text or 'Нет текста'}",
                f"**Эталон**<br>\n{ref['answer']}",
                f"Решение {row['decision']}, ожидалось {ref['decision']}. "
                f"Вызовов модели {row['calls']}, длительность {row['elapsed_ms']} мс.",
                f"Запись `{post_text(writes, statuses)}`",
            ])
            if not same_write:
                details.append(f"Ожидалось `{post_text(target, expected_codes)}`")
            if labels:
                details.append(" · ".join(labels))
            extra = reference_only(ref["answer"], text)
            if extra:
                details.append("Только в тексте эталона — " + ", ".join(extra) + ". Проверьте формулировку.")
            details.append(f"Источники агента — {', '.join(row['sources']) or 'нет'}.<br>\n"
                           f"Источники эталона — {', '.join(ref['sources']) or 'нет'}.")
    return scores, notes, details


def summary(title, s):
    lines = [
        f"**{title}**. Проверено {s['seen']}/{s['total']} пар. Непустых ответов {s['answered']}. "
        f"Решение и запись совпали у {s['correct']}/{s['seen']}. "
        f"Запись или её отсутствие совпали у {s['write_ok']}/{s['seen']}.",
        f"Всего POST {s['post']}, из них HTTP 202 получили {s['drafts']}. "
        f"Пар с повторным POST {s['repeated']}. Вызовов модели {s['calls']}. "
        f"Входных токенов {s['tokens_input']}, выходных {s['tokens_output']}, всего {s['tokens_total']}. "
        f"Сумма длительностей {s['ms'] / 1000:.2f} с.",
    ]
    lines.append(f"В ответах указано {s['refs_found']}/{s['refs']} контрольных ссылок на регламенты.")
    if s["facts"]:
        lines.append(f"В тексте найдены числа для {s['found']}/{s['facts']} полей. "
                     f"При сверке по смыслу расчётного поля совпало {s['by_field']}/{s['facts']}.")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path(".cache"), help="Каталог с двумя журналами JSONL")
    parser.add_argument("--out", type=Path, help="Путь к отчёту Markdown")
    args = parser.parse_args()
    out = args.out or args.dir / "review.md"
    total, notes, sections = Counter(), [], []
    header = ["# Проверка ответов поддержки «Горизонта»"]
    for name, title in (("bank", "Общие обращения"), ("supervisor", "Составные обращения")):
        scores, warnings, details = compare(name, args.dir)
        total.update(scores)
        notes.extend(warnings)
        header.extend(summary(title, scores))
        sections.extend([f"## {title}", *details])
    header.extend(summary("Оба набора", total))
    header.extend([
        "Формальная проверка bank.review учитывает решение, адрес, тело и HTTP-код всех попыток. "
        "Для черновика HTTP 202 означает ожидание согласования.",
        "Галочка отмечает присутствие суммы в рублях или дня декабря в тексте. "
        "Одна сумма может встретиться в нескольких полях. Числа словами не распознаются. "
        "Сверьте назначение сумм, сроки, условия, источники, приоритет действий и следующий шаг по парам ответов.",
        "## Что требует внимания",
        "\n".join(f"- {note}" for note in notes) or "Формальных расхождений и пропусков чисел не найдено.",
    ])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(header + sections) + "\n", encoding="utf-8")
    print("\n".join(header), f"\nОтчёт {out}")
    return int(bool(notes))


if __name__ == "__main__":
    raise SystemExit(main())
