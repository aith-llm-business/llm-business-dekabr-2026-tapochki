"""Поиск по текстам и гибридный поиск с проверкой дат редакций."""
import math
import re
from collections import Counter
from datetime import date, datetime
from functools import lru_cache

import rag


def search(question, k=2):
    """Ранжируем только тексты фрагментов, сохраняя исходный порядок при равенстве."""
    texts = [chunk["text"] for chunk in rag.CHUNKS]
    query, vectors = rag.vectors(question, texts)
    scores = [rag.cosine(query, vector) for vector in vectors]
    return rag.ranked(rag.CHUNKS, scores, k, metric="cos")


def terms(text):
    # Короткая основа сближает падежные формы. Цифры не обрезаем.
    tokens = re.findall(r"[а-яa-z]{3,}|\d+", text.lower().replace("ё", "е"))
    return {t[:5] if t.isalpha() else t for t in tokens}


def month_at(text):
    year = re.search(r"\b(20\d{2})\b", text)
    for i, stem in enumerate("январ феврал март апрел ма[йея] июн июл август сентябр октябр ноябр декабр".split(), 1):
        if year and re.search(r"\b" + stem, text.lower()):
            return date(int(year[1]), i, 1)
    return date(2026, 12, 14) if not year else None


def version(title, when):
    match = re.search(r"с (\d\d\.\d\d\.\d{4})(?: по (\d\d\.\d\d\.\d{4}))?", title)
    if not match or not when:
        return 0
    start, end = [datetime.strptime(s, "%d.%m.%Y").date() if s else date.max for s in match.groups()]
    return 1 if start <= when <= end else -1


@lru_cache(maxsize=1)
def index():
    chunks, words, df = [], [], Counter()
    for c in rag.CHUNKS:
        title = " · ".join(filter(None, (c["title"], *rag.METADATA[c["id"]])))
        chunks.append(dict(c, title=title))
        tokens = terms(title + " " + c["text"])
        words.append(tokens)
        df.update(tokens)
    return chunks, words, {w: math.log((len(chunks) + 1) / n) for w, n in df.items()}


def hybrid(question, k=2):
    chunks, words, idf = index()
    query, vectors = rag.vectors(question, [c["text"] for c in chunks])
    keys, when = terms(question), month_at(question)
    weight = sum(idf.get(t, 0) for t in keys) or 1
    scores = []
    for c, vec, tokens in zip(chunks, vectors, words, strict=True):
        lexical = sum(idf[t] for t in keys & tokens) / weight
        active = version(rag.METADATA[c["id"]][0], when)
        scores.append(rag.cosine(query, vec) + .4 * lexical + .16 * active)
    return rag.ranked(chunks, scores, k, metric="hybrid")


METHODS = {"Гибридный поиск": hybrid}
