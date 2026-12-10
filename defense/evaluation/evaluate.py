"""Recompute paired triage metrics from synthetic cards and saved answers."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABELS = ("review", "normal", "unknown")
SET_HASH = "07b3d89d4e537207c8272fc6ffd1910d0629d0ef33cc3d1dcdcaffa9cdd39b80"


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def read_cases():
    path = HERE / "cases.jsonl"
    if hashlib.sha256(path.read_bytes()).hexdigest() != SET_HASH:
        raise ValueError("Golden set differs from the frozen version")
    cases = lines(path)
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Duplicate case ID")
    for case in cases:
        if case["gold"] not in LABELS or not set(case["evidence"]) <= case["observation"].keys():
            raise ValueError(f"Invalid annotation: {case['id']}")
    return cases


def template(kind, obs):
    """Reusable diagnostic rules; this function sees only the observation."""
    if obs.get("age_min") is None or obs["age_min"] > 5:
        return "unknown", ["age_min"]
    if kind == "disk":
        fields = ["used_pct", "inode_pct"]
        high = [key for key in fields if obs.get(key) is not None and obs[key] >= 90]
        missing = [key for key in fields if obs.get(key) is None]
        if high:
            return "review", high
        if missing:
            return "unknown", missing
        return "normal", fields
    if kind == "systemd":
        if obs.get("probe") == "fail":
            return "review", ["probe"]
        if obs.get("expected") not in ("active", "inactive"):
            return "unknown", ["expected"]
        if obs.get("state") not in ("active", "inactive", "failed"):
            return "unknown", ["state"]
        fields = ["state", "expected"]
        if obs["state"] != obs["expected"]:
            return "review", fields
        if obs["state"] == "inactive":
            return "normal", fields
        if obs.get("probe") == "ok":
            return "normal", fields + ["probe"]
        return "unknown", ["probe"]
    if kind == "docker":
        if obs.get("health") == "unhealthy":
            return "review", ["health"]
        if obs.get("oom_killed") is True:
            return "review", ["oom_killed"]
        if obs.get("role") == "service":
            if obs.get("status") == "exited":
                return "review", ["status", "role"]
            if obs.get("status") == "running" and obs.get("health") == "healthy":
                return "normal", ["status", "role", "health"]
            return "unknown", ["status", "health"]
        if obs.get("role") == "job" and obs.get("status") == "exited":
            if obs.get("exit_code") is None or obs.get("oom_killed") is None:
                return "unknown", ["exit_code", "oom_killed"]
            return ("normal" if obs["exit_code"] == 0 else "review"), [
                "status", "role", "exit_code", "oom_killed"
            ]
        return "unknown", ["role"]
    raise ValueError(f"Unknown kind: {kind}")


def score(cases, predictions):
    correct = grounded = no_extra = valid = 0
    confusion = {label: dict.fromkeys((*LABELS, "invalid"), 0) for label in LABELS}
    errors = []
    for case, (decision, refs) in zip(cases, predictions, strict=True):
        target = case["gold"]
        if decision not in LABELS or not isinstance(refs, list) or not all(isinstance(s, str) for s in refs):
            decision, refs = "invalid", []
        else:
            valid += 1
        confusion[target][decision] += 1
        correct += decision == target
        missing = sorted(set(case["evidence"]) - set(refs))
        invented = sorted(set(refs) - case["observation"].keys())
        grounded += decision == target and not missing and not invented
        no_extra += decision != "invalid" and bool(refs) and not invented
        if decision != target or missing or invented:
            errors.append({"id": case["id"], "expected": target, "actual": decision,
                           "missing_evidence": missing, "unknown_fields": invented})
    return {"n": len(cases), "valid": valid, "correct": correct, "grounded_correct": grounded,
            "only_existing_field_names": no_extra, "confusion": confusion, "errors": errors}


def read_predictions(path, cases):
    rows = lines(path)
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows) or by_id.keys() != {c["id"] for c in cases}:
        raise ValueError("Answer IDs must match the golden set exactly once")
    predictions = []
    for case in cases:
        try:
            answer = json.loads(by_id[case["id"]]["text"])
            predictions.append((answer["decision"], answer["evidence"]))
        except (KeyError, TypeError, json.JSONDecodeError):
            predictions.append(("invalid", []))
    return predictions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers", type=Path, help="Score a custom answer file instead of the two saved runs.")
    args = parser.parse_args()
    cases = read_cases()
    results = {"template": score(cases, [template(c["kind"], c["observation"]) for c in cases])}
    runs = {"custom": args.answers} if args.answers else {
        "json_mode": HERE / "model_answers.jsonl",
        "json_schema": HERE / "schema_answers.jsonl",
    }
    for name, path in runs.items():
        results[name] = score(cases, read_predictions(path, cases))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
