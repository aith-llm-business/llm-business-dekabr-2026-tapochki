"""Две публичные демонстрации из проверенных результатов, без ключей и сетевых вызовов."""
import argparse
from html import escape
import json
from pathlib import Path
import re
import sys

TABS = {"04": "Поиск и отказы", "05": "Координатор"}
CLIENTS = ("C1", "C2", "C3", "C4")
DRAFTS = {
    "limit_minor": "Изменение дневного лимита покупок",
    "ends_on": "Отключение SMS после оплаченного периода",
    "blocked": "Блокировка пластиковой карты",
    "cancelled": "Отмена запланированного перевода",
    "delay": "Проверка задержки перевода",
    "recall": "Запрос возврата перевода",
    "duplicate": "Проверка двойного списания",
    "no_cash": "Сверка невыдачи наличных",
}
CSS = """
nav a{font-weight:620;text-decoration:none;padding:10px 0;color:var(--course-muted);border-bottom:3px solid transparent}
nav a[aria-current=page]{border-color:var(--course-accent);color:var(--course-ink)}
nav a:hover{color:var(--course-green)}
main :focus-visible{outline:3px solid #995221;outline-offset:3px}
.pane,.picker{min-width:0}
.source{margin-top:16px;border-top:1px solid var(--course-line)}
.source strong{display:block;color:var(--course-green);margin-top:12px}
table{width:100%;margin-top:10px;border-collapse:collapse;font-size:14px;text-align:right}
td,th{padding:7px 4px;vertical-align:top;border-bottom:1px solid var(--course-line)}
:is(td,th):first-child{text-align:left}
.stats .stat b{white-space:nowrap}
@media(max-width:390px){.stat b{font-size:clamp(17px,5.4vw,21px)}nav{gap:10px;font-size:13px}}
"""
SCRIPT = """
const pick = document.getElementById('pick');
const buttons = document.querySelectorAll('#clients button');
const rows = document.querySelectorAll('[data-row]');
let client = buttons.length ? 'C1' : '';
function render() {
  for (const btn of buttons) btn.setAttribute('aria-pressed', btn.value === client);
  for (const row of rows) row.hidden = row.dataset.row !== pick.value + client;
}
for (const btn of buttons) btn.onclick = () => {client = btn.value; render()};
pick.onchange = render;
window.addEventListener('pageshow',render);
render();
"""


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def metric(value, caption):
    return f'<div class="stat"><b>{value}</b><span>{caption}</span></div>'


def passage(src):
    # Показываем название документа, не путь к файлу.
    name = Path(src["path"]).stem.partition(" — ")[-1]
    result = [f'<div class="source"><strong>{escape(src["id"])} · {escape(name)}</strong>']
    for block in src["text"].split("\n\n"):
        if block.startswith("|") and "\n|" in block:
            result.append("<table>")
            for n, line in enumerate(block.splitlines()):
                if n == 1:
                    continue
                tag = "th" if n == 0 else "td"
                cells = [escape(s.strip()) for s in line.strip("|").split("|")]
                result.append("<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in cells) + "</tr>")
            result.append("</table>")
        else:
            result.append(f"<p>{escape(block)}</p>")
    return "".join(result) + "</div>"


def search_panel(row, hybrid, question_id):
    score = row["evaluation"]
    if score:
        correct = score["complete"]
        badge = f'Найдено цитат {score["found"]} из {score["total"]}'
        if question_id == "Q40":
            note = ("На декабрь действует ATM-03. Комиссию берут только с превышения." if hybrid else
                    "ATM-04 вступает в силу в январе 2027 года. Цифра верна, источник для декабря не подходит.")
        else:
            note = ("Город указан в названии документа." if hybrid else
                    "Цитата найдена, но в контексте модели нет названия города.")
    else:
        correct = row["refusal_ok"]
        badge = "Корректный отказ" if correct else "Ошибка ответа"
        note = row["review_note"]
    label = "Гибридный поиск" if hybrid else "Векторный поиск"
    sources = " · ".join(escape(s["id"]) for s in row["sources"])
    text = escape(row["answer"].replace("**", ""))
    return f"""<section class="pane"><h3>{label}</h3>
<p class="tag{'' if correct else ' orange'}">{badge}</p>
<p>{text}</p><p class="highlight note">{escape(note)}</p>
<p class="note">Поиск {row["search_ms"]} мс · генерация {row["generation_ms"]} мс</p>
<details><summary>Фрагменты · {sources}</summary>{''.join(map(passage, row["sources"]))}</details></section>"""


def search(root):
    runs = list(read(root / "results/04/horizon.json").values())
    runs.sort(key=lambda r: r["mode"] != "vector")
    if len(runs) != 2 or any(r["top_k"] != 2 or len(r["rows"]) != 13 for r in runs):
        raise ValueError("Ожидаются два метода, K = 2, по 13 ответов.")
    stats = []
    for run, label in zip(runs, ["Векторный поиск", "Гибридный поиск"]):
        marked = [row["refusal_ok"] for row in run["rows"].values() if row.get("refusal_ok") is not None]
        if len(marked) != 10:
            raise ValueError("Пропущены оценки отказа")
        stats.append(metric(f"{sum(marked)} / {len(marked)}", label + " · корректные отказы"))
    stats.append(metric("K = 2", "фрагмента на вопрос"))
    items = {}
    for qid, row in runs[0]["rows"].items():
        panels = "".join(search_panel(run["rows"][qid], i, qid) for i, run in enumerate(runs))
        items[qid] = (row["question"], {"": panels})
    return stats, items


def bank_panel(row, tasks, ok, names, decisions):
    route = " <b>→</b> ".join(f"<span>{escape(names[t])}</span>" for t in tasks)
    write = '<p class="note">Записей в банк не было.</p>'
    if row["writes"]:
        body = row["writes"][0]["body"]
        action = body.get("reason") or body.get("field")
        if action == "status":
            action = body["value"]
        write = f'<p class="highlight">Черновик · HTTP {int(row["statuses"][0])}<br>{DRAFTS[action]}</p>'
    mark = "Решение и запись совпали с эталоном" if ok else "Расхождение с эталоном"
    duration = f'{row["elapsed_ms"]/1000:.1f}'.replace(".", ",")
    tokens = f'{row["tokens"]["total"]:,}'.replace(",", " ")
    return f"""<section class="pane"><p class="eyebrow">Работа координатора · {escape(row["client_id"])}</p>
<h3>{escape(decisions[row["decision"]])}</h3><div class="trace">{route}</div>
<p class="note">Вызовов модели — {int(row["calls"])} · {duration} с · {tokens} токенов</p>
<p class="tag{'' if ok else ' orange'}">{mark}</p>{write}</section>
<section class="pane"><p class="eyebrow">Ответ клиенту</p><p>{escape(row["answer"])}</p>
<p class="note">Регламенты · {escape(', '.join(row["sources"]))}</p></section>"""


def bank(root, names, decisions):
    sys.path.insert(0, str(root.resolve()))
    from bank import review

    base = root / "results/05"
    stats, items = [], {}
    count = 0
    for suite, size, label in (("bank", 40, "обычных"), ("supervisor", 24, "составных")):
        questions = {q["id"]: q["question"] for q in review.rows(root / "eval" / f"{suite}_questions.jsonl")}
        expected = {(q["id"], q["client_id"]): q for q in review.rows(root / "eval" / f"{suite}_answers.jsonl")}
        actual = {(q["id"], q["client_id"]): q for q in review.rows(base / f"{suite}-run.jsonl")}
        if len(actual) != size or set(actual) != set(expected):
            raise ValueError(f"Неполный набор {suite}")
        passed = 0
        for qid, question in questions.items():
            variants = {}
            for cid in CLIENTS:
                row = actual[qid, cid]
                ok = review.matches(row, expected[qid, cid])
                passed += ok
                count += row["decision"] == "pending"
                events = read(base / "events" / f"{qid}-{cid}.json")
                tasks = dict.fromkeys(e["name"][5:] for e in events if e["name"].startswith("tool."))
                variants[cid] = bank_panel(row, tasks, ok, names, decisions)
            items[qid] = question, variants
        stats.append(metric(f"{passed} / {size}", f"{label} обращений · совпали решение и запись"))
    stats.append(metric(count, "черновик на согласовании" if count % 10 == 1 and count % 100 != 11 else "черновиков на согласовании"))
    return stats, items


def dictionary(template, name):
    block = template.split(f"const {name}={{", 1)[1].split("};", 1)[0]
    return dict(re.findall(r"([a-zA-Z0-9_]+):'([^']*)'", block))


def page(root, number):
    template = (root / "showcase/page.html").read_text(encoding="utf-8")
    labels = dictionary(template, "labels")
    # Общие стили, шапка и подвал берутся из отчёта команды.
    start = template.split('<p class="eyebrow">', 1)[0]
    start = start.replace('href="https://tapochki.xyz/"', 'href="/"')
    start = start.replace("Практики 04 и 05", f"Практика {number} · {TABS[number]}")
    start = start.replace("<style>\n/*COURSE*/", '<link rel="stylesheet" href="/course-ui.css?v=1">\n<style>')
    start = start.replace("</style>", CSS + "</style>")
    footer = template.split("</main>", 1)[1].split("<script>", 1)[0].replace('href="https://tapochki.xyz/"', 'href="/"')
    tabs = []
    for n, title in TABS.items():
        current = ' aria-current="page"' if n == number else ""
        tabs.append(f'<a href="/practice-{n}/"{current}>{n} · {title}</a>')
    buttons = ""
    if number == "04":
        default = "Q40"
        stats, rows = search(root)
        intro = "Одна модель и два способа поиска. Сравните, как заголовок документа и период действия тарифа меняют ответ."
        note = "Отказы оценивали вручную. Для вопросов с ответом в базе отдельно проверяли цитаты и содержание ответа."
    else:
        default = "M06"
        stats, rows = bank(root, dictionary(template, "actions"), dictionary(template, "decisions"))
        intro = "Один вопрос может привести к разным действиям. Переключите клиента и сравните, какие факты меняют решение координатора."
        note = "Каждый пример начинается с исходного состояния банка. HTTP 202 означает ожидание согласования сотрудником. На странице показаны сохранённые результаты."
        choices = "".join(f'<button type="button" value="{c}" aria-pressed="{str(c=="C1").lower()}">{c}</button>' for c in CLIENTS)
        buttons = f'<div class="clients" id="clients" role="group" aria-label="Клиент">{choices}</div>'
    options, panels = [], []
    for qid, (question, variants) in rows.items():
        selected = " selected" if qid == default else ""
        options.append(f'<option value="{escape(qid)}"{selected}>{qid} · {escape(labels[qid])}</option>')
        for cid, cards in variants.items():
            hidden = "" if selected and cid in ("", "C1") else " hidden"
            panels.append(f'<div data-row="{escape(qid + cid)}"{hidden}><p class="ask question">{escape(question)}</p><div class="layout">{cards}</div></div>')
    html = f"""{start}<p class="eyebrow">ИИ в бизнес-задачах / Практика {number}</p>
<h1 class="course-title">Банк <span>«Горизонт»</span></h1>
<p class="intro">{intro}</p>
<nav aria-label="Практики">{''.join(tabs)}</nav>
<section id="stats" class="stats" aria-label="Результаты">{''.join(stats)}</section>
<div id="controls"><div class="picker"><label class="eyebrow" for="pick">Обращение клиента</label>
<select id="pick">{''.join(options)}</select></div>{buttons}</div>
<div id="cards" aria-live="polite">{''.join(panels)}</div>
<p class="note explain">{note}</p></main>{footer}<script>{SCRIPT}</script>
</body></html>"""
    html = html.replace("#question{", ".question{")
    if re.search(r"https?://|/Users/|/clients/|/docs-bank/|trace_id|langfuse|api_key|sk-(?:disputa|lf)-|/staff|authorization", html, re.I):
        raise ValueError("В HTML найдены непубличные поля или внешние ссылки.")
    return html


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    pages = {n: page(args.root, n) for n in TABS}
    for n, html in pages.items():
        dst = args.out / f"practice-{n}" / "index.html"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(html, encoding="utf-8")
        print(dst, len(html.encode("utf-8")))
