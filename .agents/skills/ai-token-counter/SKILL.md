---
name: ai-token-counter
description: >-
  跨產品統一的 AI Token 與費用標準計算 Skill（v2.0.0）。提供四層公信力分級（Tier 0 帳務正規化、Tier 1 供應商官方計數 API、Tier 2 離線官方分詞器、Tier 3 校準啟發式降級）、單一真相定價表（USD／TWD 與快取折價），以及 Python 與零依賴 JavaScript（支援 Cloudflare Workers／Node.js／瀏覽器）雙核心實作。當需要計算 Prompt Token、建立跨產品一致的 Token 計費或配額標準、或正規化各家 API usage 回傳欄位時載入。
---

# AI Token Counter 統一計算標準（v2.0.0）

本 Skill 定義跨產品、跨語言、跨供應商的單一 AI Token 與費用計算標準，提供兩支零強制外部依賴的核心模組：[token_counter.py](./scripts/token_counter.py)（Python 3）與 [token_counter.mjs](./scripts/token_counter.mjs)（ES Module，適用於 Cloudflare Workers、Node.js 22+ 與瀏覽器），共用同一份 [provider-matrix.json](./references/provider-matrix.json) 與 [pricing-table.json](./references/pricing-table.json)。

## 一、強制公信力分級（Tier 0 至 Tier 3）

所有產品與 Agent 在計算 Token 與費用時，必須遵守以下優先順序，禁止將低層級估算值用於正式帳務扣點：

1. **Tier 0（`tier0_usage`，事後唯一帳務基準）**：解析推論 API 實際回傳的 `usage`、`usageMetadata` 或 `billed_units`（含 `cached_input_tokens`、`cache_creation_tokens` 與 `reasoning_tokens`）。所有計費、帳單核對與配額扣抵必須以此為準，並於寫入資料庫當下固化 `cost.estimated_usd`。
2. **Tier 1（`tier1_api`，事前最高公信力）**：呼叫供應商官方 Token Counting API（涵蓋 System Prompt、Tools、圖片與 PDF）。
3. **Tier 2（`tier2_local`，離線官方分詞器）**：當無網路或無 API Key 時，於 Python 環境使用供應商官方本地套件（`tiktoken`、`mistral-common`、`transformers`）。
4. **Tier 3（`tier3_heuristic`，降級估算）**：僅在無法使用 Tier 1 與 Tier 2 或純二進位 TTS 音訊串流端點時啟用，輸出強制標記 `authoritative: false` 與 `confidence: "estimated"`。

完整規則、快取扣重公式與統一輸出 Schema 詳見 [標準規格書](./references/standard-spec.md)、[供應商對照矩陣](./references/provider-matrix.json) 與 [單一真相定價表](./references/pricing-table.json)。

## 二、操作步驟

### 步驟 1：Python CLI 使用方式
```bash
# 檢查環境
python3 .agents/skills/ai-token-counter/scripts/token_counter.py check-env

# 事前計算（含 cost 預估）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py count \
  --provider openai --model gpt-4.1-mini --text "計算這段繁體中文與 English 混合文字的 Token 數量"

# 事後帳務正規化（含 USD / TWD 預估費用）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py normalize \
  --provider auto --input response.json

# 查詢定價表或估算純音訊 TTS
python3 .agents/skills/ai-token-counter/scripts/token_counter.py pricing
python3 .agents/skills/ai-token-counter/scripts/token_counter.py estimate-tts --text "導師語音導覽測試"
```

### 步驟 2：JavaScript / Cloudflare Workers 整合方式
直接匯入 [token_counter.mjs](./scripts/token_counter.mjs)，無須 Python 子程序：
* `normalizeUsage(raw, {provider, model, imageCount, usdToTwd})`
* `countTokens({provider, model, text, payload, mode, apiKey, fetchImpl})`
* `estimateCost(model, tokens, {provider, imageCount, usdToTwd})`
* `estimateTtsUsage(text, {speed, model, usdToTwd})`

## 三、雙語言一致性驗證

```bash
python3 -m unittest discover -s .agents/skills/ai-token-counter/tests -v
node --test .agents/skills/ai-token-counter/tests/test_token_counter.mjs
```
