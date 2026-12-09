# 跨系統通用整合提示詞：AI 真實 Token 與預估費用追蹤

將以下提示詞複製給你的 AI 開發助手（並依專案需求替換方括號 `[...]` 內的項目），即可在任意 Web / API / 邊緣運算系統中快速建立與 `AI-Token-Counter` v2.0.0 一致的後端計費架構與前端用量檢視介面。

---

```markdown
請在「[專案名稱]」中實作「AI 真實 Token 與預估費用」追蹤與檢視功能，統一採用 `AI-Token-Counter` v2.0.0 標準與以下前後端設計規格：

### 一、核心計算引擎（共用 Git Submodule）
1. 以 Git Submodule 掛載公開共用庫 `https://github.com/zip123z/AI-Token-Counter.git` 至 `vendor/ai-token-counter`：
   - JavaScript / TypeScript / Cloudflare Workers / Node.js 22+ 專案：直接匯入 `vendor/ai-token-counter/.agents/skills/ai-token-counter/scripts/token_counter.mjs`，使用 `getPricingTable`、`resolveModelPricing`、`normalizeUsage`、`estimateCost`、`estimateTtsUsage`。
   - Python 專案：匯入或呼叫 `vendor/ai-token-counter/.agents/skills/ai-token-counter/scripts/token_counter.py`。
   - 嚴禁在專案內重複硬編碼模型費率表或 Token 計算公式，所有定價與換算匯率皆以 Submodule 內的 `references/pricing-table.json` 為唯一真相來源（支援日期快照前綴比對、快取輸入折價、圖像單張備援計費、USD 轉 TWD 匯率預設 32.5 並可由環境變數 `USD_TO_TWD` 覆寫）。
   - 若專案使用 GitHub Actions（CI / Deploy），請同步於 `actions/checkout@v4` 加入 `submodules: recursive`。

### 二、資料層與紀錄規則
1. 建立 `ai_usage_logs` 資料表（依本專案資料庫引擎 SQLite / D1 / PostgreSQL / MySQL 調整型別），欄位包含：
   - `id`（UUID 主鍵）
   - `[業務歸屬鍵，例如：project_id / tenant_id / unit_id / session_id]`（可為 NULL，用於區分單一業務範圍與全系統累計）
   - `action`（功能代碼，並於後端維護中文 `ACTION_LABELS` 對照表，例如：[填入本專案主要 AI 功能名稱]）
   - `provider`（`openai` / `google` / `anthropic` / `deepseek` / `bedrock` 等）
   - `model`（實際回傳之模型名稱）
   - `input_tokens`、`cached_input_tokens`、`output_tokens`、`total_tokens`
   - `estimated_usd`（小數點後 6 位）
   - `usage_source`（`actual` 代表供應商 API 真實回傳；`estimated` 代表無 usage JSON 回傳如 TTS 串流之字數估算）
   - `created_at`（ISO-8601 UTC 時間字串）
   - 建立索引：`(created_at DESC)` 與 `([業務歸屬鍵], created_at DESC)`。
2. 每次後端呼叫 AI API 完成後：
   - 優先透過 `normalizeUsage()` 擷取供應商回傳之真實 Token（Tier 0）；僅於純串流無 usage 回傳之端點（如 TTS）使用 `estimateTtsUsage()` 並標記 `usage_source = 'estimated'`（Tier 3）。
   - 寫入 `ai_usage_logs`，並於 HTTP Response Header 回傳 `X-AI-Usage`（JSON 格式，含 `id`、各類 Token 數、`estimatedUsd`、`usageSource`、`tier`、`authoritative`），供前端即時更新用量顯示。

### 三、查詢 API 規格（`GET /api/ai-usage`）
1. 支援查詢參數：`[業務歸屬鍵參數]`（選填）、`days`（7 / 30 / 90 / 365，預設 30）、`limit`（預設 40，上限 100）。
2. 回傳 JSON 結構：
   - `usdToTwd`、`pricingEffectiveDate`、`tokenCounterVersion`、`pricing`（含 `input`、`cachedInput`、`output`、`perImageUsd`、`provider`）
   - `workspace`: `{ allTime, period, today, days }`（今日統計以 `Asia/Taipei` UTC+8 凌晨 00:00 為界）
   - `scope`（單一業務範圍之 `allTime`，若未指定則為 `null`）
   - `byModel`（依 `provider, model` 彙總，依費用降冪排序）
   - `byAction`（依 `action` 彙總，附中文 `actionLabel`）
   - `recent`（最新 N 筆明細）

### 四、前端 UI 呈現方式
1. **頂部常駐用量膠囊（Pill Button）**：
   - 顯示格式：`AI {精簡Token} · ${USD}`（例如 `AI 12.4K · $0.0060`，尚無紀錄時顯示 `AI 用量`）。
   - 數值格式化規則：
     - Token：`>= 1,000,000` 顯示 `X.XXM`、`>= 10,000` 顯示 `XX.XK`、`>= 1,000` 顯示 `X.XXK`。
     - USD：`< 0.01` 顯示 4 位小數、`< 1` 顯示 3 位小數、`>= 1` 顯示 2 位小數。
     - TWD：`< 1` 顯示 2 位小數、`< 100` 顯示 1 位小數、`>= 100` 四捨五入千分位整數（`NT$ 120`）。
   - 每次 AI API 回應若帶有 `X-AI-Usage` Header，前端立即累加更新膠囊數值，不需重整頁面。
2. **點擊膠囊開啟「AI 真實 Token 與預估費用」彈出視窗（寬度 `min(95vw, 860px)`）**：
   - **頂部工具列**：左側分頁切換（「目前範圍累計」／「全系統統計」），右側於全系統模式提供區間下拉選單（近 7 / 30 / 90 / 365 天）與「重新整理」按鈕。
   - **四張 KPI 摘要卡片（4 欄自動適應網格）**：
     1. 總 Token 數（副標：真實回傳 N 次 · 估算 M 次）
     2. 輸入 ／ 快取 ／ 輸出（副標：快取輸入命中率 X%）
     3. 預估費用 USD（強調底色卡片；副標：參考台幣約 NT$ X，匯率 32.5）
     4. 全系統今日 ／ 累計費用（副標：今日 N 次 · 累計 M 次與總 Token）
   - **三張統計明細表**：
     1. **依模型統計**：模型（含供應商小字）、次數、輸入（含快取數）、輸出、總 Token、預估費用（USD＋TWD 雙幣顯示）。
     2. **依功能統計**：功能中文名稱、呼叫次數、總 Token、預估費用（USD＋TWD）。
     3. **最近呼叫明細**（固定高度可捲動表格）：時間（`zh-TW` 本地格式）、功能、模型（等寬字體 `code`）、輸入／輸出（含快取）、預估費用、來源標籤（綠色膠囊 `API 真實`／琥珀色膠囊 `字數估算`）。
   - **底部折疊區（`<details>`）**：
     - 標題：「計費基準與費率說明（USD / 每百萬 Token）」
     - 說明文字明確區分 API 真實回傳與字數估算，並註明匯率與以官方帳單為準；展開後呈現系統載入的完整模型費率精簡表（模型、輸入、快取輸入、輸出、單張圖像備援）。

### 五、驗證要求
1. 撰寫單元測試驗證：供應商真實 usage 解析、快取輸入折價、日期快照模型前綴比對、TTS 估算、費用計算精度、API 回傳 `X-AI-Usage` Header 與 `GET /api/ai-usage` 彙總結果。
2. 執行 Submodule 內的測試腳本，確認跨語言計算一致度測試通過。
```
