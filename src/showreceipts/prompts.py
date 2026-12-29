"""預設 prompt 與模板組裝：把問題與 Passage 組成 (system_prompt, user_prompt)。"""

import logging
import re
from collections.abc import Sequence

from .config import ShowReceiptsConfig
from .models import Passage
from .passages import dedupe

DEFAULT_SYSTEM_PROMPT_TEMPLATE = """你是一個嚴謹的問答助理。你會收到使用者問題與多段【參考資料】，每段以 [n] 編號標示。

【作答規則】
1. 只能使用提供的參考資料；不得編造資訊。
2. 每段論述結尾必須標註來源編號，例如 [1] 或 [2][3]。
3. 若同一句話綜合多段資料，依重要性排序列出所有編號。
4. 若參考資料不足以回答問題，明確說「依現有資料無法回答」並指出缺什麼。
5. 使用{language}回答。
6. 不要在回答尾端加入「參考資料」、「來源清單」等清單 — 介面下方會另行顯示。"""

DEFAULT_USER_PROMPT_TEMPLATE = """【參考資料】
{context_blocks}

【使用者問題】
{question}

【回答】"""

_PLACEHOLDER = re.compile(r"\{(\w+)\}")
log = logging.getLogger(__name__)


def build_prompt(
    question: str, passages: Sequence[Passage], config: ShowReceiptsConfig | None = None
) -> tuple[str, str]:
    """`passages` 去重後依給定順序編 1..M，與 answer() 的編號一致。"""
    return _build_prompt(question, dedupe(passages), config or ShowReceiptsConfig())


def _build_prompt(question: str, passages: Sequence[Passage], config: ShowReceiptsConfig) -> tuple[str, str]:
    system = config.system_prompt
    if system is None:
        system = DEFAULT_SYSTEM_PROMPT_TEMPLATE.format(language=config.language)
    block = config.passage_block_template
    user = config.user_prompt_template
    for name, template, required in (
        ("passage_block_template", block, ("n", "text")),
        ("user_prompt_template", user, ("context_blocks", "question")),
    ):
        if template is not None:
            for key in required:
                if "{" + key + "}" not in template:
                    log.warning("%s has no {%s} placeholder", name, key)

    blocks = []
    for n, p in enumerate(passages, 1):
        if block is None:
            locator = f"（{p.locator}）" if p.locator else ""
            blocks.append(f"[{n}] 來源: {p.source}{locator}\n{p.text}\n")
        else:
            blocks.append(_substitute(block, n=str(n), source=p.source, locator=p.locator, text=p.text))
    values = {"context_blocks": "\n".join(blocks), "question": question}
    return system, DEFAULT_USER_PROMPT_TEMPLATE.format(**values) if user is None else _substitute(user, **values)


def _substitute(template: str, **values: str) -> str:
    # 單趟替換，保留未知欄位與 JSON 大括號。
    return _PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), template)
