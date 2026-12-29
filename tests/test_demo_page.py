"""以 node 驗證前端確實在 Python 解析原始答案時標記的位置顯示按鈕。"""

import json
import random
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_markers import DELETION, EXEMPTION, GRAMMAR

from demo.app import DEMO_JSON, create_app
from showreceipts import Passage, ShowReceiptsConfig, postprocess
from showreceipts.markers import _ends_url, resolve

INDEX = Path(__file__).parents[1] / "demo" / "index.html"
NODE = shutil.which("node")
TOKENS = [
    "`", "``", "```", "~~~", "\n", "\n\n", "\r", "\u2028", "> ", "1. ", "١. ", "- ", "    ", "\\", "\x1c", "\ufeff",
    "http://x.com/a", "https://y.org", "](https://z.com/", "<https://w.com/", "(", ")", "<", ">", "，", "。", "“",
    "–", "·", "＄", "｡", "\U00016fe2", "王", "甲", "\ue000", "\U000f0000", " ", " [1]", " [2]", "[3]", " [1-2]", " [9]",
]  # fmt: skip

_SCRIPT = """
%s
const cp = (s, i) => Array.from(s.slice(0, i)).length;
const answers = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(answers.map(([text, spans]) => citationMarkers(text, spans)
  .map(({ start, end, n }) => [cp(text, start), cp(text, end), n]))));
"""


def _port() -> str:
    found = re.search(r"function citationMarkers\(.*?\n}", INDEX.read_text(encoding="utf-8"), re.S)
    assert found
    return found[0]


def _node(script: str, payload: object) -> object:
    run = subprocess.run([NODE, "-e", script], input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


def test_demo_page_never_assigns_inner_html() -> None:
    # 答案與 Passage 內容來自模型與上傳檔，一律以文字節點放入（`el()`）。
    assert "innerHTML" not in INDEX.read_text(encoding="utf-8")


def _cases() -> list[tuple[str, str, int, int]]:
    tables = [(example, raw, n, base) for example, raw, n, base, *_ in GRAMMAR + DELETION + EXEMPTION]
    rng = random.Random(0)
    generated = ["".join(rng.choices(TOKENS, k=rng.randint(1, 25))) for _ in range(3000)]
    return tables + [(f"random-{i}", raw, 3, 1) for i, raw in enumerate(generated)]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_demo_page_citation_markers_found_where_python_wrote_them() -> None:
    answers, expected = [], []
    for example, raw, n, base in _cases():
        passages = [Passage(id=f"P{k}", text=f"text {k}", source="doc.md") for k in range(1, n + 1)]
        cited = postprocess(raw, passages, config=ShowReceiptsConfig(input_marker_base=base))
        resolved = resolve(raw, dict(enumerate(passages, base)))
        answers.append([cited.answer, resolved.marker_spans])
        spans = [[s, e, int(cited.answer[s + 1 : e - 1])] for s, e in resolved.marker_spans]
        expected.append((example, cited.answer, spans))

    found = _node(_SCRIPT % _port(), answers)

    mismatches = [
        (ex, text, spans, got) for (ex, text, spans), got in zip(expected, found, strict=True) if spans != got
    ]
    assert mismatches == []


def test_demo_page_bare_url_ends_at_whitespace_and_wide_punctuation() -> None:
    for code in range(sys.maxunicode + 1):
        char = chr(code)
        punctuation = unicodedata.category(char).startswith("P") and unicodedata.east_asian_width(char) in ("F", "W")
        assert _ends_url(char) == (char.isspace() or punctuation or char in "“”‘’…—～")


def test_demo_page_uses_original_positions_when_deletion_exposes_a_fence(fake_generator) -> None:
    # 刪 [9] 之後，重掃答案會誤以為 [1] 在程式碼內。
    fake_generator.reply = "[9]```\n😀原文 [1]"
    client = TestClient(create_app(generator=fake_generator))
    body = {"question": "q", "passages": [{"id": "p", "text": "原文", "source": "s"}]}
    assert DEMO_JSON in client.get("/").text
    response = client.post("/answer", json=body, headers={"accept": DEMO_JSON})
    assert response.headers["content-type"] == DEMO_JSON
    result = response.json()
    assert result.pop("marker_spans") == [[8, 11]]
    assert len(fake_generator.calls) == 1
    assert result == client.post("/answer", json=body).json()
