"""在字數預算內依問題挑段，BM25 同時計入 Locator，回傳順序沿用原始清單。"""

import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from functools import lru_cache

from .models import Passage
from .passages import dedupe

Selector = Callable[[str, Sequence[Passage], int], list[Passage]]

_K1 = 1.5
_B = 0.75
# 連續的字母、數字、漢字取重疊的字元 bigram；單一字保留。
_WORD = re.compile(r"\w+")
_BIGRAM = re.compile(r"(?=(\w\w|\b\w\b))")


def select(question: str, passages: Sequence[Passage], budget: int = 12000) -> list[Passage]:
    if budget < 0:
        raise ValueError(f"budget must not be negative, got {budget}")
    candidates = dedupe(passages)
    if sum(len(p.text) for p in candidates) <= budget:
        return list(passages)

    scores = _bm25(question, candidates)
    chosen = set()
    for i in sorted(range(len(scores)), key=scores.__getitem__, reverse=True):
        size = len(candidates[i].text)
        if size <= budget:
            chosen.add(i)
            budget -= size
    return [p for i, p in enumerate(candidates) if i in chosen]


def _bm25(question: str, passages: list[Passage]) -> list[float]:
    terms = dict.fromkeys(_BIGRAM.findall(question.casefold()))
    # 長問題一次統計全部詞頻。相同字元組成的 bigram 須計入重疊（aaa 有兩次 aa）。
    tokenize = len(terms) > 64 or any(len(t) == 2 and t[0] == t[1] for t in terms)

    # 僅在這次查詢內重用相同段落的詞頻。保留查詢順序，避免改變浮點加總順序。
    @lru_cache
    def frequencies(text: str) -> tuple[int, dict[str, int]]:
        text = text.casefold()
        if tokenize:
            tokens = _BIGRAM.findall(text)
            counts = Counter(tokens)
            return len(tokens), {t: counts[t] for t in terms if t in counts}
        words = _WORD.findall(text)
        length = sum(len(word) - 1 or 1 for word in words)
        counts = {}
        for term in terms:
            if term in text:
                count = words.count(term) if len(term) == 1 else text.count(term)
                if count:
                    counts[term] = count
        return length, counts

    docs = [frequencies(f"{p.locator}\n{p.text}") for p in passages]
    size = len(docs)
    avg = sum(length for length, _ in docs) / size or 1.0
    df = Counter(t for _, counts in docs for t in counts)
    idf = {t: math.log(1 + (size - n + 0.5) / (n + 0.5)) for t, n in df.items()}
    scores = []
    for length, counts in docs:
        norm = _K1 * (1 - _B + _B * length / avg)
        scores.append(sum(idf[t] * freq * (_K1 + 1) / (freq + norm) for t, freq in counts.items()))
    return scores
