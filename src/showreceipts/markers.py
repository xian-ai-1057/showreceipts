"""Citation Marker 處理：把 marker 群組正規化成逐一的 `[n]`，依首次出現順序重編號，刪除 Fabricated Marker。

fenced code（與 splitter 共用）、inline code、連結網址、純網址裡的方括號數字原樣保留。
刪除 marker 可能改變豁免區。用 resolve 回傳的 marker_spans，不重掃處理後的答案。
內部以答案裡沒有的私用區字元暫代方括號；不能假設答案不含私用區，台灣 Big5 的造字就對應到這裡。
"""

import itertools
import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Mapping, Sequence
from functools import lru_cache
from typing import NamedTuple

from .models import Passage

_GROUP_CHARS = r" \t,，、\-–~～"
_GROUP_RE = re.compile(rf"\[(?=[{_GROUP_CHARS}]*\d)[\d{_GROUP_CHARS}]+\]")
_ITEM_SPLIT_RE = re.compile(r"[,，、]")
_RANGE_RE = re.compile(r"(\d+)[ \t]*[-–~～][ \t]*(\d+)")
_MAX_DIGITS = 9
_SPACES = " \t"
_PUNCTUATION = frozenset("，。、；：！？）」』,.;:!?)")
# CommonMark：反引號 fence 那一行不能再有反引號。縮排不限，寧可多豁免。fence 可接在引言符號 `>` 與
# 清單符號之後（容器區塊）；group 1 是 fence。
_CONTAINER_PREFIX = r"[ \t]*(?:>[ \t]*|(?:[-*+]|\d{1,9}[.)])[ \t]+)*"
FENCE_OPEN_RE = re.compile(rf"^{_CONTAINER_PREFIX}(`{{3,}}(?=[^`\n]*$)|~{{3,}})", re.M)
# inline code 由等長的反引號串收尾，可跨行但不跨空行（段落邊界）；跳脫的 \` 不能開頭。
_NOT_BLANK_LINE = r"(?!\n[ \t\r]*\n)."
_INLINE_CODE_RE = re.compile(rf"(?<![`\\])(`+)(?!`)(?:{_NOT_BLANK_LINE})+?(?<!`)\1(?!`)", re.S)
# Markdown 連結 `](…)` 與 autolink `<…>` 的網址不是純網址，由連結語法的括號收尾（CommonMark）。
_LINK_URL_RE = re.compile(
    r"(?<=\]\()https?://(?:[^\s()]|\([^\s()]*\))*(?=[\s)])"
    r"|(?<=<)https?://[^\s<>]*(?=>)"
)
_URL_START_RE = re.compile(r"https?://")
# 全形標點是東亞寬度 F、W 的標點，再加上中文排版占一字寬、Unicode 卻歸為寬度 A 的 `“”‘’…—`，
# 以及歸為符號的 `～`。
_FULLWIDTH_EXTRA = frozenset("“”‘’…—～")


class Resolved(NamedTuple):
    answer: str
    cited: list[Passage]
    fabricated: list[str]
    marker_spans: list[tuple[int, int]]


def resolve(text: str, numbering: Mapping[int, Passage] | Sequence[Passage], *, base: int = 0) -> Resolved:
    """按首次引用順序編號，僅改寫豁免區之間的群組，回傳處理後的答案及每個標記的位置。"""
    opening, closing, deleted = _unused_private_use_chars(text)
    if "[" not in text or "]" not in text:
        return Resolved(text, [], [], [])
    cited: list[Passage] = []
    display: dict[str, str] = {}
    fabricated: dict[str, None] = {}
    # 連續位置可直接用 range。外部傳入稀疏編號表時才需要排序。
    positions = numbering.keys() if isinstance(numbering, Mapping) else range(len(numbering))
    keys = positions if isinstance(positions, range) else sorted(positions)

    def marker(passage: Passage) -> str:
        if passage.id not in display:
            cited.append(passage)
            display[passage.id] = f"{opening}{len(cited)}{closing}"
        return display[passage.id]

    @lru_cache
    def group(raw: str) -> str:
        written = []
        for item in _ITEM_SPLIT_RE.split(raw[1:-1]):
            item = item.strip(_SPACES)
            if not item:
                continue
            if item.isdecimal():
                n = _to_int(item) - base
                if n != math.inf and n in positions:
                    written.append(marker(numbering[n]))
                    continue
            elif match := _RANGE_RE.fullmatch(item):
                low, high = _to_int(match[1]) - base, _to_int(match[2]) - base
                # 只展開實際存在的編號，避免模型給的範圍過大。
                hits = keys[bisect_left(keys, low) : bisect_right(keys, high)]
                written.extend(marker(numbering[k]) for k in hits)
                if hits and len(hits) == high - low + 1:
                    continue
            fabricated.setdefault(raw)
        return "".join(written) or deleted

    pieces = []
    pos = 0
    for start, end in itertools.chain(_exempt_spans(text), [(len(text), len(text))]):
        part = text[pos:start]
        if "[" in part:
            part = _GROUP_RE.sub(lambda m: group(m[0]), part)
            if deleted in part:
                part = _remove_invalid(part, deleted, fabricated)
        pieces.extend((part, text[start:end]))
        pos = end
    # 私用區暫代符號與方括號同長，換回方括號不會移動位置。
    written = "".join(pieces)
    spans = [m.span() for m in re.finditer(rf"{opening}\d+{closing}", written)]
    return Resolved(written.replace(opening, "[").replace(closing, "]"), cited, list(fabricated), spans)


def _remove_invalid(text: str, deleted: str, fabricated: dict[str, None]) -> str:
    # 合併相連的刪除位置與空白，標點前全刪，兩側都有空白時只留第一字。
    cleanup = re.compile(rf"(?<![ \t])[ \t]*{deleted}[ \t{deleted}]*").sub

    def spaces(match: re.Match[str]) -> str:
        if match.string[match.end() : match.end() + 1] in _PUNCTUATION:
            return ""
        run = match[0].strip(deleted)
        return run[:1] if deleted in run else run

    text = cleanup(spaces, text)
    if not _GROUP_RE.search(text):
        return text
    # 刪除後才拼出的群組不算引用。從內向外收合，保留原本由左至右的刪除順序。
    pieces, opens = [], []
    for part in re.split(r"([\[\]])", text):
        if part == "[":
            opens.append(len(pieces))
        pieces.append(part)
        if part == "]" and opens:
            start = opens.pop()
            group = cleanup(spaces, "".join(pieces[start:]))
            if _GROUP_RE.fullmatch(group):
                fabricated.setdefault(group)
                pieces[start:] = [deleted]
            else:
                opens.clear()  # 外層包含未刪除的方括號，不可能拼成數字群組。
    return cleanup(spaces, "".join(pieces))


def _exempt_spans(text: str) -> list[tuple[int, int]]:
    """依序找 fenced code block、inline code、連結網址、純網址，後一種只在前面找到的範圍之外找。"""
    spans = fenced_code(text)
    for prefix, pattern in (("`", _INLINE_CODE_RE), ("http", _LINK_URL_RE)):
        if prefix in text:
            spans = sorted(spans + [m.span() for a, b in gaps(spans, len(text)) for m in pattern.finditer(text, a, b)])
    if "http" in text:
        spans = sorted(spans + [url for a, b in gaps(spans, len(text)) for url in _bare_urls(text, a, b)])
    return spans


def gaps(spans: Sequence[tuple[int, int]], length: int) -> Iterator[tuple[int, int]]:
    pos = 0
    for start, end in spans:
        yield pos, start
        pos = end
    yield pos, length


@lru_cache
def _fence_close(quotes: int, char: str, width: int) -> re.Pattern[str]:
    return re.compile(rf"^[ \t]*(?:>[ \t]*){{{quotes}}}{char}{{{width},}}[ \t\r]*$", re.M)


def fenced_code(text: str) -> list[tuple[int, int]]:
    """收尾行的引言層數和 fence 字元須相同，長度不可短於開頭。"""
    if "```" not in text and "~~~" not in text:
        return []
    blocks = []
    end = 0
    while opening := FENCE_OPEN_RE.search(text, end):
        fence = opening[1]
        close = _fence_close(opening[0].count(">"), fence[0], len(fence))
        closing = close.search(text, opening.end())
        end = closing.end() if closing else len(text)
        blocks.append((opening.start(), end))
    return blocks


def _bare_urls(text: str, start: int, end: int) -> list[tuple[int, int]]:
    urls = []
    while m := _URL_START_RE.search(text, start, end):
        pos = m.end()
        while pos < end and not _ends_url(text[pos]):
            pos += 1
        urls.append((m.start(), pos))
        start = pos
    return urls


def _ends_url(char: str) -> bool:
    if char.isspace() or char in _FULLWIDTH_EXTRA:
        return True
    fullwidth = unicodedata.east_asian_width(char) in ("F", "W")
    return fullwidth and unicodedata.category(char).startswith("P")


def _unused_private_use_chars(text: str) -> list[str]:
    if not any(c in text for c in "\ue000\ue001\ue002"):
        return list("\ue000\ue001\ue002")
    present = set(text)
    private_use = itertools.chain(range(0xE000, 0xF900), range(0xF0000, 0x110000))
    unused = list(itertools.islice((c for c in map(chr, private_use) if c not in present), 3))
    if len(unused) < 3:
        raise ValueError("answer uses almost every private-use character; no placeholder is left")
    return unused


def _to_int(digits: str) -> int | float:
    # 前導零不算位數。超長數字不轉 int：視為無限大，也避開 int() 的位數上限。
    if len(digits) <= _MAX_DIGITS:
        return int(digits)
    significant = "".join(str(unicodedata.decimal(d)) for d in digits).lstrip("0")
    return math.inf if len(significant) > _MAX_DIGITS else int(significant or "0")
