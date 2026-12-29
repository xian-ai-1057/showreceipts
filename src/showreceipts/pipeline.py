"""postprocess 與 answer 的流程；兩者都經由 `_finalize` 把原始答案收成 Cited Answer。"""

import logging
from collections.abc import Mapping, Sequence

from . import markers
from .config import ShowReceiptsConfig
from .generators import Generator
from .models import CITATION_LIST, CitedAnswer, Passage
from .passages import dedupe
from .prompts import _build_prompt
from .quality import build_quality_report

log = logging.getLogger(__name__)


def answer(
    question: str,
    passages: Sequence[Passage],
    generator: Generator,
    *,
    config: ShowReceiptsConfig | None = None,
) -> CitedAnswer:
    return answer_with_spans(question, passages, generator, config)[0]


def answer_with_spans(
    question: str, passages: Sequence[Passage], generator: Generator, config: ShowReceiptsConfig | None
) -> tuple[CitedAnswer, list[tuple[int, int]]]:
    """Demo 需要原始判定的位置，公開 CitedAnswer JSON 仍維持原本的欄位。"""
    if not callable(generator):
        raise TypeError(f"generator must be callable, got {type(generator).__name__}")
    config = config or ShowReceiptsConfig()
    unique = dedupe(passages)
    if not unique:
        log.info("no passages; returning the No-Answer Reply without calling the generator")
        return CitedAnswer(answer=config.no_answer_reply, raw_answer=""), []
    system_prompt, user_prompt = _build_prompt(question, unique, config)
    log.info("calling generator with %d passages", len(unique))
    log.debug("system prompt:\n%s\nuser prompt:\n%s", system_prompt, user_prompt)
    raw_answer = generator(system_prompt, user_prompt)
    if not isinstance(raw_answer, str):
        raise TypeError(f"generator returned {type(raw_answer).__name__}, expected str")
    return _finalize(raw_answer, unique, dict(enumerate(unique, 1)), config)


def postprocess(
    answer_text: str, passages: Sequence[Passage], *, config: ShowReceiptsConfig | None = None
) -> CitedAnswer:
    config = config or ShowReceiptsConfig()
    unique = dedupe(passages)
    if not unique:
        return CitedAnswer(answer=config.no_answer_reply, raw_answer=answer_text)
    if len(unique) != len(passages):
        first = {p.id: p for p in unique}
        passages = [first[p.id] for p in passages]
    numbering = dict(enumerate(passages, config.input_marker_base))
    return _finalize(answer_text, unique, numbering, config)[0]


def _finalize(
    raw_answer: str, passages: list[Passage], numbering: Mapping[int, Passage], config: ShowReceiptsConfig
) -> tuple[CitedAnswer, list[tuple[int, int]]]:
    """`passages` 是去重後的非空清單；`numbering` 把答案中的編號對到其中的 Passage。"""
    resolved = markers.resolve(raw_answer, numbering)
    text = resolved.answer if resolved.answer.strip() else ""
    citations = CITATION_LIST.validate_python({"n": i, "passage": p} for i, p in enumerate(resolved.cited, 1))
    report = None
    if config.enable_quality_report:
        try:
            report = build_quality_report(text, citations, passages, resolved.marker_spans)
        except Exception:
            # Quality Report 只回報、不攔截：建構失敗時照常回傳答案。
            log.warning("quality report failed; returning the answer without it", exc_info=True)
    result = CitedAnswer(
        answer=text,
        raw_answer=raw_answer,
        citations=citations,
        passages=passages,
        fabricated_markers=resolved.fabricated,
        quality_report=report,
    )
    return result, resolved.marker_spans
