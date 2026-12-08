# 跨產品 AI Token 統一計算標準書（v1.0.0）

## 一、設計目標與適用邊界

本標準用於消除不同產品線各自實作 Token 估算所造成的帳務落差與 Context Window 溢位問題。凡涉及 LLM 成本預估、配額扣抵、上下文截斷、用量監控與帳單對帳之產品，皆須遵循本標準之分級規則與統一回傳格式。

### 核心原則
1. **帳務與預估分離**：計費與配額扣抵一律以 Tier 0（推論回應 `usage`）為唯一依據；事前計算僅用於上下文管理、費用預覽與超限防護。
2. **禁止偽裝精準度**：任何未經供應商官方端點或官方分詞器計算之數值，必須在輸出中明確標示 `authoritative: false` 與 `tier: "tier3_heuristic"`。
3. **跨語言一致介面**：非 Python 產品（TypeScript、Go、Java、C#）可直接透過 CLI 子程序（stdin / stdout JSON）呼叫 `token_counter.py`，或依本文件之 JSON Schema 實作完全一致的包裝層。

---

## 二、四層公信力分級定義

| 層級代碼 | 名稱 | `authoritative` | `confidence` | 適用場景 |
| :--- | :--- | :--- | :--- | :--- |
| `tier0_usage` | 事後帳務基準 | `true` | `exact` | 成本結算、客戶扣點、BI 報表、用量稽核。 |
| `tier1_api` | 事前官方端點 | `true` | `exact` | 含 System Prompt、Tools、圖片、PDF 之精準事前預估與防爆管。 |
| `tier2_local` | 離線官方分詞器 | `false`（多模態）／`true`（純文字且為官方套件） | `high` | 高頻、低延遲、無金鑰之純文字分段（Chunking）與上下文裁剪。 |
| `tier3_heuristic` | 校準啟發式估算 | `false` | `estimated` | 無金鑰且無本地詞表之降級保護；嚴禁作為計費依據。 |

註：本標準實作中，為了對帳安全，僅 `tier0_usage` 與 `tier1_api` 將 `authoritative` 設為 `true`；`tier2_local` 設為 `false` 並標註 `confidence: "high"`，以防多模態或供應商隱藏模板導致誤判。

---

## 三、統一輸出格式（`TokenReport` v1.0.0）

所有子命令（`count`、`normalize`）均輸出以下 JSON 結構：

```json
{
  "schema_version": "1.0.0",
  "mode": "preflight",
  "provider": "openai",
  "model": "gpt-4o",
  "tier": "tier1_api",
  "authoritative": true,
  "confidence": "exact",
  "tokens": {
    "input_tokens": 128,
    "output_tokens": 0,
    "cached_input_tokens": 0,
    "cache_creation_tokens": 0,
    "reasoning_tokens": 0,
    "total_tokens": 128
  },
  "method": "openai.responses.input_tokens",
  "warnings": [],
  "metadata": {
    "currency_basis": "official_preflight"
  }
}
```

### 欄位語意規範
* `tokens.input_tokens`：輸入總 Token 數（於 Anthropic 場景中，為正規化後之總輸入量或依官方定義之非快取輸入，並於 `cached_input_tokens` 與 `cache_creation_tokens` 獨立揭露，確保成本計算公式可精準套用各家快取費率）。
* `tokens.output_tokens`：模型生成之輸出 Token 數。事前計算固定為 `0`。
* `tokens.cached_input_tokens`：命中 Prompt Cache 的輸入 Token 數。
* `tokens.cache_creation_tokens`：寫入 Prompt Cache 的輸入 Token 數（主要用於 Anthropic 與 AWS Bedrock）。
* `tokens.reasoning_tokens`：推論思考 Token 數（對應 OpenAI `reasoning_tokens`、Google Gemini `thoughtsTokenCount`、DeepSeek / xAI `reasoning_tokens`）。
* `tokens.total_tokens`：若供應商有提供總數則沿用；若未提供則依 `input_tokens + output_tokens`（Anthropic 則含快取讀寫欄位）計算。

---

## 四、各供應商 Tier 0 欄位對照規則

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

## 五、Tier 3 校準啟發式演算法（Fallback）

當環境既無 API Key 也無本地分詞器時，不可使用單純的 `字元數 / 4`（該公式對繁體中文誤差高達 300% 以上）。本標準採用字元腳本分類計數：

1. **CJK 字元（漢字、假名、韓文）**：依 `provider-matrix.json` 中各供應商之 `default_cjk_tokens_per_char`（約 1.15 至 1.50 tokens/char）計算。
2. **非 CJK 字元（英數、空白、標點與程式碼）**：基礎以 `0.25` tokens/char（每 4 字元 1 Token）計算，程式碼常見符號（`{}[]()<>=;:,./\`）額外加權 `0.35` tokens/char。
3. **結構開銷**：每則對話訊息固定加計 `4` Tokens；若含 `system` 額外加計 `4` Tokens；若有 `tools` 則序列化為精簡 JSON 後計入。
4. **向上取整（Ceiling）**：所有估算結果一律無條件進位，偏向保守估計以降低超過 Context Window 上限的風險。
