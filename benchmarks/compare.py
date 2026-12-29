"""同一套離線案例比較兩份原始碼。計時之外另比對完整輸出的雜湊。"""

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import timeit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def measure(quick):
    import showreceipts as sr

    if Path(sr.__file__).resolve().parent.parent != Path(os.environ["PYTHONPATH"]).resolve():
        raise RuntimeError(f"沒有載入指定版本，實際路徑為 {sr.__file__}")
    sample = ROOT / "data" / "lumen.md"
    doc = (sample.read_bytes(), sample.name)
    query = "Lumen 卡正卡年費多少？一般消費回饋多少？"
    raw = "正卡年費為 NT$4,500 [4]。一般消費享 0.3% 回饋 [11, 99]。"
    passages = sr.split(doc)
    long_doc = (doc[0] * 100, sample.name)
    varied = (b"".join(doc[0].replace(b"# ", f"# {i} ".encode()) for i in range(100)), sample.name)
    candidates = [p.model_copy(update={"id": str(i)}) for i, p in enumerate(passages * 100)]
    corpus = [sr.Passage(id=str(i), text=f"第 {i} 筆，每年收費 500 元。", source="fees") for i in range(32768)]
    ranges = "".join(f"每年收費 500 元 [{n}-{n + 1}]。" for n in range(1, 2049, 2))
    repeated = "正卡年費為 NT$4,500 [4]。一般消費享 0.3% 回饋 [11]。" * 1000

    rows = ("".join(f"{i:05} 費用 500 元。\n" for i in range(25000)).encode(), "fees.txt")
    summary = "".join(f"費用 500 元 [{i}-{i + 99}]。" for i in range(1, 24001, 100))

    def bulk():
        parts = sr.split(rows, target_chars=16)
        chosen = sr.select("費用", parts, budget=24000 * 15)
        return sr.answer("費用", chosen, lambda system, user: summary)

    def offline(document=doc):
        return sr.answer(query, sr.select(query, sr.split(document)), lambda system, user: raw)

    cases = {
        "split/lumen": lambda: sr.split(doc),
        "split/100x": lambda: sr.split(long_doc),
        "select/1500": lambda: sr.select(query, candidates),
        "offline/100x": lambda: offline(long_doc),
        "offline/100 varied": lambda: offline(varied),
        "postprocess/lumen": lambda: sr.postprocess(raw, passages),
        "offline/lumen": offline,
        "postprocess/2000 sentences": lambda: sr.postprocess(repeated, passages),
        "postprocess/32768 passages": lambda: sr.postprocess(ranges, corpus),
        "offline/bulk": bulk,
    }
    results = {}
    for name, call in cases.items():
        if quick and name in ("offline/bulk", "postprocess/32768 passages"):
            continue
        start = timeit.default_timer()
        result = call()
        duration = timeit.default_timer() - start
        if name == "offline/bulk" and (len(result.citations) != 24000 or not result.quality_report):
            raise RuntimeError("大量引用案例不完整")
        data = json.dumps(result, default=lambda v: v.model_dump(mode="json"), ensure_ascii=False).encode()
        digest = hashlib.sha256(data).hexdigest()
        timer = timeit.Timer(call)
        count = max(1, min(10000, int(0.05 / duration)))
        times = timer.repeat(3 if name in ("offline/bulk", "postprocess/32768 passages") else 5, count)
        results[name] = (statistics.median(times) * 1000 / count, digest)
    print(json.dumps(results))


def run(root, quick):
    env = dict(os.environ, PYTHONPATH=str(root.resolve() / "src"), PYTHONHASHSEED="0")
    args = [sys.executable, __file__, "--measure"]
    if quick:
        args.append("--quick")
    output = subprocess.check_output(args, env=env)
    return json.loads(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="略過兩組需要數分鐘的大量引用案例")
    parser.add_argument("--measure", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("baseline", nargs="?", type=Path, help="原版本目錄（含 src/）")
    args = parser.parse_args()
    if args.measure:
        measure(args.quick)
    elif args.baseline and (args.baseline / "src/showreceipts").is_dir():
        before, after = run(args.baseline, args.quick), run(ROOT, args.quick)
        for case, (old, digest) in before.items():
            new, actual = after[case]
            if digest != actual:
                raise SystemExit(f"{case} 輸出不同")
            print(f"{case:32} {old:10.4f} ms → {new:10.4f} ms  {old / new:7.2f}x")
    else:
        parser.error("請提供比較用的原版本目錄")
