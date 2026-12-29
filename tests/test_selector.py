"""select：總字數沒超過預算就原樣回傳；超過時以字元 bigram BM25 挑段，回傳時恢復原本順序。"""

from pathlib import Path

import pytest

from showreceipts import Passage, select, split

LUMEN_MD = Path(__file__).parents[1] / "data" / "lumen.md"

FEE = Passage(id="fee", text="年費每年新臺幣四千五百元整。", source="lumen.md")
INSURANCE = Passage(id="insurance", text="保費一次付清可享回饋。", source="lumen.md")
HOLIDAY = Passage(id="holiday", text="假日刷不限通路可享回饋。", source="lumen.md")
SWITCH = Passage(id="switch", text="保費回饋：切換假日刷最高。", source="lumen.md")


def _passage(pid: str, text: str) -> Passage:
    return Passage(id=pid, text=text, source="lumen.md")


def test_select_within_budget_returns_passages_unchanged() -> None:
    passages = [_passage("b", "年費每年 NT$4,500。"), _passage("a", "保費享 1.3% 回饋。"), _passage("b", "重複的 ID。")]

    selected = select("保費回饋多少？", passages, sum(len(p.text) for p in passages))

    assert selected == passages


def test_select_over_budget_keeps_most_relevant_in_original_order() -> None:
    passages = [FEE, INSURANCE, HOLIDAY, SWITCH]

    selected = select("保費回饋多少？", passages, len(INSURANCE.text) + len(SWITCH.text))

    assert selected == [INSURANCE, SWITCH]


def test_select_over_budget_question_matching_only_locator_scores_above_unrelated() -> None:
    fee = Passage(id="fee", text="正卡每卡每年新臺幣四千五百元。", source="lumen.md", locator="二、年費辦法")
    design = Passage(id="design", text="卡面設計共有三款可選。", source="lumen.md", locator="一、卡片介紹")

    assert select("年費多少？", [design, fee], len(fee.text)) == [fee]


def test_select_split_markdown_over_budget_keeps_section_named_by_question() -> None:
    passages = split(LUMEN_MD)

    selected = select("年費多少？", passages, 200)

    assert "二、年費辦法" in [p.locator for p in selected]


def test_select_skips_passage_too_long_for_budget_and_tries_next() -> None:
    long_switch = SWITCH.model_copy(update={"text": SWITCH.text * 4})
    passages = [FEE, INSURANCE, HOLIDAY, long_switch]

    selected = select("保費回饋多少？", passages, 24)

    assert selected == [INSURANCE, HOLIDAY]


def test_select_equal_scores_keep_earlier_passage_every_time() -> None:
    twins = [_passage(f"p{i}", "切換假日刷可享回饋。") for i in range(4)]

    results = [select("假日刷回饋", twins, len(twins[0].text) * 2) for _ in range(3)]

    assert results == [twins[:2]] * 3


FIRST = _passage("a", "年費四千五。")
OTHER = _passage("b", "保費回饋說明。")
LATER_DUPLICATE = _passage("a", "保費回饋保費回饋。")


def test_select_duplicate_id_counted_once_toward_budget_returns_passages_unchanged() -> None:
    passages = [FIRST, OTHER, LATER_DUPLICATE]

    assert select("保費回饋", passages, len(FIRST.text) + len(OTHER.text)) == passages


def test_select_over_budget_only_first_occurrence_of_duplicate_id_competes() -> None:
    selected = select("保費回饋", [FIRST, OTHER, LATER_DUPLICATE], len(OTHER.text))

    assert selected == [OTHER]


def test_select_over_budget_drops_later_duplicates_and_stays_within_budget() -> None:
    passages = [FIRST, OTHER, LATER_DUPLICATE]

    selected = select("年費", passages, len(FIRST.text) + len(OTHER.text) - 1)

    assert selected == [FIRST]


def test_select_negative_budget_raises() -> None:
    with pytest.raises(ValueError, match="budget"):
        select("保費", [FEE], -1)


@pytest.mark.parametrize("question", ["aa", "aa " + "".join(chr(0x4E00 + i) for i in range(80))])
def test_select_overlapping_bigrams_counted_for_short_and_long_questions(question: str) -> None:
    a = _passage("a", "aaab")
    b = _passage("b", "aaaa")
    assert select(question, [a, b], 4) == [b]


def test_select_single_character_requires_whole_word() -> None:
    embedded = _passage("embedded", "正卡")
    isolated = _passage("isolated", "卡！")
    assert select("卡", [embedded, isolated], 2) == [isolated]


def test_select_identical_text_keeps_separate_ids_and_updates_when_edited() -> None:
    passages = [_passage(str(i), "正卡年費") for i in range(3)]
    assert select("年費", passages, 8) == passages[:2]
    passages[0].text = "一般消費"
    assert select("年費", passages, 8) == passages[1:]


def test_select_counts_locator_and_body_separately_without_crossing_the_boundary() -> None:
    # 跨過標題與內文的「年費」不算命中。內文重複時，標題仍參與計分。
    a = Passage(id="a", source="s", locator="年", text="費用")
    b = Passage(id="b", source="s", locator="年費", text="費用")
    assert select("年費", [a, b], budget=2) == [b]
    c = Passage(id="c", source="s", locator="年", text="年費")
    assert select("年費", [a, c], budget=2) == [c]


def test_select_long_question_keeps_repeated_terms_and_locator_scores_consistent() -> None:
    passages = [
        Passage(id="1", source="doc", locator="年費", text="正卡年費"),
        Passage(id="2", source="doc", locator="年費", text="消費回饋"),
        Passage(id="3", source="doc", locator="優惠", text="年費年費"),
        Passage(id="4", source="doc", locator="優惠", text="其他資訊"),
    ]
    question = "正卡 年費 消費 回饋 正卡 年費"
    padding = "".join(chr(0xAC00 + i) for i in range(1000))
    for budget in (4, 8, 12):
        assert select(f"{padding} {question}", passages, budget) == select(question, passages, budget)


def test_select_question_without_terms_keeps_a_stable_order_under_budget() -> None:
    assert select(" ？？！ ", [FEE, HOLIDAY, SWITCH], len(FEE.text)) == [FEE]
