"""Run one completion for each synthetic card using only a local llama.cpp server."""
import argparse
import json
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from evaluate import HERE, read_cases

URL = "http://127.0.0.1:18796/v1/chat/completions"
MODEL = "Qwen2.5-0.5B-Instruct-Q4_K_M"
PARAMETERS = {"temperature": 0.0, "seed": 42, "max_tokens": 180, "response_format": {"type": "json_object"}}
SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["review", "normal", "unknown"]},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"}
    },
    "required": ["decision", "evidence", "summary"],
    "additionalProperties": False
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--schema", action="store_true", help="Enforce the three allowed class labels.")
    args = parser.parse_args()
    prompt = (HERE / "protocol.txt").read_text()
    parameters = PARAMETERS.copy()
    if args.schema:
        prompt = prompt.rsplit("\n\n", 1)[0] + (
            "\n\nВыбери одно значение поля decision из трёх указанных классов. "
            "В evidence перечисли имена полей карточки, необходимые для вывода. "
            "В summary напиши одно короткое предложение по-русски."
        )
        parameters["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "triage", "strict": True, "schema": SCHEMA
        }}
    client = build_opener(ProxyHandler({}))
    with args.output.open("x", encoding="utf-8") as target:
        for case in read_cases():
            observation = {"kind": case["kind"], "observation": case["observation"]}
            payload = {**parameters, "model": MODEL, "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(observation, ensure_ascii=False)}
            ]}
            request = Request(URL, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            start = time.monotonic()
            with client.open(request, timeout=180) as stream:
                response = json.load(stream)
            row = {"id": case["id"], "text": response["choices"][0]["message"]["content"],
                   "finish_reason": response["choices"][0]["finish_reason"], "usage": response.get("usage"),
                   "seconds": round(time.monotonic() - start, 3)}
            target.write(json.dumps(row, ensure_ascii=False) + "\n")
            target.flush()
            print(f"{row['id']}  {row['seconds']} s", flush=True)


if __name__ == "__main__":
    main()
