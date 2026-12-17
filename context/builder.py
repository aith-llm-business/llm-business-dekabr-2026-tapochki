"""Поиск в локальных снимках. Компонент не запускает команды и не вызывает LLM."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).with_name("observations.jsonl")
WINDOW = timedelta(minutes=5)
SOURCES = {
    "systemd": ("systemd", "policy", "journal", "probe"),
    "docker": ("inspect", "role"),
    "disk": ("df", "limits"),
}
PERIODIC = {"policy", "role", "limits"}
OPTIONAL = {"journal", "probe"}


def percent(value):
    return type(value) is int and 0 <= value <= 100


def one_of(*values):
    return lambda v: v in values


# Словарь разрешённых полей одновременно задаёт порядок их вывода.
FIELDS = {
    "systemd": {"ActiveState": one_of("active", "inactive", "failed"),
                "SubState": one_of("running", "dead", "failed")},
    "policy": {"expected": one_of("active", "inactive"),
               "maintenance_window": lambda v: type(v) is bool},
    "journal": {"event": one_of("started", "stopped", "failed")},
    "probe": {"result": one_of("ok", "fail")},
    "inspect": {"status": one_of("running", "exited"),
                "exit_code": lambda v: type(v) is int and 0 <= v <= 255,
                "oom_killed": lambda v: type(v) is bool,
                "health": one_of("healthy", "unhealthy", "missing")},
    "role": {"role": one_of("job", "service")},
    "df": {"used_pct": percent, "inode_pct": percent},
    "limits": {"used_pct": percent, "inode_pct": percent},
}


def instant(value):
    if not isinstance(value, str):
        raise ValueError("Нужна строка с датой и часовым поясом.")
    stamp = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if stamp.tzinfo is None:
        raise ValueError("Укажите часовой пояс, например Z или +03:00.")
    return stamp.astimezone(timezone.utc)


def load_rows(path=DATA):
    """Проверяем идентификаторы и даты один раз при чтении учебного файла."""
    rows = []
    seen = set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        if row["id"] in seen or row["source"] not in SOURCES[row["kind"]]:
            raise ValueError(f"Строка {number} — повтор ID или неизвестный источник.")
        seen.add(row["id"])
        start = instant(row["at"])
        if row["source"] in PERIODIC and instant(row["until"]) <= start:
            raise ValueError(f"Строка {number} — пустой интервал регламента.")
        rows.append(row)
    return rows


def project(row):
    """Сохраняем происхождение и проверенные значения. Произвольный текст не копируем."""
    source = row["source"]
    result = {key: row[key] for key in ("id", "source", "at")}
    if source in PERIODIC:
        result["until"] = row["until"]
    if source in ("df", "limits"):
        result["unit"] = "%"
    values = row["data"]
    result["data"] = {}
    issues = []
    for field, accepts in FIELDS[source].items():
        value = values.get(field)
        if field == "exit_code" and values.get("status") == "running":
            continue
        if value is None:
            issues.append(f"missing:{source}.{field}")
        elif not accepts(value):
            issues.append(f"invalid:{source}.{field}")
        else:
            result["data"][field] = value
    return result, issues


def select(rows, source, at, latest_only):
    """Выбираем записи одного источника. latest_only нужен для сравнения в замере."""
    candidates = [r for r in rows if r["source"] == source]
    if not latest_only and source in PERIODIC:
        candidates = [r for r in candidates if at < instant(r["until"])]
        if len(candidates) > 1:
            return [], [f"conflict:{source}"]
    if not candidates:
        return [], [] if source in OPTIONAL else [f"missing:{source}"]

    if not latest_only and source not in PERIODIC:
        cutoff = at - WINDOW
        if source in ("systemd", "probe"):
            # Успешная проба до остановки описывает прежнее состояние службы.
            transitions = [instant(r["at"]) for r in rows if r["source"] == "journal"
                           and FIELDS["journal"]["event"](r["data"].get("event"))]
            cutoff = max([cutoff, *transitions])
        candidates = [r for r in candidates if instant(r["at"]) >= cutoff]
        if not candidates:
            return [], [] if source in OPTIONAL else [f"stale:{source}"]

    candidates.sort(key=lambda r: instant(r["at"]), reverse=True)
    count = 2 if source == "df" and not latest_only else 1
    chosen = candidates[:count]
    # Если два снимка одновременно претендуют на одно место, порядок строк ничего не решает.
    for left, right in zip(chosen, candidates[1:]):
        if instant(left["at"]) == instant(right["at"]):
            return [], [f"conflict:{source}"]
    return chosen, []


def build_context(query, rows, *, latest_only=False):
    """Вход — поля карточки. Выход — статус, список пробелов и данные одного объекта."""
    kind, target, node = query["kind"], query["target"], query.get("node")
    if kind not in SOURCES or not isinstance(target, str) or not target.strip():
        raise ValueError("Укажите тип объекта и его точное имя.")
    if "node" in query and (not isinstance(node, str) or not node.strip()):
        raise ValueError("Укажите узел или пропустите поле node.")
    at = instant(query["at"])
    matching = [r for r in rows if r["kind"] == kind and r["target"] == target
                and (node is None or r["node"] == node) and instant(r["at"]) <= at]
    nodes = {r["node"] for r in matching}
    if len(nodes) != 1:
        return {"status": "ambiguous" if nodes else "not_found", "issues": [], "context": None}

    records, issues = [], []
    for source in SOURCES[kind]:
        chosen, gaps = select(matching, source, at, latest_only)
        issues.extend(gaps)
        for row in chosen:
            record, gaps = project(row)
            records.append(record)
            issues.extend(gaps)
    return {
        "status": "partial" if issues else "ok",
        "issues": issues,
        "context": {"node": nodes.pop(), "kind": kind, "target": target,
                    "at": at.isoformat().replace("+00:00", "Z"), "records": records},
    }
