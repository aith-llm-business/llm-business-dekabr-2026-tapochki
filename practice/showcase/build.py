"""Сборка автономной страницы из журналов. Никаких внешних запросов."""
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0,str(ROOT))
from bank import review


def build(base, target):
    samples = []
    for suite in ("supervisor","bank"):
        questions = {q["id"]: q["question"] for q in review.rows(ROOT / "eval" / f"{suite}_questions.jsonl")}
        expected = {(q["id"],q["client_id"]): q for q in review.rows(ROOT / "eval" / f"{suite}_answers.jsonl")}
        for r in review.rows(base / f"{suite}-run.jsonl"):
            cid, qid = r["client_id"], r["id"]
            events = json.loads((base / "events" / f"{qid}-{cid}.json").read_text())
            actions = [step["name"][5:] for step in events if step["name"].startswith("tool.")]
            samples.append(dict(r, question=questions[qid], tasks=list(dict.fromkeys(actions)),
                                ok=review.matches(r,expected[qid,cid])))
    assert len(samples)==64
    runs=json.loads((ROOT / "results/04/horizon.json").read_text())
    data={"runs":list(runs.values()),"samples":samples}
    html=(HERE/"page.html").read_text().replace("/*COURSE*/",(HERE/"course-ui.css").read_text())
    target.write_text(html.replace("/*DATA*/",json.dumps(data,ensure_ascii=False).replace("<",r"\u003c")))


if __name__=="__main__":
    build(ROOT/"results/05",ROOT/"results/index.html")
