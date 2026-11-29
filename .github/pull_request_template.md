## 對應的 issue

<!-- 例如 Closes #11；沒有 issue 的小修正可留空 -->

## 改了什麼

## 怎麼驗證

- [ ] `uv sync --all-extras && uv run --all-extras ruff check && uv run --all-extras ruff format --check && uv run --all-extras pytest -q` 通過（CI 會在 3.11 與 3.13 再跑一次）
- [ ] 沒有改 `models.py`、`config.py`（契約；要改須先改 #9 並經 Lead 同意）
- [ ] 改了 `markers.py` 豁免規則時，已同步 `demo/index.html` 的 `<markers-port>`
- [ ] 術語符合 GLOSSARY.md
