# letsMeet

**會議現場即時逐字稿 + AI 追問助手。**

開會時按錄音,你方聽到對方說的話會即時轉成逐字稿;按「產生問題」,AI 從你的視角生成 3-5 條你應該追問的問題,避免會議結束才想起來該問什麼。結束會議後自動歸檔:AI 產標題、整理結構化會議記錄、抽出待辦(負責人 / 事項 / 期限)進跨會議追蹤看板,整個會議庫可全文搜尋。

![letsMeet cockpit 介面示意圖](frontend/letsmeet-cockpit.png)

> **介面示意圖**:頂部是會議標題與歷史會議;下方單一錄音膠囊(錄音/停止、計時、音量波形)旁放上傳與匯出。三欄卡片:左「會議背景」範本與角色,中「重點摘要 + 逐字稿」,右「建議追問 + 問 AI」。

![letsMeet cockpit 實際運行畫面:產問完成後的建議追問與頁尾模型資訊](frontend/letsmeet-cockpit-real.png)

> **實際運行畫面**(上傳 19 秒測試錄音後的線上輸出):中間是 AI 整理的「重點摘要」與帶時間戳的逐字稿,下方是自動歸檔的會議記錄;右側「建議追問」每題附判斷依據。頁尾標示實際使用的模型:逐字稿 `Breeze-ASR-25-ct2`、AI `gemma-4-26B-A4B-it-AWQ-4bit`。

<img src="docs/images/mobile.png" width="320" alt="手機版:分頁切換逐字稿/建議追問/背景,底部浮動錄音列">

> **手機版**:逐字稿 / 建議追問 / 背景用分頁切換,建議追問有題數徽章;錄音、上傳、匯出、儲存固定在底部浮動列。

![會議庫全文搜尋:輸入 ISMS 即時列出命中會議與高亮片段](docs/images/fts-search.png)

> **全文搜尋**:在歷史會議輸入關鍵字,FTS5 跨標題 / 摘要 / 逐字稿 / 會議記錄 / 追問即時檢索,命中片段黃底高亮;受 PIN 保護的會議只列 meta、不外洩內文片段。

![跨會議待辦追蹤看板:每筆待辦帶負責人、期限與來源會議,打勾即結案](docs/images/action-board.png)

> **待辦追蹤**:歸檔時 AI 自動從逐字稿抽出待辦(負責人 / 事項 / 期限),「待辦追蹤」分頁聚合所有會議的未結項,打勾即結案並同步回資料庫。

---

## 特色

- **即時逐字稿**:WebSocket 串流 PCM16 音訊,faster-whisper 在 server 端轉錄並即時推回前端
- **上傳音檔分析**:沒現場錄到也能把既有錄音檔(WAV/MP3/M4A/…)整檔丟上來,後端批次轉錄後以帶「檔內真實時間戳」的逐字稿串流回填,照樣走產問 / 摘要 / 問 AI / 儲存的同一套分析鏈路
- **AI 追問**:把累積逐字稿丟給任何 OpenAI-compatible LLM(預設接公司共用 vLLM 的 gemma-4-26B,可換 OpenAI/Ollama/LM Studio)
- **即時 Chat**:邊開會邊跟 AI 來回對談 — 問「對方剛剛對交期怎麼說」、討論「接下來該追問什麼」,回覆 SSE streaming 逐字浮現,對話只存前端記憶體
- **重點摘要折疊**:每次產問順手把該批新發言壓成條列重點,主畫面只看摘要、原文預設折疊,需要核對時再展開
- **結構化會議記錄**:結束會議(或上傳音檔轉錄完成)自動把整場逐字稿整理成一份 Markdown 會議記錄(結論、決議、討論脈絡),不用事後自己整理
- **現場可編輯**:重點摘要與會議記錄在畫面上點擊即改,AI 整理錯的地方當場修,存檔存的是修過的版本
- **結束自動歸檔**:按「結束會議」自動存進會議庫(AI 順手產一句標題預填,可覆寫),不再依賴「記得按儲存」
- **會議庫全文搜尋**:SQLite FTS5(trigram)跨標題、摘要、逐字稿、會議記錄、追問全文檢索,命中片段以高亮顯示;短於 3 字的查詢自動退回子字串比對,中文兩字詞照樣搜得到
- **待辦結構化 + 跨會議追蹤**:歸檔時 AI 從逐字稿抽出待辦(負責人 / 事項 / 期限)存進 DB;「歷史會議 → 待辦追蹤」聚合所有會議的未結待辦,打勾即結案 — 「上次說好的事做了沒」一頁看完
- **會議記錄持久化**:標題、重點摘要、完整逐字稿、會議記錄、追問、待辦全存 SQLite,之後在「歷史會議」清單翻閱、展開重看(無登入,用填寫者標記歸屬)
- **PIN 保護**:存會議時可設 4 位數 PIN;清單與搜尋只回 `is_protected` 旗標、不外洩內容與命中片段,要看詳情得帶對 PIN(缺/錯一律 401),由建立者自行設定(內網 demo,明碼存)
- **產問去重**:把畫面上已有的問題一併餵給 LLM,叫它別重複或產出意思相近的題目,寧可少問也不灌水
- **增量聚焦**:游標只把「上次產問後的新發言」送 LLM,舊內容轉成背景摘要,問題緊扣對話最新部分
- **雙欄脈絡**:「我的角色與重點」+「會議資訊」兩欄,引導 AI 站在你的視角提問
- **GPU 加速轉錄**:`DEVICE=cuda` + `COMPUTE_TYPE=int8_float16` 時 ASR 上 GPU,實測 RTF 從 2.85 降到 0.27~0.30(1 小時錄音約 18 分鐘轉完)
- **錄音匯出 WAV**:停止錄音時把整場音訊打包成標準 WAV 下載,留存原始錄音
- **滑動視窗摘要**:超過 6000 字會議自動摘要前段,保留最近 4000 字原文給 LLM
- **零 build step 前端**:純 vanilla HTML/JS,沒有 React/Vue/Webpack,改 CSS 直接 reload
- **三件套 docker-compose**:backend(FastAPI) + frontend(nginx) + caddy(HTTPS)

---

## 架構

```mermaid
flowchart LR
    Browser["瀏覽器<br/>AudioWorklet"] -->|PCM16 WS| Caddy["Caddy<br/>:443 HTTPS"]
    Caddy --> Frontend["frontend<br/>nginx :80"]
    Frontend -->|/api/ 反代| Backend["backend<br/>FastAPI :8000<br/>+ faster-whisper"]
    Backend -->|OpenAI API| LLM["LLM<br/>(自己接)"]
```

| 元件 | 技術 | 角色 |
|---|---|---|
| `frontend/` | nginx + vanilla JS + AudioWorklet | 收音、顯示逐字稿、產問題 UI |
| `backend/` | FastAPI + faster-whisper | WS 轉錄 / `/api/questions`、`/api/digest`、`/api/chat`(SSE)LLM 橋接 |
| `caddy/` | Caddy v2 | HTTPS 反代(secure context 麥克風才開) |

---

## Quick Start

### 1. 你需要

- Docker 24+ / Docker Compose v2
- 一個 OpenAI-compatible LLM endpoint(自己有就用,沒有可以接 [Ollama](https://ollama.com) / [LM Studio](https://lmstudio.ai) 本機跑)
- 麥克風

### 2. 設環境

複製 `.env.example` → `.env`,改成你的 LLM endpoint:

```bash
cp .env.example .env
# 編輯 .env:
#   LLM_BASE_URL=http://你的-llm:8001/v1
#   LLM_MODEL=你的模型名
```

### 3. 起服務

```bash
docker compose up -d --build
```

首次 build 會花 5-15 分鐘(預載 Whisper ASR 模型 `phate334/Breeze-ASR-25-ct2`)。

### 4. 開頁面

| 用途 | URL |
|---|---|
| HTTPS(推薦,麥克風才會開) | `https://localhost:8444` |
| HTTP(只能看畫面,錄音會失敗) | `http://localhost:8082` |

> **為什麼一定要 HTTPS?** 瀏覽器規定 `AudioWorklet` 跟 `getUserMedia` 只在 secure context 給用 — HTTPS 或 `localhost` 都算。

預設 Caddy 用 `tls internal` 自簽憑證,Chrome 第一次會跳警告,按「進階 → 繼續前往」即可(內網 demo 用)。

---

## AI 模型切換(Claude / gemma4)

右上角「AI 模型」選單切換產問、摘要、問 AI、會議記錄、標題、待辦抽取所用的模型。

| 引擎 | 設定 | 未設定時 |
|------|------|---------|
| `vllm` | `LLM_BASE_URL`、`LLM_MODEL`,選單名稱 `LLM_LABEL` | 選項停用 |
| `claude` | `CLAUDE_TOKEN_FILE` 指向的檔案內容(`claude setup-token` 產生的 OAuth token),可選 `CLAUDE_MODEL` | 選項顯示「未設定」並停用,預設改用 `vllm` |

- 前端以 `X-LLM-Engine: claude|vllm` header 指定引擎;沒帶時用預設(有 token 用 claude,否則 vllm)。
- 指定的引擎未設定或不存在 → `400 {"error": "... 未設定"}`。
- token 檔權限 600 時,容器內 `appuser` 的 uid 要等於檔案屬主:build arg `APP_UID`(見 `docker-compose.override.yml`)。

### `GET /api/engines`

```json
{ "engines": [{ "code": "claude", "label": "Claude", "ready": false },
              { "code": "vllm", "label": "gemma4 26B", "ready": true }],
  "default": "vllm" }
```

---

## API

### `WS /api/stream`

前端透過 AudioWorklet 把 PCM16 LE / 16kHz / mono 切成 30ms 一包送上來。

Server 回:
- `{"type":"connected"}` — 連線成功
- `{"type":"processing"}` — 收到一段音訊,送 ASR 中
- `{"type":"transcription","text":"..."}` — 一段逐字稿
- `{"type":"error","message":"..."}` — 錯誤

### `POST /api/transcribe-file`

上傳既有錄音檔整檔批次轉錄。請求 body 為**原始音檔 bytes**(`Content-Type: application/octet-stream`,不走 multipart,免 python-multipart 依賴),可帶 `X-Filename` header(URL-encoded,僅記 log)。faster-whisper 後端會逐段串流(帶檔內真實時間戳);whisper.cpp / transformers 後端無法逐段串流,則以 ffmpeg 轉 16k mono WAV 後一次轉錄回單段(`t=0`)。

回應為 **SSE**(`text/event-stream`):
- `{"type":"segment","t":0.0,"end":2.84,"text":"..."}` — 一段逐字稿(`t`/`end` 為秒)
- `{"type":"done","segments":12}` — 全部轉完,附段數
- `{"type":"error","message":"..."}` — 轉錄 / 解碼失敗
- 結尾一律送 `data: [DONE]`

錯誤碼:
- `422` — body 為空
- `413` — 超過 `UPLOAD_MAX_BYTES`(預設 200MB;nginx `client_max_body_size` 已一併對齊)

### `POST /api/questions`

```json
{
  "transcript": "要聚焦提問的逐字稿(增量模式＝上次產問後的新行)",
  "prior_summary": "(可選) 上次回傳的 summary,讓 server 跳過摘要",
  "older_transcript": "(可選) 游標前已問過的舊原文;無 prior_summary 時由 server 摘要成背景並回傳",
  "context": "(可選) 你的角色與重點＋會議資訊,引導 AI 提問方向",
  "asked_questions": ["(可選) 畫面上已有的問題清單,讓 AI 避免重複或近似"]
}
```

回應:

```json
{
  "questions": [
    {"q": "驗收標準是?", "why": "對方未說明"},
    {"q": "誰能拍板?",   "why": "對方說『回去問』"}
  ],
  "summary": "(可選) 滑動視窗摘要,前端 cache 後回傳",
  "truncated": false
}
```

錯誤碼:
- `422` — transcript 為空
- `502` — LLM 回非 JSON / HTTP 錯誤
- `504` — LLM 超時

每個 response 都帶 `X-Request-Id` header 方便 trace。

### `POST /api/digest`

把一批逐字稿壓成條列重點(產問時前端自動呼叫,只整理「本批新發言」)。

```json
{ "transcript": "要整理成重點的逐字稿" }
```

回應:

```json
{ "summary": "- 甲方要求交期提前到月底\n- 驗收標準尚未敲定" }
```

錯誤碼:`422`(transcript 為空)/ `502`(LLM HTTP 錯誤)/ `504`(LLM 超時)。

> 前端對每段摘要各自呼叫一次。某段失敗時該段顯示「(這段摘要產生失敗)」+「重新生成」按鈕,點了只重跑那一段(不影響已成功的其他段)。

### `POST /api/minutes`

結束會議時把**整場**逐字稿整理成結構化會議記錄 Markdown(前端在結束會議 / 上傳轉錄完成後自動呼叫)。

```json
{ "transcript": "整場會議逐字稿", "context": "(可選) 會議背景" }
```

回應:`{ "minutes": "## 會議記錄\n..." }`。錯誤碼:`422`(transcript 為空)/ `502` / `504`。

### `POST /api/title`

用逐字稿產一句會議標題,供儲存表單自動預填(使用者可覆寫)。

```json
{ "transcript": "會議逐字稿全文" }
```

回應:`{ "title": "與甲方確認交期與驗收標準" }`。錯誤碼:`422` / `502` / `504`。

### `POST /api/chat`

跟 AI 即時對談。**SSE streaming** 回覆,逐 token 吐。對話歷史由前端帶(存記憶體),逐字稿 / 會議背景 / 已產問當脈絡注入。

```json
{
  "messages": [{"role": "user", "content": "對方對交期是怎麼說的?"}],
  "transcript": "(可選) 逐字稿脈絡",
  "context": "(可選) 你的角色與重點＋會議資訊",
  "asked_questions": ["(可選) 已產出的問題清單"]
}
```

回應為 `text/event-stream`,逐片:

```
data: {"delta": "對方"}

data: {"delta": "說月底"}

data: [DONE]
```

`422`:messages 為空或內容全空白。連線建立後的上游錯誤(超時 / HTTP)走 `data: {"error":"..."}` 事件而非 HTTP code。

### `POST /api/meetings`

存一場會議記錄(摘要＋逐字稿＋追問)。

```json
{
  "title": "與甲方交期會議",
  "owner": "YC",
  "context": "(可選) 角色＋會議資訊",
  "summary": "(可選) 重點摘要",
  "transcript": "(可選) 完整原始逐字稿",
  "questions": [{"q": "驗收標準?", "why": "未說明"}],
  "minutes": "(可選) 結構化會議記錄 Markdown",
  "pin_code": "(可選) 4 位數字 PIN;設了之後讀詳情需帶對 PIN"
}
```

回應:`{"id": 1}`。`422`:title 或 owner 為空,或 `pin_code` 非 4 位數字。

### `PUT /api/meetings/{id}`

部分更新既有會議(自動歸檔後補會議記錄 / 現場編輯摘要 / 改標題)。**只更新 request 有出現的欄位**;可改 `title` / `owner` / `summary` / `transcript` / `questions` / `minutes` / `pin_code`。該場已設 PIN 時須帶 `pin` 驗證。

```json
{ "summary": "改過的重點摘要", "pin": "1234" }
```

回應:`{"id": 1}`。`404`:找不到 / `401`:PIN 錯誤或未提供 / `422`:title 給了但為空,或 `pin_code` 非 4 位數字。

### `GET /api/meetings`

歷史會議列表(輕量欄位,依時間新到舊)。可選 `?owner=YC` 篩選歸屬。**不外洩 `pin_code`**,只回 `is_protected` 旗標標示是否上鎖。

```json
{ "meetings": [{"id": 1, "title": "與甲方交期會議", "owner": "YC", "created_at": "2026-05-28T...", "is_protected": true}] }
```

### `GET /api/meetings/search?q=關鍵字&limit=50`

會議庫全文搜尋(FTS5 trigram),跨標題 / 摘要 / 逐字稿 / 會議記錄 / 追問。查詢短於 3 字時自動退回 LIKE 子字串比對(trigram 至少要 3 字,中文兩字詞靠這條)。回輕量 meta + 命中片段 `snippet`(命中處以 `[ ]` 標記,前端渲染成高亮);**受 PIN 保護的場 `snippet` 一律為 `null`**,只回 meta,詳情仍要驗 PIN。`limit` 上限 100。

```json
{ "meetings": [{"id": 2, "title": "0715ISMS 會議", "owner": "Vanessa", "created_at": "...", "is_protected": false, "snippet": " … 本次[ISMS]稽核範圍 … "}], "query": "ISMS" }
```

### `POST /api/meetings/{id}/action-items`

從逐字稿抽出結構化待辦(負責人 / 事項 / 期限),**覆寫**存進該場會議(前端在自動歸檔後呼叫)。該場已設 PIN 時須帶 `pin`。LLM 抽取失敗回空陣列,不擋歸檔流程。

```json
{ "transcript": "整場逐字稿", "context": "(可選) 會議背景", "pin": "(該場已設 PIN 時必帶)" }
```

回應:`{"meeting_id": 26, "action_items": [{"id": 2, "assignee": "小王", "task": "整理需求規格書寄給客戶", "due": "下週五", "status": "open", ...}]}`。`404` / `401`(PIN 錯)。

### `GET /api/meetings/{id}/action-items`

單場會議的待辦清單(含已結案;只回待辦文字,不含逐字稿,不受 PIN 限制)。

### `GET /api/action-items?status=open`

跨會議待辦追蹤看板:所有會議的未結待辦,每筆附來源 `meeting_title` / `meeting_created_at`,依會議時間新到舊排。目前只支援 `status=open`,帶其他值回 `422`。

### `PATCH /api/action-items/{item_id}`

改單筆待辦狀態(打勾結案 / 重開):`{"status": "done"}`。`422`:status 非 `open`/`done` / `404`:找不到該筆。

### `GET /api/meetings/{id}`

單場會議完整內容(摘要＋逐字稿＋會議記錄＋追問)。受保護的會議需帶 `?pin=1234`。回應**不含 `pin_code`**。

- `404`:找不到該場會議
- `401`:會議受保護,但未提供或 PIN 錯誤 → `{"error": "PIN 錯誤或未提供", "pin_required": true}`

```json
{
  "id": 1, "title": "與甲方交期會議", "owner": "YC",
  "context": "...", "created_at": "2026-05-28T...",
  "summary": "- 重點一\n- 重點二", "transcript": "完整逐字稿",
  "minutes": "## 會議記錄\n...",
  "questions": [{"q": "驗收標準?", "why": "未說明"}]
}
```

### `GET /api/health`

```json
{"status":"ok","backend":"faster-whisper","model":"phate334/Breeze-ASR-25-ct2"}
```

---

## 設定

`docker-compose.yml` / `.env` 可調。下表變數都已在 `docker-compose.yml` 的 `backend.environment` 以 `${變數:-預設值}` 映射,寫進 `.env` 後 `docker compose up -d` 即生效:

| Env | 預設 | 說明 |
|---|---|---|
| `STREAM_MODEL` | `phate334/Breeze-ASR-25-ct2` | ASR 模型(HuggingFace ID) |
| `DEVICE` | `cpu` | `cpu` / `cuda` / `auto` |
| `COMPUTE_TYPE` | `int8` | `int8`(CPU)/ `int8_float16` 或 `float16`(GPU)。GPU 實測 `int8_float16` RTF 0.27~0.30 |
| `ASR_BACKEND` | `faster-whisper` | `faster-whisper` / `transformers` |
| `MAX_CONNECTIONS` | `20` | 同時 WS 連線上限 |
| `LLM_BASE_URL` | `http://vllm-5090.wezoomtek.com.tw/v1` | OpenAI-compatible endpoint |
| `LLM_MODEL` | `cyankiwi/gemma-4-26B-A4B-it-AWQ-4bit` | 模型名 |
| `LLM_TEMPERATURE` | `0.2` | LLM 溫度 |
| `LLM_MAX_TOKENS_QUESTIONS` | `1024` | 追問產製的輸出上限(tokens) |
| `LLM_MAX_TOKENS_SUMMARY` | `800` | 前段摘要／重點摘要的輸出上限 |
| `LLM_MAX_TOKENS_MINUTES` | `1500` | 會議記錄的輸出上限 |
| `LLM_MAX_TOKENS_ACTION_ITEMS` | `800` | 待辦抽取的輸出上限 |
| `LLM_MAX_TOKENS_TITLE` | `40` | 會議標題的輸出上限 |
| `LLM_MAX_TOKENS_CHAT` | `1024` | AI 對話的輸出上限 |
| `LLM_CONNECT_TIMEOUT` | `10` | 連線逾時(秒) |
| `LLM_TIMEOUT` | `120` | 讀取逾時(秒) |
| `LLM_MAX_RETRIES` | `2` | 503／429／5xx、連線錯誤、逾時的重試次數(首發之外) |
| `LLM_RETRY_BACKOFF_BASE` | `1.0` | 退避秒數基準,第 n 次重試前等 base × 2^(n-1) 秒 |
| `LETSMEET_DB_PATH` | `/data/letsmeet.db` | SQLite 會議記錄路徑(docker volume) |

---

## 開發

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
LLM_BASE_URL=http://你的-llm:8001/v1 \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend

純 vanilla,沒 build step。改 `frontend/assets/*.js` / `*.css` 直接 reload 瀏覽器即可。

```bash
cd frontend
python -m http.server 8082
# 開 http://localhost:8082(僅當 backend 跑在同 8000 port 時可用)
```

### 測試

```bash
cd backend && pytest --cov=app --cov-report=term-missing -q
```

目前 120 passed。需要真 ASR 模型的路徑標 `# pragma: no cover`,屬 integration smoke。

---

## 為什麼自己寫一個

市面上 Otter / tl;dv / Read.ai 都是把音訊送到雲端、訂閱制、會議結束才看到摘要。letsMeet:

1. **完全本地**:音訊不離開你的內網
2. **會議中就有 AI 追問**:不是事後摘要,是讓你**現場**問出對的問題
3. **接你自己的 LLM**:Gemma / Llama / GPT-4 / 任何 OpenAI-compatible 都行
4. **零框架、零 build**:前後端合計約 5000 行 vanilla JS + FastAPI,沒有 React/Webpack/ORM,單人可維護
