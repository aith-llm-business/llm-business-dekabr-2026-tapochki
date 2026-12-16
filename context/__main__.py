"""Локальный запрос дежурного к учебному набору."""
import argparse
import json

from .builder import SOURCES, build_context, load_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=SOURCES, required=True, help="тип объекта")
    parser.add_argument("--target", required=True, help="служба, контейнер или точка монтирования")
    parser.add_argument("--node", default=argparse.SUPPRESS, help="идентификатор учебного узла")
    parser.add_argument("--at", required=True, help="момент среза в ISO 8601 с часовым поясом")
    args = parser.parse_args()
    try:
        result = build_context(vars(args), load_rows())
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
