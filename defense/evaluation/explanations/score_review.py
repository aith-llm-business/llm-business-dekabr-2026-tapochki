"""Decode the independent reviewer scores after the blind phase is complete."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRITERIA = ("facts", "grounded", "next")


def main():
    key = {row["id"]: row for row in json.loads((HERE / "key.json").read_text())}
    review = json.loads((HERE / "review.json").read_text())
    if not review["reviewer"].strip():
        raise ValueError("Missing reviewer description")
    expected = {(case_id, alias) for case_id in key for alias in ("A", "B")}
    seen = set()
    totals = {variant: {"n": 0, "facts": 0, "grounded": 0, "next": 0, "all_three": 0}
              for variant in ("template", "model")}
    for row in review["rows"]:
        pair = (row["id"], row["label"])
        values = [row[name] for name in CRITERIA]
        if pair not in expected or pair in seen or not row["comment"].strip():
            raise ValueError(f"Unknown, repeated or undocumented review: {pair}")
        if any(type(value) is not int or value not in (0, 1) for value in values):
            raise ValueError(f"Scores must be 0 or 1: {pair}")
        seen.add(pair)
        total = totals[key[pair[0]][pair[1]]]
        total["n"] += 1
        for name, value in zip(CRITERIA, values):
            total[name] += value
        total["all_three"] += all(value == 1 for value in values)
    if seen != expected:
        raise ValueError(f"Missing pairs: {expected - seen}")
    print(json.dumps(totals, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
