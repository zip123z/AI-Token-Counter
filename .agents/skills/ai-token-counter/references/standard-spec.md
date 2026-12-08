# 跨產品 AI Token 與費用統一計算標準書（v2.0.0）

## 一、設計目標與適用邊界

本標準用於消除不同產品線各自實作 Token 估算與費用計算所造成的帳務落差與 Context Window 溢位問題。凡涉及 LLM 成本預估、配額扣抵、上下文截斷、用量監控與帳單對帳之產品（包含 Python 後端、Node.js 服務與 Cloudflare Workers 邊緣運算），皆須遵循本標準之三層架構、四層公信力分級與統一回傳格式。

### 三層跨系統架構
1. **單一真相設定層（JSON，語言無關）**：`provider-matrix.json`（供應商端點、詞表與估算係數）與 `pricing-table.json`（每百萬 Token 費率、快取費率、單張圖像備援價與生效日期）。
2. **無狀態雙語言計算核心（Python + ES Module JS）**：`token_counter.py`（Python 3 標準函式庫）與 `token_counter.mjs`（零依賴純 JS，可直接運行於 Cloudflare Workers、Node.js、Deno、Bun 與瀏覽器），兩者共享同一套共用測試向量確保逐位一致。
3. **各產品儲存與報表適配層（Adapter）**：由各產品依自身資料庫（D1、PostgreSQL、Firestore）實作寫入與報表查詢，統一承接標準 `TokenReport`（含 `cost`）。

### 核心原則
1. **帳務與預估分離**：計費與配額扣抵一律以 Tier 0（推論回應 `usage`）為唯一依據；事前計算僅用於上下文管理、費用預覽與超限防護。
2. **禁止偽裝精準度**：任何未經供應商官方端點或官方分詞器計算之數值（包含無回傳 `usage` 的 TTS 音訊串流），必須在輸出中明確標示 `authoritative: false` 與 `tier: "tier3_heuristic"`。
3. **寫入固化歷史費用**：各產品於儲存呼叫紀錄當下，必須將計算出的 `estimated_usd` 固化寫入資料庫，不得在查詢歷史報表時以新版費率重算舊資料。

---

## 二、四層公信力分級定義

| 層級代碼 | 名稱 | `authoritative` | `confidence` | 適用場景 |
| :--- | :--- | :--- | :--- | :--- |
| `tier0_usage` | 事後帳務基準 | `true` | `exact` | 成本結算、客戶扣點、BI 報表、用量稽核。 |
| `tier1_api` | 事前官方端點 | `true` | `exact` | 含 System Prompt、Tools、圖片、PDF 之精準事前預估與防爆管。 |
| `tier2_local` | 離線官方分詞器 | `false` | `high` | 高頻、低延遲、無金鑰之純文字分段（Chunking）與上下文裁剪（僅 Python 選配套件）。 |
| `tier3_heuristic` | 校準啟發式估算 | `false` | `estimated` | 無金鑰且無本地詞表之降級保護，或純二進位音訊串流（TTS）字數估算；嚴禁作為正式帳單依據。 |

---

## 三、統一輸出格式（`TokenReport` v2.0.0）

所有子命令（`count`、`normalize`、`estimate-tts`）與 JS／Python 函式均輸出以下 JSON 結構：

```json
{
  "schema_version": "2.0.0",
  "mode": "postflight",
  "provider": "openai",
  "model": "gpt-4.1-mini-2025-04-14",
  "tier": "tier0_usage",
  "authoritative": true,
  "confidence": "exact",
  "tokens": {
    "input_tokens": 10000,
    "output_tokens": 2000,
    "cached_input_tokens": 4000,
    "cache_creation_tokens": 0,
    "reasoning_tokens": 0,
    "total_tokens": 12000
  },
  "cost": {
    "priced": true,
    "matched_model": "gpt-4.1-mini",
    "pricing_effective_date": "2026-12-08",
    "currency": "USD",
    "estimated_usd": 0.006,
    "usd_to_twd": 32.5,
    "estimated_twd": 0.195,
    "breakdown": {
      "input_usd": 0.0024,
      "cached_input_usd": 0.0004,
      "cache_creation_usd": 0.0,
      "output_usd": 0.0032,
      "image_fallback_usd": 0.0
    }
  },
  "method": "openai.responses.usage",
  "warnings": [],
  "metadata": {
    "currency_basis": "billing_usage"
  }
}
```

---

## 四、費用計算規則（`CostReport`）

1. **模型快照前綴比對**：先嘗試精準比對（小寫）；若無命中，依 `pricing-table.json` 模型鍵名長度由長至短做前綴比對（例如 `gpt-4.1-mini-2025-04-14` 匹配 `gpt-4.1-mini`，`anthropic.claude-3-5-sonnet-20241022-v2:0` 匹配 `claude-3-5-sonnet`）。
2. **快取輸入扣重規則（`provider_input_includes_cached`）**：
   * OpenAI、Google Gemini、DeepSeek 等供應商回傳之 `input_tokens` **已包含** `cached_input_tokens`，因此非快取輸入量為 `max(0, input_tokens - cached_input_tokens)`。
   * Anthropic 與 AWS Bedrock 回傳之 `input_tokens` **不含** `cached_input_tokens` 與 `cache_creation_tokens`，因此三者各自獨立計費。
3. **圖像生成單張備援**：當呼叫圖像生成模型（`image_count > 0`）且供應商未回傳 `output_tokens`（為 `0`）時，若定價表具備 `per_image_usd`，則補計 `image_count * per_image_usd`。
4. **精度進位**：所有 USD 與 TWD 金額均四捨五入至小數第 6 位（`round(v, 6)`）。

---

## 五、各供應商 Tier 0 欄位對照規則

| 供應商 | Input 來源欄位 | Output 來源欄位 | Cached Input 來源欄位 | Cache Creation 來源欄位 | Reasoning 來源欄位 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **OpenAI Responses** | `usage.input_tokens` | `usage.output_tokens` | `usage.input_tokens_details.cached_tokens` | `0` | `usage.output_tokens_details.reasoning_tokens` |
| **OpenAI Chat / xAI / DeepSeek / Mistral / vLLM** | `usage.prompt_tokens` | `usage.completion_tokens` | `usage.prompt_tokens_details.cached_tokens` 或 `usage.prompt_cache_hit_tokens` | `0` | `usage.completion_tokens_details.reasoning_tokens` |
| **Anthropic** | `usage.input_tokens` | `usage.output_tokens` | `usage.cache_read_input_tokens` | `usage.cache_creation_input_tokens` | `0` |
| **Google Gemini** | `usageMetadata.promptTokenCount` | `usageMetadata.candidatesTokenCount` | `usageMetadata.cachedContentTokenCount` | `0` | `usageMetadata.thoughtsTokenCount` |
| **AWS Bedrock** | `usage.inputTokens` | `usage.outputTokens` | `usage.cacheReadInputTokens` | `usage.cacheWriteInputTokens` | `0` |
| **Cohere** | `meta.billed_units.input_tokens`（備援 `meta.tokens.input_tokens`） | `meta.billed_units.output_tokens` | `0` | `0` | `0` |
| **Ollama** | `prompt_eval_count` | `eval_count` | `0` | `0` | `0` |

---

## 六、Tier 3 校準啟發式演算法與 TTS 估算

1. **文字啟發式估算（Tier 3）**：
   * CJK 字元依 `provider-matrix.json` 的 `default_cjk_tokens_per_char`（約 1.15 至 1.50）。
   * 程式碼符號（`{}[]()<>=;:,./\|+-*&^%$#@!~`"'`）加權 `0.35`，其餘非 CJK 字元為 `0.25`。
   * 結構開銷：每則訊息加 `4` Tokens，含 `system` 額外加 `4` Tokens；結果採無條件進位（`ceil`）。
2. **TTS 音訊串流估算（`estimate_tts_usage`）**：
   * 適用回傳純二進位音訊（如 OpenAI `/v1/audio/speech`）且無 `usage` JSON 之端點。
   * 輸入 Token 依 `round(cjk * 1.25 + other * 0.35)`（最低 1）；音訊輸出 Token 依語速推算播放秒數 `max(1, (cjk / 3.8 + other / 14) / speed)` 乘以 `25` audio tokens/sec（最低 25），輸出標記 `tier: "tier3_heuristic"`、`authoritative: false`。
