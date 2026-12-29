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
    terms = {t: i for i, t in enumerate(dict.fromkeys(_BIGRAM.findall(question.casefold())))}
    if not terms:
        return [0.0] * len(passages)
    # 長問題一次統計全部詞頻。相同字元組成的 bigram 須計入重疊（aaa 有兩次 aa）。
    tokenize = len(terms) > 64 or any(len(t) == 2 and t[0] == t[1] for t in terms)

    # 標題與內文由換行隔開，詞不會跨界。各自統計，讓相同內文與相同標題都能在這次查詢內重用。
    @lru_cache
    def frequencies(text: str) -> tuple[int, dict[str, int]]:
        text = text.casefold()
        if tokenize:
            tokens = _BIGRAM.findall(text)
            return len(tokens), Counter(t for t in tokens if t in terms)
        words = _WORD.findall(text)
        length = sum(len(word) - 1 or 1 for word in words)
        return length, {t: words.count(t) if len(t) == 1 else text.count(t) for t in terms if t in text}

    @lru_cache
    def document(locator: str, text: str) -> tuple[int, dict[str, int]]:
        size, body = frequencies(text)
        extra, title = frequencies(locator)
        # 長問題只走訪段落裡命中的詞，仍依查詢順序加總以維持浮點結果。
        matches = sorted(body.keys() | title.keys(), key=terms.__getitem__) if tokenize else terms
        counts = {t: n for t in matches if (n := body.get(t, 0) + title.get(t, 0))}
        return size + extra, counts

    docs = [document(p.locator, p.text) for p in passages]
    size = len(docs)
    avg = sum(length for length, _ in docs) / size or 1.0
    df = Counter(t for _, counts in docs for t in counts)
    idf = {t: math.log(1 + (size - n + 0.5) / (n + 0.5)) for t, n in df.items()}
    scores = []
    for length, counts in docs:
        norm = _K1 * (1 - _B + _B * length / avg)
        scores.append(sum(idf[t] * freq * (_K1 + 1) / (freq + norm) for t, freq in counts.items()))
    return scores
