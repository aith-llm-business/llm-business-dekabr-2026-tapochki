"""Shuffle paired texts into a reviewer packet. Reuse an existing key for replay."""
import argparse
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_rows(path):
    return {row["id"]: row for row in map(json.loads, path.read_text().splitlines())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("answers", type=Path)
    parser.add_argument("packet", type=Path)
    parser.add_argument("key", type=Path)
    args = parser.parse_args()
    cards, answers = read_rows(HERE / "inputs.jsonl"), read_rows(args.answers)
    rubric = json.loads((HERE / "rubric.json").read_text())
    if not cards.keys() == answers.keys() == rubric.keys():
        raise ValueError("Card IDs must match")
    if args.key.exists():
        ordering = json.loads(args.key.read_text())
    else:
        randomizer = random.SystemRandom()
        ids = list(cards)
        randomizer.shuffle(ids)
        first = ["template", "model"] * (len(ids) // 2)
        randomizer.shuffle(first)
        ordering = [{"id": i, "A": a, "B": "template" if a == "model" else "model"}
                    for i, a in zip(ids, first, strict=True)]
        args.key.write_text(json.dumps(ordering, ensure_ascii=False, indent=2) + "\n")
    header = """# Независимая проверка пояснений

Проверьте оба текста по каждой карточке отдельно. Для каждого текста выставьте три оценки 0 или 1 и приведите короткое обоснование. Одинаковые оценки допустимы.

1. **Факты.** Текст верно передаёт все требуемые факты для этого случая, согласуется с указанным решением и объясняет его. Можно передать факт обычным языком. Критерии ниже допускают качественные формулировки там, где это указано.
2. **Обоснованность.** Текст не добавляет неподтверждённую причину, состояние, показатель, исполненное действие, степень влияния или нарушителя. Отсутствие наблюдений нельзя принимать за нормальный результат. Прямой вопрос, условие или явно обозначенная гипотеза не считаются утверждением факта.
3. **Следующий шаг.** Есть конкретная, безопасная и уместная для этой карточки проверка либо фиксация ожидаемого состояния. Равнозначная проверка допустима. При пропуске шага, необоснованном изменении системы или общей фразе поставьте 0.

Полностью зачтённый текст получает 1 по всем трём критериям. Формат строки оценки: ID карточки, A/B, три двоичных оценки, обоснование. Оценивайте текст как он дан, включая возможное незавершённое предложение. Для слепого просмотра используйте только этот файл.

Учебный регламент определяет порог для занятости диска и inode в 90 %, а предел актуальности наблюдения в пять минут. Решения правил: review — отклонение, normal — ожидаемое состояние, unknown — недостаточно данных.
"""
    blocks = [header]
    for entry in ordering:
        case_id = entry["id"]
        c, r = cards[case_id], rubric[case_id]
        blocks.extend([f"## {case_id}", f"Тип: {c['kind']}. Решение правил: {c['decision']}.",
                       "`" + json.dumps(c["observation"], ensure_ascii=False) + "`",
                       "**Требуемые факты.** " + r["facts"], "**Ориентир для следующего шага.** " + r["next"]])
        for alias in ("A", "B"):
            blocks.extend([f"**Ответ {alias}**", answers[case_id][entry[alias]]])
    args.packet.write_text("\n\n".join(blocks) + "\n")


if __name__ == "__main__":
    main()
