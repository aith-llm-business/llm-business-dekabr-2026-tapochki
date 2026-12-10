"""Generate paired explanations from observations and an existing rules decision."""
import hashlib
import json
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
SERVER = "http://127.0.0.1:18796/v1/chat/completions"
MODEL = "Qwen2.5-0.5B-Instruct-Q4_K_M"


def disk_note(obs, decision):
    fields = {"used_pct": "Занятость диска", "inode_pct": "Занятость inode"}
    facts = []
    missing = []
    for key, name in fields.items():
        value = obs.get(key)
        facts.append(f"{name} — {value} %" if value is not None else f"{name} не измерена")
        if value is None:
            missing.append(name.lower())
    if decision == "unknown" and missing:
        step = "Для вывода нужно новое измерение: " + ", ".join(missing) + "."
    elif decision == "review":
        high = [name.lower() for key, name in fields.items()
                if obs.get(key) is not None and obs[key] >= 90]
        step = "Порог 90 % превышен или достигнут: " + ", ".join(high) + ". Повторите замер."
    else:
        step = "Сохраните показатели для следующего планового сравнения."
    return ". ".join(facts) + ". " + step


def systemd_note(obs, decision):
    states = {"active": "активна", "inactive": "неактивна", "failed": "завершилась со сбоем"}
    actual, expected = states.get(obs.get("state")), states.get(obs.get("expected"))
    parts = [f"Служба {actual}." if actual else "Текущее состояние службы неизвестно."]
    parts.append(f"По регламенту служба должна быть в состоянии «{expected}»." if expected
                 else "Ожидаемое состояние в карточке не указано.")
    probe = obs.get("probe")
    if probe in ("ok", "fail"):
        parts.append("Контрольный запрос прошёл." if probe == "ok" else "Контрольный запрос не прошёл.")
    if decision == "review":
        parts.append("Причину уточните по журналу службы за время наблюдения.")
    elif decision == "unknown":
        parts.append("Уточните регламент и недостающие показания.")
    else:
        parts.append("Зафиксируйте состояние в журнале дежурства.")
    return " ".join(parts)


def docker_note(obs, decision):
    role = {"service": "постоянный сервис", "job": "разовая задача"}.get(obs.get("role"))
    status = {"running": "работает", "exited": "завершил работу"}.get(obs.get("status"))
    parts = [f"Контейнер {status}." if status else "Состояние контейнера неизвестно."]
    parts.append(f"Назначение — {role}." if role else "Назначение контейнера в карточке не указано.")
    if obs.get("exit_code") is not None:
        parts.append(f"Код выхода {obs['exit_code']}.")
    if obs.get("status") == "exited" and obs.get("oom_killed") is not None:
        parts.append("Docker зарегистрировал OOM." if obs["oom_killed"] else "Признак OOM не выставлен.")
    if obs.get("health") in ("healthy", "unhealthy"):
        parts.append("Внутренняя проверка прошла." if obs["health"] == "healthy" else "Внутренняя проверка не прошла.")
    if decision == "normal":
        parts.append("Продолжайте плановое наблюдение.")
    elif decision == "unknown" and obs.get("role") == "unknown":
        parts.append("Уточните у владельца, это разовая задача или постоянный сервис.")
    else:
        parts.append("Сверьте состояние и результаты проверки с журналом контейнера.")
    return " ".join(parts)


def explain(kind, observation, decision):
    if observation.get("age_min") is None or observation["age_min"] > 5:
        return "Измерение устарело или время неизвестно. Получите актуальные показания."
    return {"disk": disk_note, "systemd": systemd_note, "docker": docker_note}[kind](observation, decision)


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 generate.py NEW_RUN.jsonl")
    source = HERE / "inputs.jsonl"
    if hashlib.sha256(source.read_bytes()).hexdigest() != "2dc7457beea2667dc575a7ca498f0b8a06c43f5d3e6486ebfb7b767f676c9a35":
        raise ValueError("Frozen inputs changed")
    prompt = (HERE / "instruction.txt").read_text()
    client = build_opener(ProxyHandler({}))
    with Path(sys.argv[1]).open("x", encoding="utf-8") as target:
        for line in source.read_text().splitlines():
            card = json.loads(line)
            input_data = {key: card[key] for key in ("kind", "observation", "decision")}
            baseline = explain(**input_data)
            query = {"model": MODEL, "temperature": 0.0, "seed": 42, "max_tokens": 128, "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(input_data, ensure_ascii=False)},
            ]}
            request = Request(SERVER, data=json.dumps(query).encode(), headers={"Content-Type": "application/json"})
            start = time.monotonic()
            with client.open(request, timeout=180) as stream:
                answer = json.load(stream)
            result = {"id": card["id"], "template": baseline, "model": answer["choices"][0]["message"]["content"],
                      "finish_reason": answer["choices"][0]["finish_reason"], "usage": answer.get("usage"),
                      "seconds": round(time.monotonic() - start, 3)}
            target.write(json.dumps(result, ensure_ascii=False) + "\n")
            target.flush()


if __name__ == "__main__":
    main()
