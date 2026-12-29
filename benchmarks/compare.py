"""同一套離線案例比較兩份原始碼。計時之外另比對完整輸出的雜湊。"""

import argparse
import hashlib
import importlib.util
import io
import json
import statistics
import sys
import timeit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STRESS = {"offline/bulk", "postprocess/32768 passages"}


def load(name, root):
    """用不同的套件名稱載入兩份原始碼，套件內都使用相對 import。"""
    path = root.resolve() / "src/showreceipts/__init__.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def word_document():
    from docx import Document

    doc = Document()
    for i in range(20):
        doc.add_heading(f"方案 {i}", level=1)
        for j in range(20):
            doc.add_paragraph(f"方案 {i} 第 {j} 項，正卡年費 4,500 元，消費回饋 0.3%。")
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue(), "plans.docx"


def cases(sr, quick, word):
    sample = ROOT / "data" / "lumen.md"
    doc = (sample.read_bytes(), sample.name)
    query = "Lumen 卡正卡年費多少？一般消費回饋多少？"
    raw = "正卡年費為 NT$4,500 [4]。一般消費享 0.3% 回饋 [11, 99]。"
    passages = sr.split(doc)
    long_doc = (doc[0] * 100, sample.name)
    varied = (b"".join(doc[0].replace(b"# ", f"# {i} ".encode()) for i in range(100)), sample.name)
    candidates = [p.model_copy(update={"id": str(i)}) for i, p in enumerate(passages * 100)]
    unique = ("".join(f"方案 {i} {p.text}\n\n" for i, p in enumerate(passages * 100)).encode(), "plans.txt")
    repeated = "正卡年費為 NT$4,500 [4]。一般消費享 0.3% 回饋 [11]。" * 1000

    rows = ("".join(f"{i:05} 費用 500 元。\n" for i in range(25000)).encode(), "fees.txt")
    summary = "".join(f"費用 500 元 [{i}-{i + 99}]。" for i in range(1, 24001, 100))

    def bulk():
        parts = sr.split(rows, target_chars=16)
        chosen = sr.select("費用", parts, budget=24000 * 15)
        return sr.answer("費用", chosen, lambda system, user: summary)

    def offline(document=doc, question=query, reply=raw):
        return sr.answer(question, sr.select(question, sr.split(document)), lambda system, user: reply)

    long_question = "".join(chr(0x4E00 + i) for i in range(2500)) + query
    nested = "年費 " + "[" * 2500 + "[99]" + "1]" * 2500 + "。"
    cases = {
        "split/lumen": lambda: sr.split(doc),
        "split/100x": lambda: sr.split(long_doc),
        "select/1500": lambda: sr.select(query, candidates),
        "offline/100x": lambda: offline(long_doc),
        "offline/100 varied": lambda: offline(varied),
        "postprocess/lumen": lambda: sr.postprocess(raw, passages),
        "offline/lumen": offline,
        "postprocess/2000 sentences": lambda: sr.postprocess(repeated, passages),
        "offline/unique text": lambda: offline(unique),
        "offline/long question": lambda: offline(unique, question=long_question),
        "offline/nested markers": lambda: offline(reply=nested),
    }
    if word:
        cases["offline/docx"] = lambda: offline(word)
    if not quick:
        corpus = [sr.Passage(id=str(i), text=f"第 {i} 筆，每年收費 500 元。", source="fees") for i in range(32768)]
        ranges = "".join(f"每年收費 500 元 [{n}-{n + 1}]。" for n in range(1, 2049, 2))
        cases["postprocess/32768 passages"] = lambda: sr.postprocess(ranges, corpus)
        cases["offline/bulk"] = bulk
    return cases


def compare(name, calls, rounds):
    # 計時前各執行一次，校驗結果，同時估算每輪重複次數。
    digests, durations = [], []
    for call in calls:
        start = timeit.default_timer()
        result = call()
        durations.append(timeit.default_timer() - start)
        if name == "offline/bulk" and (len(result.citations) != 24000 or not result.quality_report):
            raise RuntimeError("大量引用案例不完整")
        data = json.dumps(result, default=lambda v: v.model_dump(mode="json"), ensure_ascii=False).encode()
        digests.append(hashlib.sha256(data).hexdigest())
        del data, result
    if digests[0] != digests[1]:
        raise SystemExit(f"{name} 輸出不同")
    count = max(1, min(10000, int(0.05 / max(durations))))
    timers = [timeit.Timer(call) for call in calls]
    timings = [[], []]
    for i in range(3 if name in STRESS else rounds):
        for n in (0, 1) if i % 2 == 0 else (1, 0):
            timings[n].append(timers[n].timeit(count) * 1000 / count)
    old, new = map(statistics.median, timings)
    wins = sum(b < a for a, b in zip(*timings, strict=True))
    print(f"{name:32} {old:10.4f} ms → {new:10.4f} ms  {old / new:7.2f}x  {wins}/{len(timings[0])}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="略過兩組需要數分鐘的大量引用案例")
    parser.add_argument("--docx", action="store_true", help="加入 Word 文件，需安裝 docx extra")
    parser.add_argument("--rounds", type=int, default=10, help="一般案例的量測輪數，預設 10")
    parser.add_argument("baseline", type=Path, help="原版本目錄（含 src/）")
    args = parser.parse_args()
    if not (args.baseline / "src/showreceipts").is_dir() or args.rounds < 1:
        parser.error("請提供原版本目錄，輪數至少為 1")
    word = word_document() if args.docx else None
    before = cases(load("baseline", args.baseline), args.quick, word)
    after = cases(load("current", ROOT), args.quick, word)
    for name in before:
        compare(name, [before[name], after[name]], args.rounds)
