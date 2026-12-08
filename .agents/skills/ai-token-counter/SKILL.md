---
name: ai-token-counter
description: >-
  跨產品統一的 AI Token 標準計算與對帳 Skill。提供四層公信力分級（Tier 0 帳務正規化、Tier 1 供應商官方計數 API、Tier 2 離線官方分詞器、Tier 3 校準啟發式降級），支援 OpenAI、Anthropic、Google Gemini、AWS Bedrock、xAI、Cohere、DeepSeek、Mistral、vLLM 與 Ollama。當需要計算 Prompt Token、建立跨產品一致的 Token 計費或配額標準、或正規化各家 API usage 回傳欄位時載入。
---

# AI Token Counter 統一計算標準

本 Skill 定義跨產品、跨供應商的單一 AI Token 計算標準，並附帶零外部依賴的執行腳本 [token_counter.py](./scripts/token_counter.py)，確保所有系統在事前預估（Pre-flight）與事後對帳（Post-flight）採用完全一致的規則與輸出格式。

## 一、強制公信力分級（Tier 0 至 Tier 3）

所有產品與 Agent 在計算 Token 時，必須遵守以下優先順序，禁止將低層級估算值用於帳務扣點：

1. **Tier 0（`tier0_usage`，事後唯一帳務基準）**：解析推論 API 實際回傳的 `usage`、`usageMetadata` 或 `billed_units`。所有計費、帳單核對與配額扣抵必須以此為準。
2. **Tier 1（`tier1_api`，事前最高公信力）**：呼叫供應商官方 Token Counting API（涵蓋 System Prompt、Tools、圖片與 PDF）。
3. **Tier 2（`tier2_local`，離線官方分詞器）**：當無網路或無 API Key 時，使用供應商官方本地套件（`tiktoken`、`mistral-common`、`transformers`）。
4. **Tier 3（`tier3_heuristic`，降級估算）**：僅在無法使用 Tier 1 與 Tier 2 時啟用，輸出強制標記 `authoritative: false` 與 `confidence: "estimated"`。

完整規則、誤差邊界與統一輸出 Schema 詳見 [標準規格書](./references/standard-spec.md) 與 [供應商對照矩陣](./references/provider-matrix.json)。

## 二、操作步驟

### 步驟 1：檢查執行環境能力
在導入新系統或首次執行前，確認當前環境已啟用的 Tier 1 金鑰與 Tier 2 本地套件：

```bash
python3 .agents/skills/ai-token-counter/scripts/token_counter.py check-env
```

### 步驟 2：事前計算輸入 Token（Pre-flight）
支援純文字、檔案或完整對話 JSON Payload（含 `system`、`messages`、`tools`）：

```bash
# 自動模式（依序嘗試 Tier 1 -> Tier 2 -> Tier 3）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py count \
  --provider openai \
  --model gpt-4o \
  --text "計算這段繁體中文與 English 混合文字的 Token 數量"

# 強制使用官方 API（若缺少金鑰或失敗則直接回錯，不降級）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py count \
  --provider anthropic \
  --model claude-3-5-sonnet-20241022 \
  --payload .agents/skills/ai-token-counter/examples/preflight_request.json \
  --mode strict-api

# 離線模式（跳過 API，依序嘗試 Tier 2 -> Tier 3）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py count \
  --provider google \
  --model gemini-2.5-flash \
  --payload .agents/skills/ai-token-counter/examples/preflight_request.json \
  --mode offline
```

### 步驟 3：事後帳務正規化（Post-flight / Tier 0）
將任何供應商推論 API 回傳的原始 JSON 轉為跨產品統一的 `TokenReport`：

```bash
python3 .agents/skills/ai-token-counter/scripts/token_counter.py normalize \
  --provider google \
  --model gemini-2.5-flash \
  --input response.json
```

亦可透過標準輸入（stdin）管線化處理：

```bash
cat response.json | python3 .agents/skills/ai-token-counter/scripts/token_counter.py normalize --provider anthropic --model claude-3-7-sonnet
```

## 三、驗證方式

執行內建單元測試，確認各供應商正規化邏輯、Tier 1 請求組裝與降級行為皆正常：

```bash
python3 -m unittest discover -s .agents/skills/ai-token-counter/tests -v
```
