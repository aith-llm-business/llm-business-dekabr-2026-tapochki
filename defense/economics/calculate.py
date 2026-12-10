"""Пересчёт сценария первого года по таблице 21 экономического расчёта прототипа."""
import argparse
from math import isfinite


OPERATIONS = {
    # Частота в месяц, минуты вручную, минуты с агентом.
    "Сервер": (100, 7, 1),
    "Контейнеры": (60, 6, 1),
    "Инцидент": (10, 15, 4),
    "Действие": (8, 5, 2),
    "Сводка": (8, 12, 3),
}


def nonnegative(text):
    value = float(text)
    if not isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("Нужно конечное число от нуля.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rate", type=nonnegative, default=1500, help="Ставка, ₽/час")
    parser.add_argument("--setup-hours", type=nonnegative, default=60, help="Внедрение, часы")
    parser.add_argument("--support-hours-month", type=nonnegative, default=1, help="Сопровождение, ч/мес")
    parser.add_argument("--compute-month", type=nonnegative, default=1500, help="Вычисления, ₽/мес")
    args = parser.parse_args()
    annual_count = 12 * sum(count for count, _, _ in OPERATIONS.values())
    before_minutes = sum(count * before for count, before, _ in OPERATIONS.values())
    after_minutes = sum(count * after for count, _, after in OPERATIONS.values())
    manual = before_minutes * 12 * args.rate / 60
    with_agent = after_minutes * 12 * args.rate / 60
    investment = args.setup_hours * args.rate
    running = 12 * (args.support_hours_month * args.rate + args.compute_month)
    budget = investment + running
    benefit = manual - with_agent
    print(f"Операций за год: {annual_count}. Время за месяц: {before_minutes} → {after_minutes} мин.")
    print(f"Внедрение и эксплуатация за год: {budget:.2f} ₽.")
    print(f"Цена операции: {manual / annual_count:.2f} → {(with_agent + budget) / annual_count:.2f} ₽.")
    print(f"Высвобождаемое время по ставке специалиста: {benefit:.2f} ₽/год.")
    for share in (0.25, 0.5, 1):
        net = share * benefit - budget
        roi = f"{100 * net / budget:.1f}%" if budget else "не определён при нулевом бюджете"
        print(f"При {share:.0%} выигрыша: эффект {net:.2f} ₽/год, ROI {roi}.")
    if benefit > 0:
        print(f"Для окупаемости нужно {100 * budget / benefit:.1f}% расчётного выигрыша.")


if __name__ == "__main__":
    main()
