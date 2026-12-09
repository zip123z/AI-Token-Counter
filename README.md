# AI Token Counter — 跨產品統一 Token 與費用計算標準（v2.0.0）

本專案提供一套跨產品、跨語言、跨 AI 供應商的統一 Token 與費用計算標準（`ai-token-counter` Skill v2.0.0），讓 Python 後端、Node.js 服務、Cloudflare Workers 邊緣運算與 AI Agent 共用同一份定價表、同一套 `TokenReport` + `CostReport` Schema 與雙語言零依賴核心模組。

## 一、三層架構與目錄結構

```text
.agents/skills/ai-token-counter/
├── SKILL.md                                  # Agent 載入入口與操作流程
├── references/
│   ├── standard-spec.md                      # v2.0.0 三層架構、四層分級與計費規則
│   ├── provider-matrix.json                  # 供應商端點、詞表與估算係數單一真相來源
│   └── pricing-table.json                    # 各模型每百萬 Token 費率、快取折價與單張圖像備援價
├── scripts/
│   ├── token_counter.py                      # 零依賴 Python 3 CLI 與可匯入模組
│   └── token_counter.mjs                     # 零依賴 ES Module（Cloudflare Workers / Node 22+ / 瀏覽器）
├── examples/
│   ├── preflight_request.json                # 事前計算範例（含 system / messages / tools）
│   ├── postflight_usage_samples.json         # 7 家供應商原始 usage 回傳範例
│   └── parity_vectors.json                   # Python 與 JS 雙語言逐位一致測試向量
└── tests/
    ├── test_token_counter.py                 # Python 單元測試與 Parity 驗證
    └── test_token_counter.mjs                # Node.js 單元測試與 Parity 驗證
```

## 二、跨產品導入方式

### 1. Cloudflare Workers / Node.js / Edge 專案（直接使用零依賴 ES Module）
```js
import { normalizeUsage, countTokens, estimateTtsUsage } from './vendor/ai-token-counter/.agents/skills/ai-token-counter/scripts/token_counter.mjs';

// 事後帳務正規化（Tier 0：自動回傳 tokens + USD/TWD cost）
const report = normalizeUsage(openAiResponseJson, { provider: 'openai' });

// 事前輸入預估（Tier 1 官方 API -> Tier 3 校準估算）
const preflight = await countTokens({
  provider: 'openai',
  model: 'gpt-4.1-mini',
  text: '繁體中文系統規劃構想',
  apiKey: env.OPENAI_API_KEY
});

// 純二進位 TTS 音訊串流估算（明確標示 authoritative: false）
const ttsReport = estimateTtsUsage('歡迎使用構想研究所語音導覽', { speed: 1.0 });
```

### 2. Python 專案與 CLI
```bash
# 事後正規化與計費
python3 .agents/skills/ai-token-counter/scripts/token_counter.py normalize \
  --provider auto --input response.json

# 事前計算（Tier 1 -> Tier 2 -> Tier 3）
python3 .agents/skills/ai-token-counter/scripts/token_counter.py count \
  --provider openai --model gpt-4.1-mini --text "繁體中文測試"

# 檢視單一真相定價表 / 估算 TTS
python3 .agents/skills/ai-token-counter/scripts/token_counter.py pricing
python3 .agents/skills/ai-token-counter/scripts/token_counter.py estimate-tts --text "語音導覽測試"
```

### 3. 以 Git Submodule 嵌入多產品線
```bash
git submodule add https://github.com/zip123z/AI-Token-Counter.git vendor/ai-token-counter
mkdir -p .agents/skills
ln -s ../../vendor/ai-token-counter/.agents/skills/ai-token-counter .agents/skills/ai-token-counter
```

## 三、雙語言一致性驗證

```bash
# 1. Python 單元測試與跨語言測試向量驗證
python3 -m unittest discover -s .agents/skills/ai-token-counter/tests -v

# 2. Node.js 22+ 單元測試與跨語言測試向量驗證
node --test .agents/skills/ai-token-counter/tests/test_token_counter.mjs
```

## 四、跨系統通用整合提示詞（一鍵交給 AI 實作）

若要在其他系統（如排班系統、CRM、ERP、SaaS 產品）快速導入相同架構的「AI 真實 Token 與預估費用」後端紀錄、查詢 API 與前端 KPI／明細彈窗，可直接複製使用本儲存庫提供的通用設計提示詞：

* 通用提示詞文件：[PROMPTS/integration-prompt.md](./PROMPTS/integration-prompt.md)
* 使用方式：複製該文件內的提示詞區塊，依目標專案替換 `[專案名稱]`、`[業務歸屬鍵]` 與 `[功能中文對照表]` 後貼給 AI 開發助手即可自動導入 `AI-Token-Counter` Git Submodule 與完整前後端實作。
