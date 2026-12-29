"""Quality Report：不呼叫模型的字面檢查，只回報、不改動答案。

演算法沿用 Tier 2 的 `src/eval/`（#9 開跑前裁決第 7 條）：句切分、句級字元 3-gram 重疊率、
NUM／DATE 實體的子字串比對，另加 Uncited Sentence。句子以答案中的位置表示，`sentence` 欄位
一律是答案的逐字子字串；Citation Marker 的位置由 `markers.resolve` 提供，不重掃答案，
所以 code 與網址裡的方括號數字不會被當成 marker。
"""

import re
from collections.abc import Sequence
from functools import lru_cache

from .models import Citation, EntityFlag, EntityKind, Passage, QualityReport

SUPPORT_THRESHOLD = 0.15
NGRAM_SIZE = 3

_SENTENCE_BREAK_RE = re.compile(r"(?<=[。！？])|\n+|(?<=[.!?])\s+|\Z")
# 行首清單序號：「1. 」「1.」「2) 」「(1) 」「（1）」「3、」「- 」「* 」「+ 」；序號後緊接數字的不算（「3.8%」）。
_ENUMERATOR_RE = re.compile(r"\s*(?:[(（]\d+[)）]\s*|\d+[.)](?!\d)\s*|\d+、|[-*+](?:\s+|$))")
# 連續的單獨序號會併成一句（「2.\n3.\n4. 回饋」），檢查 Uncited Sentence 時整串去掉。
_ENUMERATORS_RE = re.compile(f"(?:{_ENUMERATOR_RE.pattern})+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
# 「元」不算數量單位，單獨的「4,500」不是實體（Spec 104 的 Lead 裁決）；千分位要整串取，「1,500萬」不能只取「500萬」。
# 不從數字中間開始比對，否則一長串數字會從每個位置重試，變成平方時間。
_NUM_RE = re.compile(r"(?<!\d)(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:億|萬|百萬|千|%|‰)")
_DATE_RES = [
    re.compile(r"民國\s*\d{1,3}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)?"),
    re.compile(r"\d{4}\s*年"),
    re.compile(r"\d{4}-\d{1,2}-\d{1,2}"),
    re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*日"),
    re.compile(r"Q[1-4]\s?\d{4}|\d{4}\s?Q[1-4]"),
]
ENTITY_REASON = "not found in any passage text"

Span = tuple[int, int]


def build_quality_report(
    answer: str,
    citations: Sequence[Citation],
    passages: Sequence[Passage],
    marker_spans: Sequence[Span],
) -> QualityReport:
    """`citations` 與 `passages` 同 Cited Answer；`marker_spans` 是答案中每個 `[n]` 的位置。"""
    analyze = _sentence_analyzer(citations)
    supports, uncited = [], []
    cursor = total_supported = 0
    for index, (start, end) in enumerate(_split_sentences(answer, marker_spans)):
        # 位置改成句內偏移，避免重複解析同一句，同時保留程式碼與網址的豁免判定。
        spans = []
        while cursor < len(marker_spans) and marker_spans[cursor][0] < end:
            left, right = marker_spans[cursor]
            spans.append((left - start, right - start))
            cursor += 1
        sentence = answer[start:end]
        support, numbers = analyze(sentence, tuple(spans))
        supports.append(support)
        total_supported += support["supported"]
        if numbers:
            uncited.append({"sentence": sentence, "sentence_index": index, "numbers": numbers})
    entities = _entities(answer)
    passage_text = "\n".join(p.text for p in passages) if entities else ""
    return QualityReport(
        quality_score=total_supported / len(supports) if supports else 1.0,
        sentence_supports=supports,
        unsupported_entities=[
            EntityFlag(entity=entity, kind=kind, reason=ENTITY_REASON)
            for entity, kind in entities
            if entity not in passage_text
        ],
        uncited_sentences=uncited,
    )


def _split_sentences(text: str, marker_spans: Sequence[Span]) -> list[Span]:
    """Tier 2 的句切分，再做兩項修正；回傳每句在 `text` 中的範圍，併句時連同中間的分隔字元。

    - 句首的 marker 併回前一句（「…元。[1]」）。換行後的 marker 只有在該行沒有其他內容時才併回，
      行首 marker 後面還有內容時，視為那一行自己的 marker。
    - 只有清單序號的片段（「2. 年費…」切出的「2.」）併入下一句。
    """
    marker_end = dict(marker_spans)
    sentences: list[Span] = []
    pos = 0
    enumerator = None
    for brk in _SENTENCE_BREAK_RE.finditer(text):
        start, end = _strip(text, pos, brk.start())
        pos = brk.end()
        if start == end:
            continue
        if sentences and enumerator is None and start in marker_end:
            previous, last = sentences[-1]
            after = start
            while after in marker_end:
                run_end = marker_end[after]
                after = _strip(text, run_end, end)[0]
            if run_end == end or "\n" not in text[last:start]:
                sentences[-1] = (previous, run_end)
                start = after
                if start == end:
                    continue
        if _ENUMERATOR_RE.fullmatch(text, start, end):
            if enumerator is None:
                enumerator = start
            last_number = end
            continue
        sentences.append((start if enumerator is None else enumerator, end))
        enumerator = None
    if enumerator is not None:
        sentences.append((enumerator, last_number))
    return sentences


def _strip(text: str, start: int, end: int) -> Span:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _sentence_analyzer(citations: Sequence[Citation]):
    """快取限當次報告，QualityReport 驗證時仍會為各句建立獨立物件。"""
    by_n = {c.n: c.passage for c in citations}

    @lru_cache
    def passage_grams(n: int) -> set[str]:
        return _ngrams(by_n[n].text)

    @lru_cache
    def analyze(sentence: str, spans: tuple[Span, ...]):
        if not spans:
            prefix = _ENUMERATORS_RE.match(sentence)
            numbers = _NUMBER_RE.findall(sentence, prefix.end() if prefix else 0)
            return {
                "sentence": sentence,
                "supported": False,
                "overlap_score": 0.0,
                "best_match_passage_id": None,
            }, numbers

        cited = {}
        pieces = []
        pos = 0
        for left, right in spans:
            n = int(sentence[left + 1 : right - 1])
            cited[n] = by_n[n]
            pieces.append(sentence[pos:left])
            pos = right
        pieces.append(sentence[pos:])
        content = "".join(pieces).strip()
        grams = _ngrams(content)
        best, best_id = 0, None
        for n, passage in cited.items():
            # 句子少於三字時須比對整段。短句直接找子字串可免建整段的集合。
            if NGRAM_SIZE <= len(content) <= 32 and len(passage.text) <= 1024:
                hits = sum(map(passage.text.__contains__, grams))
            else:
                hits = len(grams & passage_grams(n))
            if hits > best:
                best, best_id = hits, passage.id
                if best == len(grams):
                    break
        overlap = best / len(grams) if grams else 0.0
        supported = overlap >= SUPPORT_THRESHOLD
        return {
            "sentence": sentence,
            "supported": supported,
            "best_match_passage_id": best_id if supported else None,
            "overlap_score": round(overlap, 4),
        }, []

    return analyze


def _ngrams(text: str) -> set[str]:
    if len(text) < NGRAM_SIZE:
        return {text} if text else set()
    return {text[i : i + NGRAM_SIZE] for i in range(len(text) - NGRAM_SIZE + 1)}


def _entities(text: str) -> list[tuple[str, EntityKind]]:
    """NUM 在前、DATE 在後，同類依出現順序，同一字串只列一次。

    DATE 的各式樣互相重疊時（「民國115年1月1日」含「1月1日」）取最左、最長的那個。
    """
    if not any(c in text for c in "億萬千%‰年月日-Q"):
        return []
    dates: list[re.Match[str]] = []
    candidates = sorted((m for r in _DATE_RES for m in r.finditer(text)), key=lambda m: (m.start(), -m.end()))
    for m in candidates:
        if not dates or m.start() >= dates[-1].end():
            dates.append(m)
    found = [(m[0], EntityKind.NUM) for m in _NUM_RE.finditer(text)] + [(m[0], EntityKind.DATE) for m in dates]
    return list(dict.fromkeys(found))
