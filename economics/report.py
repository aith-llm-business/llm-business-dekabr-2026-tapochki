"""Офлайн-проверка журнала, таблицы и график в Markdown / PNG."""
import argparse
from decimal import Decimal
from math import floor
from pathlib import Path

from .metrics import FIELDS, LOAD, PLAN, ROOT, calculate, intersection
from .pipeline import MODELS, OPEN, cases
from .prices import PRICES, token_price
from .run import read_log


def fmt(x, digits=0):
    if x is None:
        return "н/д"
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",")


REASONS = {
    "schema": "Неверный набор полей JSON, в этой серии отсутствует sources.",
    "invalid_json": "Синтаксическая ошибка JSON.",
    "empty_or_language": "Пустое поле либо отсутствует русский текст в summary или next.",
    "sources": "Набор ссылок не соответствует доступным записям.",
}


def ptable(rows, model, s):
    lines = [f"### {MODELS[model]} · {s['n']} запусков", "",
             "| Показатель за запуск | p50 | p90 | p95 | Пропуски |",
             "|---|---:|---:|---:|---:|"]
    for field, label in FIELDS.items():
        quantiles = " | ".join(fmt(x, 3 if field == "seconds" else 1) for x in s["quantiles"][field])
        lines.append(f"| {label} | {quantiles} | {s['missing'][field]} |")
    calls = [c for r in rows for c in r["calls"]]
    providers = sorted({c["provider"] or "маршрут не раскрыт" for c in calls})
    models = sorted({c["returned_model"] or "нет ID" for c in calls})
    lines.extend(["", f"Ответ API — {', '.join(models)}. Маршруты — {', '.join(providers)}. "
                  f"Вызовов {len(calls)}, повторов {len(calls) - len(rows)}. "
                  f"Решено {s['done']} из {s['n']}. Пропусков стоимости {s['gaps']}.", ""])
    failed = [r for r in rows if not r["solved"]]
    if failed:
        lines.extend(["| Запрос | Причина отказа в зачёте |", "|---|---|"])
        for r in failed:
            lines.append(f"| {r['case']} | {r.get('objection', REASONS.get(r['status'], r['status']))} |")
        lines.append("")
    else:
        lines.extend(["Неудачных запусков нет.", ""])
    return lines


def example(rows):
    for r in sorted(rows, key=lambda x: -x["calls"][0]["cached"]):
        call = r["calls"][0]
        if r["call_count"] != 1 or r["usd"] is None:
            continue
        model, tin, tout, cached = r["model"], r["input"], r["output"], call["cached"]
        predicted = token_price(model, tin, tout, cached, call["provider"])
        if predicted is None:
            continue
        pin, pout, read = PRICES[model, call.get("provider") or "Amazon Bedrock"]
        if Decimal(r["usd"]) != predicted:
            continue
        pin, pout, read = [str(n or "0").replace(".", ",") for n in (pin, pout, read)]
        return (f"{r['case']} · {MODELS[model]} · {call.get('provider') or 'шлюз'} · {fmt(r['seconds'], 3)} с. "
                f"Один вызов. Вход — {tin}, в том числе из кэша — {cached}. Выход — {tout}. "
                f"Итого {r['total']} токенов. Стоимость в USD равна "
                f"(({tin} − {cached}) × {pin} + {cached} × {read} + {tout} × {pout}) / 1 000 000 "
                f"= **{fmt(predicted, 10)}**. Платных инструментов нет.")
    return "Нет одиночного вызова с полностью сопоставимым тарифом."


def usage_group(calls):
    values = [str(len(calls))]
    for key in ("input", "cached", "output", "billed_usd"):
        items = [c[key] for c in calls]
        values.append("н/д" if None in items else fmt(sum(map(Decimal, items)), 9 if key == "billed_usd" else 0))
    return " | ".join(values)


def api_table(rows, stats):
    lines = ["## Стоимость подготовки карточки", "",
             f"План пилота — **{LOAD} решённых задач в месяц**. Все суммы в USD. "
             "Цена решения равна сумме затрат на весь набор, делённой на число зачтённых ответов. "
             "Бюджет равен цене решения, умноженной на план, плюс абонплата (0 USD). "
             "Полная цена равна бюджету, делённому на план. Округление только при выводе.", "",
             "| API | Запуски | Решено | Затраты за набор | За решение | В месяц | Полная цена решения |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for m, s in stats.items():
        total = ("≥ " if s["gaps"] else "") + fmt(s["known"], 9)
        lines.append(f"| {MODELS[m]} | {s['n']} | {s['done']} | {total} | {fmt(s['rate'], 9)} "
                     f"| {fmt(s['budget'], 6)} | {fmt(s['full'], 9)} |")
    calls = [c for r in rows for c in r["calls"]]
    bills = sum(c["billed_usd"] is not None for c in calls)
    cache_counts = sum(c["cache_reported"] for c in calls)
    hits = sum(c["cached"] for c in calls)
    lines += ["", f"Всего вызовов — {len(calls)}. Сумма от провайдера есть для {bills}, "
              f"счётчик кэша — для {cache_counts}. Из кэша прочитано {fmt(hits)} токенов. "
              "При нуле решений или неизвестной полной сумме цена решения и бюджет не определены.",
              "", "### Разбивка по провайдерам", "",
              "Считаем каждый вызов один раз, включая отклонённые ответы. Сверяем списания с "
              "[тарифами](sources.md#api) для конкретной пары модели и провайдера.", "",
              "| Модель | Провайдер | Вызовы | Вход | Из них кэш | Выход | Списание, USD |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for m in MODELS:
        subset = [c for r in rows if r["model"] == m for c in r["calls"]]
        for provider in dict.fromkeys(c["provider"] for c in subset):
            group = [c for c in subset if c["provider"] == provider]
            lines.append(f"| {MODELS[m]} | {provider or 'не раскрыт'} | {usage_group(group)} |")
    lines += [f"| **Всего** | | {usage_group(calls)} |", "", "### Пример из журнала", "", example(rows), ""]
    return lines


def server_table(hw, stats):
    if hw is None:
        return ["## Собственный сервер", "", "Не хватает данных для оценки мощности.", ""]
    p, h = PLAN, hw
    per = h["per_solution"]
    cap, fixed, marginal = h["capacity"], h["fixed"], h["marginal"]
    lines = ["## GPT-OSS-20B на выделенном Mac Studio", "",
             "Ниже приведена оценка по [бенчмарку и параметрам оборудования](sources.md#собственный-сервер). "
             "Работа в один поток. Длительность и стоимость локального запуска не измерялись.", "",
             f"- По журналу средний вход {fmt(h['mean_input'], 1)}, выход {fmt(h['mean_output'], 1)} токена. "
             f"Максимальный вход вместе с ответом — {h['max_context']} токенов при окне 4096.",
             f"- На вызов в среднем уходит {fmt(h['mean_input'], 2)} / {fmt(p['input_per_s'], 2)} + "
             f"{fmt(h['mean_output'], 2)} / {fmt(p['output_per_s'], 2)} + {fmt(p['overhead_per_call_s'], 2)} "
             f"= **{fmt(h['per_call'], 4)} с**.",
             f"- С учётом всех попыток на решение приходится {h['calls']} / {stats[OPEN]['done']} вызовов. "
             f"В среднем это **{fmt(per, 4)} с** занятости машины на решение.",
             f"- Мощность равна ⌊{h['hours']} ч × {fmt(p['availability'], 2)} × 3600 / "
             f"({p['peak_factor']} × {fmt(per, 6)})⌋ ≈ **{fmt(cap)} решений в месяц**. "
             f"Располагаем {fmt(h['effective'])} часами с учётом резерва и пиков.",
             f"- Постоянные расходы в месяц составят {p['purchase_usd']} / {p['months']} + "
             f"{p['placement_month_usd']} + {p['support_month_usd']} + "
             f"{p['idle_w']} / 1000 × {h['hours']} × {fmt(p['electricity_usd_per_kwh'], 4)} "
             f"= **{fmt(fixed, 4)} USD**.",
             f"- Доплата за электричество равна ({p['busy_w']} − {p['idle_w']}) / 1000 × "
             f"{fmt(per, 6)} / 3600 × {fmt(p['electricity_usd_per_kwh'], 4)} = "
             f"**{fmt(marginal, 9)} USD на решение**. Оставшиеся внешние сервисы стоят 0 USD.",
             "", f"При {LOAD} решениях получаем **{fmt(fixed + marginal * LOAD, 4)} USD в месяц** "
             f"или **{fmt((fixed + marginal * LOAD) / LOAD, 6)} USD за решение**.", "",
             "## Где меняется выгодный вариант", "",
             "![Полные расходы в USD в месяц в зависимости от числа решённых задач](cost.png)", "",
             "Точка равенства равна постоянным расходам сервера, делённым на разность переменных цен API и сервера. "
             "Если эта разность неположительна, сервер не окупается. Пересечения за пределом мощности "
             "приведены только для проверки алгебры. Обслужить такой поток одной машиной нельзя.", "",
             f"При **{fmt(cap)}** решениях в месяц сервер стоит **{fmt(fixed + marginal * cap, 2)} USD**.", "",
             "| Сравнение с сервером | API при предельной нагрузке, USD | Равенство, задач/мес. | Где сервер дешевле |",
             "|---|---:|---:|---|"]
    for m in [OPEN] + [k for k in stats if k != OPEN]:
        rate = stats[m]["rate"]
        x = intersection(rate, hw)
        interval = f"{fmt(floor(x)+1)}–{fmt(cap)}" if x is not None and x < cap else "нигде в пределах мощности"
        price = rate * cap if rate is not None else None
        lines.append(f"| {MODELS[m]} | {fmt(price, 2)} | {fmt(x) if x else 'нет'} | "
                     f"{interval if rate is not None else 'нет оценки'} |")
    viable = [m for m in stats if stats[m]["rate"] is not None]
    best = min(viable, key=lambda m: stats[m]["rate"])
    lines += ["", f"При общей нулевой абонплате самый дешёвый API при любом положительном объёме — "
              f"**{MODELS[best]}**. При нулевом объёме все API стоят одинаково.", ""]
    return lines


def render(rows, stats, hw):
    lines = ["# Экономика системного агента", "",
             "[Вывод для пилота](README.md) · [Журнал](runs.jsonl) · [Методика](protocol.md) · [Источники](sources.md)", "",
             "## Время и расход токенов", "",
             "Замер по монотонным часам от входа в сценарий до карточки либо отказа. "
             "Каждая строка журнала — полный запуск. Для каждой метрики берём все известные значения, "
             "в том числе по неудачным попыткам. Токены суммируем сначала по вызовам внутри запуска, "
             "затем складываем вход и выход каждой строки. Квантили вычисляем отдельно для каждого ряда.", "",
             "Сортируем по возрастанию и линейно интерполируем между соседями на позиции (n − 1) × p "
             "при нумерации с нуля. Для 27 наблюдений p95 оказывается между 25-м и 26-м результатами "
             "при счёте с единицы. В хвосте всего один-два замера. Один всплеск или другой состав задач "
             "может сдвинуть оценку. Для гарантии времени ответа нужны повторные замеры под нагрузкой.", ""]
    for m, s in stats.items():
        lines.extend(ptable([r for r in rows if r["model"] == m], m, s))
    lines += api_table(rows, stats) + server_table(hw, stats)
    lines += ["## Тестовые входы и исходы", "",
              "Взяты все [запросы второго чекпоинта](../context/gold.jsonl). Дата для всех — 16 декабря 2026 года. Время в UTC, если не указан другой пояс. Узел «—» означает, что фильтр не задан. Код ok означает зачёт, review — отказ после содержательной проверки. Остальные причины относятся к проверке формата.", "",
              "| ID | Тип, узел, объект, время | Вопрос | " + " | ".join(MODELS.values()) + " |",
              "|---|---|---|---|---|---|"]
    for case in cases():
        q = case["query"]
        query = f"{q['kind']} · {q.get('node', '—')} · {q['target']} · {q['at'].split('T')[1]}"
        result = {r["model"]: r["status"] for r in rows if r["case"] == case["id"]}
        lines.append(f"| {case['id']} | {query} | {case['question']} | "
                     + " | ".join(result[m] for m in MODELS) + " |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, default=ROOT / "runs.jsonl")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--plot", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = read_log(args.log)
    stats, hw = calculate(rows)
    text = render(rows, stats, hw)
    folder = args.out or args.log.parent
    path = folder / "report.md"
    if args.check:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            raise SystemExit("Отчёт не совпал с журналом")
        print("Проверены входы, исходы, детализация вызовов и расчёты", len(rows))
    else:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if args.plot:
        if not hw:
            raise SystemExit("Нет данных для графика собственного сервера")
        from .plot import draw
        rates = {MODELS[m]: s["rate"] for m, s in stats.items()}
        draw(folder / "cost.png", rates, hw["fixed"], hw["marginal"], hw["capacity"], LOAD)


if __name__ == "__main__":
    main()
