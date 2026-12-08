# AI Token Counter — 跨產品統一 Token 計算標準 Skill

本專案提供一套跨產品、跨 AI 供應商的統一 Token 計算標準與可執行 Skill（`ai-token-counter`），讓所有產品與 AI Agent 共用同一份規則、同一套 Schema 與同一支零外部依賴的核心腳本。

## 一、目錄結構

```text
.agents/skills/ai-token-counter/
├── SKILL.md                                  # Agent 載入入口與操作流程
├── references/
│   ├── standard-spec.md                      # 四層公信力分級與統一輸出 Schema 規範
│   └── provider-matrix.json                  # 供應商、端點、詞表與估算係數單一真相來源
├── scripts/
│   └── token_counter.py                      # 零依賴 Python 3 CLI 與可匯入模組
├── examples/
│   ├── preflight_request.json                # 事前計算範例（含 system / messages / tools）
│   └── postflight_usage_samples.json         # 各家 API 原始 usage 回傳範例
└── tests/
    └── test_token_counter.py                 # 單元測試
```

## 二、跨產品導入方式

### 方式 A：其他專案直接從 GitHub 引入（推薦）
1. **以 Git Submodule 嵌入（鎖定版本，利於多產品同步升級）**：
   ```bash
   git submodule add https://github.com/zip123z/AI-Token-Counter.git vendor/ai-token-counter
   mkdir -p .agents/skills
   ln -s ../../vendor/ai-token-counter/.agents/skills/ai-token-counter .agents/skills/ai-token-counter
   ```
2. **本機全域掛載（供本機所有 Antigravity / Agent 專案共用）**：
   ```bash
   git clone https://github.com/zip123z/AI-Token-Counter.git ~/AI-Token-Counter
   mkdir -p ~/.agents/skills
   ln -s ~/AI-Token-Counter/.agents/skills/ai-token-counter ~/.agents/skills/ai-token-counter
   ```

### 方式 B：供其他產品程式碼直接整合（Python / Node.js / Go / Java）
* **Python 專案**：直接匯入 `token_counter.py` 呼叫 `count_tokens()` 與 `normalize_usage()`。
* **非 Python 專案**：透過子程序（Subprocess）呼叫 `token_counter.py`，以標準 JSON（stdin / stdout）交換 `TokenReport`（Schema `1.0.0`）。

### 選配升級（啟用 Tier 2 離線官方分詞器）
核心腳本僅需 Python 3 標準函式庫即可執行 Tier 0、Tier 1 與 Tier 3。若需在無網路環境下啟用特定供應商的 Tier 2 離線分詞器，可視需求安裝對應套件：

```bash
pip install tiktoken            # OpenAI / Azure OpenAI 離線官方分詞器
pip install mistral-common      # Mistral AI 離線官方分詞器
pip install transformers        # DeepSeek / Llama / Qwen / Gemma 本地分詞器
pip install boto3               # AWS Bedrock Tier 1 CountTokens API
```

## 三、快速驗證

```bash
# 1. 執行單元測試
python3 -m unittest discover -s .agents/skills/ai-token-counter/tests -v

# 2. 檢查環境金鑰與套件狀態
python3 .agents/skills/ai-token-counter/scripts/token_counter.py check-env
```
