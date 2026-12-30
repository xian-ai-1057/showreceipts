# showreceipts

**讓讀者從答案中的 `[1]` 找回原文、檔名和頁碼或章節。** showreceipts 是獨立的 Python 引用層，可接在任何 RAG 框架後面，也能直接讀取文件。每次處理一輪問答。

| 你手上有什麼 | Python 流程 | 何時需要模型 |
|---|---|---|
| Markdown、純文字、PDF 或 DOCX | `split` → `select` → `answer` | 產生答案時 |
| 已排好序的檢索結果 | 轉成 `Passage` → `select` → `answer` | 產生答案時 |
| 現成答案和當時提供的段落 | `postprocess` | 全程可離線 |

[安裝與模型設定](#安裝) · [使用範例](#三條使用路徑) · [CLI](#cli) · [HTTP API](#demo-的-http-端點) · [離線效能](#離線效能比較)

## 快速開始

準備 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。以下範例在 Bash 或 zsh 執行，首次安裝需要網路。它會讀取專案附的 [Lumen 卡說明](data/lumen.md)，處理一段已經寫好的答案。全程不需要 API 金鑰或模型服務。

```bash
git clone https://github.com/xian-ai-1057/showreceipts.git
cd showreceipts
uv run --locked --no-dev python - <<'PYTHON'
from showreceipts import postprocess, split

passages = split("data/lumen.md")
result = postprocess("一般消費享 0.3% 回饋 [11, 99]。正卡年費 NT$4,500 [4]。", passages)
print(result.answer)
for c in result.citations:
    print(f"[{c.n}] {c.passage.source} / {c.passage.locator}")
print(result.fabricated_markers)
PYTHON
```

```text
一般消費享 0.3% 回饋 [1]。正卡年費 NT$4,500 [2]。
[1] lumen.md / 四、保費與一般消費 > 一般消費 0.3%
[2] lumen.md / 二、年費辦法
['[11, 99]']
```

第 11 段最先被引用，顯示為 `[1]`。第 4 段接著出現，顯示為 `[2]`。文件沒有第 99 段，所以答案只保留有效引用，`fabricated_markers` 則記下含有無效編號的原始群組 `[11, 99]`。

- `[1, 2]`、`[1-3]`、`[1–3]`、`[1～3]`、`[1、3]` 等寫法會展開成個別引用。行內程式碼、圍欄程式碼區塊和網址中的方括號數字保留原樣。
- [Quality Report](#quality-report-只是字面訊號) 會標出與來源字面重疊率低的句子、缺少引用的數字句，以及所有來源都找不到的數字和日期。它不呼叫模型，結果供人工覆核。

## 架構

`split`、`answer`、`postprocess` 在 Python、CLI 和 demo HTTP API 都有對應入口，共用 `showreceipts.models` 定義的資料模型。Python 另提供 `select`，可在呼叫 `answer` 前自行控制選段。

```mermaid
flowchart TB
    subgraph callers["呼叫端"]
        py["Python API"]
        cli["CLI：showreceipts"]
        demo["HTML demo：demo/app.py"]
    end
    subgraph ops["showreceipts 的三個操作"]
        split["split<br/>Document → Passage"]
        answer["answer<br/>問題 + Passage → Cited Answer"]
        post["postprocess<br/>外部答案 + Passage → Cited Answer"]
    end
    gen[("Generator<br/>任何 OpenAI 相容端點，例如本機 Ollama")]
    callers --> ops
    answer --> gen
```

套件內部流程如下。`postprocess` 不呼叫模型，直接從 Marker 處理這一步進入。

```mermaid
flowchart TB
    doc["Document<br/>PDF、DOCX、Markdown、純文字"] --> splitter["Splitter<br/>split()"]
    ext["外部檢索結果<br/>rerank API、LangChain…"] --> adapter["Adapter<br/>from_rerank_response()、from_langchain()"]
    splitter --> plist["Passage 清單"]
    adapter --> plist
    plist --> selector["Selector<br/>select()：字元 bigram BM25"]
    selector --> prompt["prompt 組裝"]
    prompt --> generator["Generator"]
    generator --> markers["Marker 處理<br/>正規化、重編號、刪除 Fabricated Marker"]
    extans["外部答案"] -. "postprocess()" .-> markers
    markers --> quality["Quality Report"]
    quality --> cited["Cited Answer"]
```

- `answer` 不會自己選段。建議的順序是 split（或 Adapter）→ select → answer，寫在呼叫端程式裡；CLI 與 demo 就是這樣串的。
- Passage 依給定的順序編號，也就是上游 rerank 的順序，從不依 `score` 重排。重複的 Passage ID 只留第一個。
- Selector 和 Generator 都是可以注入的函式。預設的 Selector 不需要向量庫；預設的 Generator 只用 stdlib 呼叫 OpenAI 相容端點。
- 核心套件只依賴 Python 3.11+ 與 Pydantic v2，不 import 任何 RAG 框架或 demo 程式，由 `tests/test_isolation.py` 檢查。

術語（Passage、Locator、Citation Marker、Fabricated Marker…）見 [GLOSSARY.md](GLOSSARY.md)，架構決策見 [docs/adr/](docs/adr/)。

## 安裝

依照[快速開始](#快速開始)下載專案後，在專案根目錄選擇安裝方式。核心套件只依賴 Pydantic v2，讀取 Markdown 和純文字不需額外套件。

```bash
uv sync --locked --no-dev                 # 只安裝核心
uv sync --locked --no-dev --extra pdf     # 核心與 PDF 支援
uv sync --locked --all-extras             # 所有格式、demo 和開發工具
```

需要多項功能時，可在同一條命令合併多個 `--extra`。

| extra | 內容 | 用途 |
|---|---|---|
| `pdf` | `pypdf[crypto]>=7.2.0` | 讀取文字型 PDF，包含僅限制列印與複製、開啟時免密碼的加密 PDF |
| `docx` | `python-docx` | `split` 讀 DOCX |
| `demo` | `fastapi`、`uvicorn` | demo 後端 |

套件尚未發布到 PyPI。使用 pip 時，在專案根目錄執行 `python -m pip install -e ".[pdf,docx,demo]"`。缺少所需的 extra 時，`split` 會拋出 `ImportError`。

### 更新 PDF 支援

`pypdf` 低於 7.2.0 的版本讀取特定 PDF 時可能耗用過多記憶體，詳見 [GitHub 安全公告 GHSA-vxwm-8m4v-3m2w](https://github.com/advisories/GHSA-vxwm-8m4v-3m2w)。已安裝舊版的使用者，請先更新專案，再重新同步環境。

```bash
uv sync --locked --all-extras
uv run --locked --all-extras python -c "import pypdf; print(pypdf.__version__)"
```

使用 pip 的環境可執行 `python -m pip install --upgrade -e ".[pdf]"`。更新後請重啟執行中的 demo 或應用程式。

### 設定模型端點

預設 Generator（`OpenAICompatGenerator`）的設定由 CLI、demo 後端與 LangChain 範例讀環境變數；核心套件本身不讀環境變數，也不讀 `.env`。

| 環境變數 | 預設值 | CLI 參數 |
|---|---|---|
| `SHOWRECEIPTS_BASE_URL` | `http://localhost:11434/v1`（本機 Ollama） | `--base-url` |
| `SHOWRECEIPTS_MODEL` | `qwen3.5:4b-mlx` | `--model` |
| `SHOWRECEIPTS_API_KEY` | `ollama` | `--api-key` |
| `SHOWRECEIPTS_TEMPERATURE` | `0`；設成 `default` 時不送 temperature，用模型自己的預設值 | — |

```bash
cp .env.example .env              # 填值；.env 已被 gitignore
uv run --env-file .env showreceipts answer -q "Lumen 卡正卡年費多少？" data/lumen.md
```

呼叫預設採 temperature 0、不串流（non-streaming），逾時 600 秒。連線失敗、408、409、429 或 ≥500 時最多重試 2 次（間隔 0.5 秒、1 秒），失敗一律包成 `GeneratorError`。只接受預設 temperature 的模型（例如 OpenAI 的 `gpt-6-luna`，傳 0 會回 400）請設 `SHOWRECEIPTS_TEMPERATURE=default`；這時答案不保證每次相同。

### 連本機模型：設定 NO_PROXY

如果環境設了 `HTTP_PROXY`／`HTTPS_PROXY`，Python 的 urllib 連 `localhost` 時也會走 proxy，請求到不了本機的 Ollama。連本機模型時，請把 localhost 排除在 proxy 之外：

```bash
export NO_PROXY=localhost,127.0.0.1    # 或寫進 .env
```

## 三條使用路徑

Python 和 CLI 可直接使用。若要操作網頁 demo，請先依上節建立 `.env`，再啟動下方服務。預覽切段可離線使用，產生答案時才會呼叫設定的模型端點。

```bash
uv run --env-file .env --all-extras uvicorn demo.app:create_app --factory
# 打開 http://127.0.0.1:8000/ ；API 文件頁在 http://127.0.0.1:8000/docs
```

畫面上可以：

- 點答案中的 `[n]`，在側欄看該段原文、Source 與 Locator。
- 看 Quality Report 的標示：沒標來源的數字句加底色，低支持度的句子加虛線，來源裡找不到的數字標紅。
- 展開「原始答案 vs. 處理後答案」，看被刪掉的 Fabricated Marker。

問答只保留在頁面上，重新整理就清空。

### 1. 上傳文件直接問

這條路徑模擬「使用者在對話中上傳一份文件就問」，不需要任何檢索系統。流程是 split → select → answer。

- **Demo**：選「上傳 Document」，挑一個 `.md`、`.txt`、`.pdf` 或 `.docx` 檔，或按「改用範例 lumen.md」。「預覽切段」會列出每段的 Locator 與 Passage ID。
- **CLI**：`showreceipts answer -q "問題" 文件路徑`，見〈[CLI](#cli)〉。
- **Python**：

```python
from showreceipts import OpenAICompatGenerator, answer, select, split

question = "Lumen 卡正卡年費多少？一般消費的回饋是多少？"
passages = split("data/lumen.md")            # 也可傳 (位元組, 檔名)，例如 split((data, "合約.pdf"))
selected = select(question, passages)          # 總字數超過 12,000 才挑段，回傳時保持原順序
generator = OpenAICompatGenerator(base_url="http://localhost:11434/v1", model="qwen3.5:4b-mlx", api_key="ollama")

cited = answer(question, selected, generator)
print(cited.answer)
for c in cited.citations:
    print(c.n, c.passage.source, c.passage.locator)
print(cited.model_dump_json(indent=2))         # 整份 Cited Answer 都能直接序列化
```

Splitter 會盡量在標題或段落邊界切段，每段約 500 字，可用 `target_chars` 調整。Locator 依格式而定：

| 格式 | Locator |
|---|---|
| PDF | 「第 n 頁」，從 1 起算；段落不跨頁 |
| DOCX、Markdown | 標題路徑，例如 `三、切換刷方案 > Pay 著刷` |
| 純文字 | 空字串 |

Passage ID 是 `sha256(文件位元組)` 的前 12 碼加上 `:段落序號`，同一份文件重切會得到相同的 ID。Source 預設是檔名，可用 `source=` 覆寫。XLSX、HTML 與掃描型 PDF 不支援，遇到時拋 `ValueError`。

### 2. 貼上外部檢索結果（Passage JSON）

這條路徑模擬「Passage 由任何外部檢索系統提供」。流程是 select → answer。

- **Demo**：選「貼上 Passage JSON」。輸入框已預填 `data/lumen_passages.json`，那是一份 rerank API 範例回應轉成的 6 段 Lumen 卡資料。可以試問：「切換 Pay 著刷最高回饋多少？在超商用 LINE Pay 有回饋嗎？」、「繳保費可以拿到多少回饋？切換假日刷呢？」
- **CLI**：`showreceipts answer -q "問題" --passages passages.json`。
- **Python**：自己組 `Passage`，或用 Adapter 轉換外部系統的結果：

```python
from showreceipts import Passage
from showreceipts.adapters import from_rerank_response, from_langchain

passages = [Passage(id="doc-7#3", text="正卡每卡每年 NT$4,500。", source="權益手冊.pdf", locator="第 3 頁")]
passages = from_rerank_response(rerank_response)          # {"data": [...]}、多筆 list 或單筆都可以
passages = from_langchain(docs)                # 任何有 page_content 與 metadata 的物件
```

Passage JSON 是一個清單，每段的欄位如下：

| 欄位 | 說明 |
|---|---|
| `id` | 必填，非空字串，格式由上游決定 |
| `text` | 必填，內文 |
| `source` | 必填，只用來顯示 |
| `locator` | 選填，預設空字串 |
| `score` | 選填，只用來顯示 |
| `metadata` | 選填，原樣保留 |

不允許其他欄位。`from_langchain` 可用 `id_key`、`source_key` 指定讀哪個 metadata 欄位（`metadata[id_key]` 優先，沒有時才用文件的 `.id`），用 `locator_fn` 自訂 Locator；預設 Locator 取 `page_label`，沒有時取 `page`，只給 0-based `page` 的 loader 請傳 `locator_fn`。文件沒有 id 時，會以 `source + text` 的雜湊產生穩定 ID，並記一則 warning。

### 3. 只做後處理：LangChain 範例

答案由別處產生，例如 LangChain、你自己的 harness 模型或 agent，showreceipts 只做後處理。`examples/langchain_postprocess.py` 用 LangChain 的鏈產生從 0 開始編號的答案（`[0]`、`[1]`…），再經 `postprocess(..., input_marker_base=0)` 改成從 1 連號，並刪掉不存在的編號。showreceipts 本身不需要安裝 LangChain，範例只用到開發依賴 `langchain-core`。

```bash
uv run --env-file .env python examples/langchain_postprocess.py "切換 Pay 著刷最高回饋多少？"
```

在 Python 裡直接呼叫：

```python
import json
from showreceipts import Passage, ShowReceiptsConfig, postprocess

passages = [Passage.model_validate(p) for p in json.load(open("data/lumen_passages.json", encoding="utf-8"))]
cited = postprocess("年費 NT$4,500 [1]。LINE Pay 在超商沒有回饋 [2, 9]。", passages)
cited.answer               # '年費 NT$4,500 [1]。LINE Pay 在超商沒有回饋 [2]。'
cited.fabricated_markers   # ['[2, 9]']：只有 6 段，9 對不到任何 Passage

postprocess("見 [0]。", passages, config=ShowReceiptsConfig(input_marker_base=0)).answer   # '見 [1]。'
```

`postprocess` 用 Passage 在原始清單中的位置（含重複的項目）對應答案裡的編號。Passage ID 不重複且 `input_marker_base=1` 時，同一段原始答案走 `answer` 或 `postprocess`，得到的 Cited Answer 完全相同。

## CLI

console script 是 `showreceipts`，結果以 JSON 輸出到 stdout。失敗時錯誤訊息寫到 stderr，exit code 為 1；`GeneratorError` 與輸入錯誤都算失敗。

```bash
# split：Document → Passage JSON
uv run showreceipts split data/lumen.md --target-chars 500 --source "Lumen 權益"

# answer：問題 + Document（先 split）或 Passage JSON → select → Generator → Cited Answer JSON
uv run --env-file .env showreceipts answer -q "Lumen 卡正卡年費多少？" data/lumen.md
uv run --env-file .env showreceipts answer -q "繳保費可以拿到多少回饋？" --passages data/lumen_passages.json --budget 8000

# postprocess：答案文字（--answer-file 或 stdin）+ Passage JSON → Cited Answer JSON
echo '年費 NT$4,500 [1]。LINE Pay 在超商沒有回饋 [2, 9]。' | uv run showreceipts postprocess --passages data/lumen_passages.json
uv run showreceipts postprocess --passages data/lumen_passages.json --answer-file answer.txt --input-marker-base 0
```

| 子指令 | 主要參數 |
|---|---|
| `split` | `document`、`--target-chars`（預設 500）、`--source` |
| `answer` | `-q/--question`、`document` 與 `--passages` 擇一、`--budget`（預設 12000）、`--base-url`、`--model`、`--api-key` |
| `postprocess` | `--passages`、`--answer-file`（省略時讀 stdin）、`--input-marker-base`（0 或 1，預設 1） |

完整說明見 `showreceipts <子指令> --help`。

## Demo 的 HTTP 端點

三個端點都收發 JSON，與 CLI 的三個操作一一對應。Document 以 base64 放在 JSON 裡傳。

| 端點 | 請求 | 回應 |
|---|---|---|
| `POST /split` | `{document: {filename, data_base64}, target_chars?}` | Passage 清單 |
| `POST /answer` | `{question, passages? 或 document?, budget?, config?}`，`passages` 與 `document` 擇一 | Cited Answer |
| `POST /postprocess` | `{answer_text, passages, config?}` | Cited Answer |

錯誤時回應本文都是 `{"detail": ...}`：`GeneratorError` 回 502，輸入錯誤回 422（包括驗證失敗、不支援的格式、缺 extra）。`GET /` 是 demo 頁面，`/docs` 是 FastAPI 自動產生的 API 文件頁，可以直接試打端點。測試或嵌入時，可用 `create_app(generator=你的函式)` 建立 app。

Demo 頁面請求 `/answer` 時指定 `Accept: application/vnd.showreceipts.demo+json`。這個格式多回傳 `marker_spans`，每個 `[start, end]` 以 Unicode 字元計，從 0 起算，不含 end。前端可直接在這些位置建立引用按鈕，避免刪除錯誤引用後重新判讀 Markdown。一般 JSON 請求的欄位與 Python API 相同。

## 自訂

`answer` 與 `postprocess` 都接受 `config=ShowReceiptsConfig(...)`。設定物件是 frozen 的，HTTP 端點收的 `config` 也是同一個 JSON。

| 欄位 | 預設 | 說明 |
|---|---|---|
| `system_prompt` | 內建 6 條作答規則 | 給字串時整段覆寫；覆寫後 `language` 不生效 |
| `user_prompt_template` | 內建 | 可用 `{context_blocks}`、`{question}` |
| `passage_block_template` | `[n] 來源: {source}（{locator}）` 加內文；Locator 為空時省略括號 | 可用 `{n}`、`{source}`、`{locator}`、`{text}` |
| `language` | `繁體中文` | 只代入預設 system prompt 的作答語言那條規則 |
| `no_answer_reply` | `依現有資料無法回答` | 沒有任何 Passage 時不呼叫模型，直接回這句 |
| `input_marker_base` | `1` | 只影響 `postprocess`：答案編號從 0 或 1 開始 |
| `enable_quality_report` | `True` | 關閉時 `quality_report` 為 `null` |

模板少了 placeholder 時只記 warning，不會拋例外。

- **自訂 Generator**：任何 `(system_prompt, user_prompt) -> str` 的函式都可以。它拋的例外會原樣往上拋，不會重試；回傳值不是字串時拋 `TypeError`。
- **自訂 Selector**：任何 `(question, passages, budget) -> list[Passage]` 的函式都可以，例如 embedding 版本。

## Cited Answer

| 欄位 | 內容 |
|---|---|
| `answer` | 處理後的答案：`[n]` 從 1 連號，Fabricated Marker 已刪除；可能是空字串 |
| `raw_answer` | Generator 的原始輸出，或傳給 `postprocess` 的原文 |
| `citations` | `[{n, passage}]`，`n` 與答案中的 `[n]` 一致 |
| `passages` | 去重後、依給定順序的全部 Passage；空清單代表走了 No-Answer Reply |
| `fabricated_markers` | 含 Fabricated Marker 的原始群組字串，例如 `"[2, 99]"`、`"[3-1]"` |
| `quality_report` | 見下節；關閉或走 No-Answer Reply 時為 `null` |

## Quality Report 只是字面訊號

Quality Report 是確定性的字面比對，不呼叫模型。它從不改動或攔下答案，要不要顯示、警告或拒答，由呼叫端決定。它檢查三件事：

- **`sentence_supports`**：每一句和它引用的 Passage 之間，字元 3-gram 的重疊率。達 0.15 算 supported；`quality_score` 是 supported 句數除以總句數。
- **`unsupported_entities`**：答案中的數字（含萬、億、% 等單位）與日期（含民國年），在所有 Passage 內文裡都找不到的那些。
- **`uncited_sentences`**：含十進位數字卻沒有任何 `[n]` 的句子。行首的清單序號（`2.`）不算數字；中文數字、人名和組織名不判斷。

**請把分數當成「這句話和來源字面上有多像」的訊號，而不是正確性分數：**

- 照抄來源的句子分數很高，即使抄錯了段落、或斷章取義也一樣。
- 換句話說的正確答案分數會偏低。
- 表格列、帶年份的標題這類句子也可能被標出來。

建構 Quality Report 時若發生例外，只記一則 warning，`quality_report` 設為 `null`，答案照常回傳。

## 範圍

v1 只處理單輪問答。追問要由呼叫端自己改寫成完整問句再送入，持久化的對話歷史也由呼叫端自己保存。

不在範圍內：串流輸出、LLM-as-judge、NER 套件、依 score 重排、依 Quality Report 攔截答案、XLSX／HTML／掃描型 PDF、向量庫或 embedding（呼叫端可以注入自己的 Selector）、MCP server、發布到 PyPI。完整清單見 issue #9 的 Out of Scope。

## 開發

```bash
uv sync --all-extras --locked
uv run --all-extras ruff check && uv run --all-extras ruff format --check
uv run --all-extras pytest -q     # 全部離線，模型一律用假 Generator；CI 跑同一組
```

測試 demo 頁面需安裝 Node.js（CI 使用 22）。要檢查鎖定套件的已知漏洞，可執行 `uv audit --locked`，此步驟會連線查詢安全公告。

需要真模型的測試標 `requires_ollama`，預設不執行，用 `-m requires_ollama` 才會跑。demo 前端除了 `[n]` 判定與 Python 的比對（`tests/test_demo_page.py`）之外，以手動 UAT 驗收，結果記在 [docs/uat-v1.md](docs/uat-v1.md)。給 Claude Code 的專案規則見 [CLAUDE.md](CLAUDE.md)。

### 離線效能比較

以下是 Python 3.12.14 上的單次測試紀錄。表中列出整條離線流程的耗時中位數，包含切段、選段、固定回覆、引用處理和品質檢查，不含模型推論。兩版的完整輸出 JSON 比對一致。

| 案例 | [原版](https://github.com/xian-ai-1057/showreceipts/commit/d7b224d) | [優化版](https://github.com/xian-ai-1057/showreceipts/commit/3c061bf) | 加速倍率 |
|---|---:|---:|---:|
| Lumen 短問答 | 0.74 ms | 0.49 ms | 1.52× |
| 純文字，693 段不同內文 | 113.77 ms | 50.34 ms | 2.26× |
| Word，20 個標題、400 個段落 | 515.74 ms | 71.43 ms | 7.22× |
| 壓力測試，25,000 段中引用 24,000 段 | 73.62 s | 0.50 s | 148.03× |

一般案例測量 16 輪，大量引用測量 3 輪。倍率依未四捨五入的時間計算。一般問答可參考前三列，最後一列只反映大量引用的處理成本。

下列指令把基準版匯出到新目錄，在同一個 Python 環境與目前工作目錄比較，無需切換分支。

```bash
baseline=$(mktemp -d)
git archive d7b224d src | tar -x -C "$baseline"
PYTHONHASHSEED=0 uv run --locked --all-extras python benchmarks/compare.py "$baseline" --docx --rounds 16
```

加上 `--quick` 可略過兩組大量引用壓力測試。完整比較在舊版上可能需要數分鐘。

- 每組在計時範圍外核對兩版輸出的完整 JSON 雜湊。報表列出每次呼叫的中位毫秒數和倍率。兩版在同一程序交替先後順序，最後一欄是修改版較快的輪數。一般案例預設十輪，可用 `--rounds` 調整，大量引用案例固定三輪。
- `offline` 從記憶體中的文件位元組開始，涵蓋切段、選段、組裝提示詞、固定的 Generator 回覆、引用處理與 Quality Report。讀檔、模型推論、網路傳輸和結果序列化不計時。
- `lumen` 使用原始樣本。`100x` 重複樣本 100 次，`100 varied` 另為各份標題加上不同序號。這兩組用預設 12,000 字預算。
- `unique text` 給 1,500 筆樣本內文各加一個不同的編號，合成一份純文字文件。加上 `--docx` 會再測一份含 20 個標題、400 個內文段落的 Word 文件。
- `long question` 把 2,500 個相異漢字加在問題開頭，測量冗長問題的選段成本。`nested markers` 使用 2,500 層巢狀錯誤編號，測量刪除後才拼出的引用。這兩組為合成壓力案例。
- `offline/bulk` 模擬大量短紀錄，25,000 筆各 15 字，切段上限 16 字，預算 360,000 字。固定答案分 240 組引用 24,000 段。這是測試大量引用的極端案例，不能用來推估一般問答速度。

## 文件

本專案原名 Tag RAG。先前的本地 RAG demo（Streamlit + Chroma + LangChain）保存在 `tier2-final` 標籤，v1 依 [issue #9](https://github.com/xian-ai-1057/showreceipts/issues/9) 重寫。

- [SECURITY.md](SECURITY.md) 提供私下回報安全問題的方式。
- [GLOSSARY.md](GLOSSARY.md)：術語
- [docs/adr/](docs/adr/)：架構決策（0001 引用層定位、0002 重寫、0003 文件切段）
- [docs/uat-v1.md](docs/uat-v1.md)：v1 UAT 紀錄
- [docs/research/related-projects.md](docs/research/related-projects.md)：相關專案調查
- [specs/archive/](specs/archive/)：Tier 2 時期的 Spec 100–106，只供參考
