"""LLM 即時追問產製模組（乙方視角）。

流程（手動觸發，前端按下「生成問題」時呼叫）：
  1. 依累積逐字稿長度，決定是否啟動滑動視窗 + 摘要
  2. 組裝 prompt，呼叫 LLM 產生 3-5 個追問問題
  3. 回傳 {"questions": [{"q","why"}, ...], "summary": str|None, "truncated": bool}

設計原則：
- 無模組層級可變狀態
- 滑動視窗：transcript ≤ SUMMARY_TRIGGER_CHARS 直接送 LLM；否則拆「最近原文」+ 「前段摘要」
- 摘要可由前端 cache 帶回（prior_summary），省去重複摘要 token
- LLM 回傳 JSON 容錯：嚴格 parse → strip markdown 邊界後 parse → 否則拋 LLMOutputFormatError
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app import claude_client
from app.config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_CONNECT_TIMEOUT,
    LLM_MAX_RETRIES,
    LLM_MAX_TOKENS_ACTION_ITEMS,
    LLM_MAX_TOKENS_CHAT,
    LLM_MAX_TOKENS_MINUTES,
    LLM_MAX_TOKENS_QUESTIONS,
    LLM_MAX_TOKENS_SUMMARY,
    LLM_MAX_TOKENS_TITLE,
    LLM_MODEL,
    LLM_RETRY_BACKOFF_BASE,
    LLM_TEMPERATURE,
    LLM_TIMEOUT,
)
from app.engine import ENGINE_CLAUDE

logger = logging.getLogger(__name__)


# ── 滑動視窗常數 ───────────────────────────────────────────────────────────────

SUMMARY_TRIGGER_CHARS = 6000   # transcript 超此值才啟動摘要
WINDOW_RECENT_CHARS = 4000     # 最近原文保留字元數
SUMMARIZE_MAX_CHARS = 500      # 前段摘要上限提示給 LLM


# ── Prompts ───────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """你是一位資深的乙方專案經理，正在參與與甲方的會議。
你的任務：根據甲方剛才說的話（逐字稿），找出「現在該追問」的關鍵問題，
幫助乙方在會議當下釐清需求、降低後續執行風險。

聚焦原則（最重要）：
- 問題要緊扣【最新發言】這段，那是對方「剛剛才講」的內容，也是現在最該追問的。
- 若逐字稿含【先前重點】或【前段重點摘要】，那只是脈絡背景，不要為了它生問題；
  只有當最新發言需要對照背景才看得懂時，才把背景當參考。
- 不要重問背景裡明顯已經釐清、或先前已經追問過的點。

去重原則（重要）：
- 若提供了【已問過的問題】清單，你產的每一題都必須是「新的角度」，
  不可與清單中任何一題相同或意思相近（換句話說、改個措辭但實質一樣也算重複）。
- 如果最新發言能追問的點都已經在清單裡了，寧可少問幾題、甚至只回最有價值的 1 題，
  也不要硬湊數量去重複既有問題。

提問原則（依優先序）：
1. 需求模糊：規格、驗收標準、定義不清的詞
2. 範圍未定：「之後再說」「再看看」「應該」這類保留語
3. 變更管理：誰能拍板、改了算誰的、流程是什麼
4. 時程與資源：里程碑、依賴方、何時給什麼
5. 費用相關：報價依據、額外費用、付款條件

輸出規範：
- 3 到 5 個問題
- 每題包含 q（要問什麼，口語化、可以直接念出來）
- 每題包含 why（為什麼該問，盡量引用對方原話片段）
- 嚴格 JSON 格式，不要 markdown 不要前後綴

輸出範例：
{
  "questions": [
    {
      "q": "您剛提到的『驗收標準』，目前是用哪幾個指標來判定？",
      "why": "對方說『驗收的時候我們再看』，但沒說標準"
    }
  ]
}
"""


USER_PROMPT_TEMPLATE = """以下是甲方的發言逐字稿：

---
{transcript}
---

請依照系統指示，**優先針對【最新發言】**，產出 3-5 個乙方該追問的問題。只輸出 JSON。"""


# 前端已切好「新行 + 舊摘要」時，把新行明確標成最新發言、舊摘要當背景脈絡
RECENT_WITH_PRIOR_TEMPLATE = """【先前重點】（背景脈絡，不要為它生問題）
{prior}

【最新發言】（對方剛講的，請聚焦這段提問）
{recent}"""


CONTEXT_BLOCK_TEMPLATE = """【本場會議背景】（乙方提供，請結合此背景判斷該追問什麼）
{context}

"""


ASKED_BLOCK_TEMPLATE = """【已問過的問題】（這些都問過了，請勿重複或產出意思相近的）
{asked}

"""


RECENT_CHAT_BLOCK_TEMPLATE = """【近期討論】（乙方剛剛和 AI 助理的對話，反映他當下在意的重點，請據此調整追問方向）
{chat}

"""


SUMMARIZE_SYSTEM_PROMPT = f"""你是會議紀錄助理。
請把以下逐字稿濃縮成 {SUMMARIZE_MAX_CHARS} 字內的條列要點，
保留：具體承諾、數字、時程、人名、待釐清項目。
不要客套話，不要加任何解釋。只輸出條列要點本身。"""


# ── Exceptions ────────────────────────────────────────────────────────────────

class LLMOutputFormatError(ValueError):
    """LLM 回傳的內容無法解析成預期的 JSON 結構。"""


# ── 滑動視窗 ──────────────────────────────────────────────────────────────────

def build_context(
    transcript: str,
    prior_summary: str | None = None,
) -> tuple[str, str | None, bool]:
    """依 transcript 長度決定是否啟動滑動視窗。

    Returns:
        (context, summary, truncated)
        - context: 真正送 LLM 的字串
        - summary: 若這次有產生新摘要則回傳；前端可 cache 下次帶回
        - truncated: 是否走了截斷
    """
    text = transcript or ""

    if len(text) <= SUMMARY_TRIGGER_CHARS:
        return text, None, False

    recent = text[-WINDOW_RECENT_CHARS:]
    older = text[:-WINDOW_RECENT_CHARS]

    if prior_summary and prior_summary.strip():
        summary = prior_summary.strip()
        new_summary_for_cache: str | None = None
    else:
        summary = _summarize_sync_placeholder(older)
        new_summary_for_cache = summary

    context = RECENT_WITH_PRIOR_TEMPLATE.format(prior=summary, recent=recent)
    return context, new_summary_for_cache, True


def _summarize_sync_placeholder(older: str) -> str:
    """同步包裝；實際呼叫由 generate_questions 的 async 路徑用 _summarize_async。

    這支 helper 之所以存在，是為了讓 build_context 能在純 unit test 中（不打 LLM）
    回傳可預期的字串。Integration 路徑會繞過它直接呼叫 _summarize_async。
    """
    return f"(尚未摘要的前段 {len(older)} 字)"


# ── LLM 呼叫 ──────────────────────────────────────────────────────────────────
# 線上 LLM 與其他服務共用 GPU：503／429／其他 5xx、連線錯誤、逾時做有上限的指數退避重試。

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def _llm_timeout() -> httpx.Timeout:
    return httpx.Timeout(LLM_TIMEOUT, connect=LLM_CONNECT_TIMEOUT)


def _llm_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if LLM_API_KEY:
        headers["Authorization"] = f"Bearer {LLM_API_KEY}"
    return headers


def _should_retry_llm(exc: Exception) -> bool:
    """503／429／5xx、連線錯誤、逾時重試；其餘 4xx 不重試。"""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS
    return isinstance(exc, httpx.TransportError)


def _retry_delay(attempt: int) -> float:
    """第 attempt 次失敗（從 0 起算）後的等待秒數：base, 2*base, 4*base…"""
    return LLM_RETRY_BACKOFF_BASE * (2 ** attempt)


async def _backoff_or_raise(exc: Exception, attempt: int, *, retryable: bool = True) -> None:
    """可重試且未達上限 → 記 log 並等待；否則把原例外拋出。"""
    if not retryable or attempt >= LLM_MAX_RETRIES or not _should_retry_llm(exc):
        raise exc
    delay = _retry_delay(attempt)
    logger.warning(
        "LLM 呼叫失敗（%s: %s），%.1fs 後重試 %d/%d",
        type(exc).__name__, exc, delay, attempt + 1, LLM_MAX_RETRIES,
    )
    await asyncio.sleep(delay)


def describe_llm_error(exc: Exception) -> str:
    """把 LLM 呼叫失敗轉成給使用者看的訊息。"""
    if isinstance(exc, httpx.TimeoutException):
        return "AI 回應超時（服務可能正忙），已自動重試仍失敗，請稍後再試"
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (429, 503):
            return "AI 服務目前忙碌（排隊已滿），已自動重試仍失敗，請稍後再試"
        if code >= 500:
            return f"AI 服務暫時不可用（HTTP {code}），請稍後再試"
        return f"AI 服務拒絕這次請求（HTTP {code}）"
    if isinstance(exc, httpx.TransportError):
        return "無法連線到 AI 服務，已自動重試仍失敗，請稍後再試"
    return "AI 服務暫時不可用，請稍後再試"


async def _chat_completion(
    system: str,
    user: str,
    *,
    max_tokens: int,
    temperature: float | None = None,
    engine: str | None = None,
) -> str:
    """單輪 chat completion，回傳純文字 content。engine=claude 走 Claude，其餘走 OpenAI 相容 API。"""
    if engine == ENGINE_CLAUDE:
        return await claude_client.complete(system, user)

    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": LLM_TEMPERATURE if temperature is None else temperature,
        "max_tokens": max_tokens,
    }

    url = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"
    async with httpx.AsyncClient(timeout=_llm_timeout()) as client:
        for attempt in range(LLM_MAX_RETRIES + 1):
            try:
                resp = await client.post(url, headers=_llm_headers(), json=payload)
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                await _backoff_or_raise(exc, attempt)

    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMOutputFormatError(
            f"LLM response missing choices[0].message.content: {data!r}"
        ) from exc


async def _summarize_async(older: str, *, engine: str | None = None) -> str:
    """把前段逐字稿濃縮成 ≤ SUMMARIZE_MAX_CHARS 字的條列摘要。"""
    if not older.strip():
        return ""
    content = await _chat_completion(
        SUMMARIZE_SYSTEM_PROMPT,
        older,
        temperature=0.1,
        max_tokens=LLM_MAX_TOKENS_SUMMARY,
        engine=engine,
    )
    return content.strip()


async def summarize(transcript: str, *, engine: str | None = None) -> str:
    """對外：把一段逐字稿壓成條列重點（供 /api/digest）。"""
    return await _summarize_async((transcript or "").strip(), engine=engine)


# ── 會議記錄（結束會議時產一份完整結構化紀錄）────────────────────────────────

MINUTES_SYSTEM_PROMPT = """你是專業會議記錄助理。會議已結束，請把整場逐字稿整理成一份「正式會議記錄」，
供沒參加的人閱讀。用繁體中文、Markdown 條列，依下列固定結構輸出（沒有內容的段落寫「（無）」）：

## 會議重點
- 依主題分組，把討論的核心議題與結論濃縮成條列。保留具體數字、時程、金額、人名。

## 決議事項
- 會議中拍板、達成共識的決定。沒有就寫「（無）」。

## 待辦與負責人
- 誰要做什麼、期限。格式「[負責人] 事項（期限）」，沒提到負責人或期限就省略該括號。

## 待釐清 / 風險
- 尚未有結論、需後續追問或有風險的項目。

規則：
- 只根據逐字稿內容，不要編造沒講到的事。逐字稿模糊處據實寫「（待確認）」。
- 不要客套話、不要前言結語、不要重複逐字稿原文，只輸出上述四段 Markdown。"""


async def generate_minutes(
    transcript: str, context: str | None = None, *, engine: str | None = None
) -> str:
    """對外：把整場逐字稿整理成結構化會議記錄 Markdown（供 /api/minutes）。"""
    text = (transcript or "").strip()
    if not text:
        return ""
    user_content = text
    ctx = (context or "").strip()
    if ctx:
        user_content = f"【會議背景】\n{ctx}\n\n【逐字稿】\n{text}"
    content = await _chat_completion(
        MINUTES_SYSTEM_PROMPT,
        user_content,
        temperature=0.2,
        max_tokens=LLM_MAX_TOKENS_MINUTES,
        engine=engine,
    )
    return content.strip()


# ── 結構化待辦抽取（供跨會議追蹤看板）────────────────────────────────────────

ACTION_ITEMS_SYSTEM_PROMPT = """你是會議記錄助理。從整場逐字稿中抽出「待辦事項」，
輸出嚴格 JSON（不要 markdown 圍欄、不要任何解釋）。每筆待辦三個欄位：
assignee=負責人、task=要做的事、due=期限。

以下是「格式範例」，示範輸出長相，請勿把範例文字抄進結果——只依真實逐字稿填：
{"items": [{"assignee": "小王", "task": "整理需求規格書寄給客戶", "due": "本週五"}, {"assignee": "", "task": "確認伺服器授權數量", "due": ""}]}

規則：
- 只抽真正的待辦/行動項（某人要去做某事）。單純的討論、結論、風險不是待辦。
- task 必填且具體，要寫逐字稿裡真正談到的事，不是上面的範例。
- assignee、due 逐字稿沒提到就填空字串 ""，絕不編造、也不要填「負責人」「期限」這種佔位字。
- 用繁體中文。逐字稿裡沒有任何待辦就回 {"items": []}。
- 只輸出 JSON，一個字都不要多。"""


def parse_action_items_json(raw: str) -> list[dict[str, str]]:
    """把 LLM 回傳解析成待辦 list（每筆含 assignee/task/due）。

    容錯：嚴格 → strip markdown fences → 抓第一個 {...} 區塊。
    無法解析回空 list（待辦是加值資訊，抽不到不該讓整個歸檔失敗）。
    """
    if not raw or not raw.strip():
        return []
    candidates = [raw.strip()]
    fence_match = _MARKDOWN_FENCE_RE.match(raw.strip())
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    brace_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if brace_match:
        candidates.append(brace_match.group(0))

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        cleaned: list[dict[str, str]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            task = str(it.get("task", "")).strip()
            if not task or task in _ACTION_PLACEHOLDER_TASKS:
                continue  # 空 task 或 LLM 照抄 schema 佔位詞 → 丟棄
            assignee = str(it.get("assignee", "")).strip()
            due = str(it.get("due", "")).strip()
            cleaned.append({
                "assignee": "" if assignee in _ACTION_PLACEHOLDER_FIELDS else assignee,
                "task": task,
                "due": "" if due in _ACTION_PLACEHOLDER_FIELDS else due,
            })
        return cleaned
    return []


# LLM（尤其小模型）偶爾照抄 prompt schema 的佔位字，這裡當髒資料濾掉。
_ACTION_PLACEHOLDER_TASKS = {"要做的事", "task", "待辦", "事項"}
_ACTION_PLACEHOLDER_FIELDS = {
    "負責人或空字串", "負責人", "assignee", "期限或空字串", "期限", "due",
}


async def extract_action_items(
    transcript: str, context: str | None = None, *, engine: str | None = None
) -> list[dict[str, str]]:
    """對外：從逐字稿抽出結構化待辦（供歸檔時寫入 action_items 表）。

    LLM 或解析失敗一律回空 list，不拋例外——待辦是加值，不能拖垮歸檔主流程。
    """
    text = (transcript or "").strip()
    if not text:
        return []
    user_content = text
    ctx = (context or "").strip()
    if ctx:
        user_content = f"【會議背景】\n{ctx}\n\n【逐字稿】\n{text}"
    try:
        content = await _chat_completion(
            ACTION_ITEMS_SYSTEM_PROMPT,
            user_content,
            temperature=0.1,
            max_tokens=LLM_MAX_TOKENS_ACTION_ITEMS,
            engine=engine,
        )
    except Exception:  # noqa: BLE001 — 待辦抽取失敗不影響歸檔
        logger.exception("extract_action_items LLM failed")
        return []
    return parse_action_items_json(content)


# ── 會議標題（供儲存表單自動預填）─────────────────────────────────────────────

TITLE_SYSTEM_PROMPT = """你是會議記錄助理。根據提供的會議逐字稿，下一個精簡、具體的標題。
原則：
- 用繁體中文，14 個字以內，不要標點符號結尾。
- 點出會議主題或核心議題，不要寫「會議逐字稿」「會議記錄」這種空話。
- 只輸出標題本身一行，不要任何解釋、引號、前綴。"""


async def generate_title(transcript: str, *, engine: str | None = None) -> str:
    """對外：用逐字稿產一句會議標題（供 /api/title 預填儲存表單）。"""
    text = (transcript or "").strip()
    if not text:
        return ""
    content = await _chat_completion(
        TITLE_SYSTEM_PROMPT,
        text,
        temperature=0.3,
        max_tokens=LLM_MAX_TOKENS_TITLE,
        engine=engine,
    )
    # 防 LLM 回多行 / 引號 / 句尾標點，取第一行去殼
    title = content.strip().splitlines()[0].strip() if content.strip() else ""
    return title.strip("「」\"'　 ").rstrip("。.!！?？")


# ── Chat（streaming）─────────────────────────────────────────────────────────

CHAT_SYSTEM_PROMPT = """你是會議現場的 AI 助理，協助使用者（乙方）即時應對會議。
你能做兩件事：
1. 回答使用者對「目前逐字稿內容」的提問（對方說了什麼、釐清某段在講什麼）。
2. 跟使用者討論「接下來該怎麼問」，幫他想追問方向、措辭、該釐清的點。

原則：
- 根據提供的【逐字稿】【會議背景】【已產生的問題】回答，不要編造逐字稿沒有的事實。
- 回答簡潔、講重點、可直接念出來；該追問的就具體給出問句。
- 用繁體中文。逐字稿沒提到的就老實說「逐字稿沒提到」，不要硬掰。"""


CHAT_CONTEXT_TEMPLATE = """以下是目前的會議脈絡，供你回答時參考。

【會議背景】
{context}

【目前逐字稿】
{transcript}

【已產生的追問問題】
{asked}
"""


def build_chat_messages(
    messages: list[dict[str, str]],
    *,
    transcript: str | None = None,
    context_hint: str | None = None,
    asked_questions: list[str] | None = None,
) -> list[dict[str, str]]:
    """把脈絡（逐字稿／背景／已產問）+ 對話歷史組成 chat messages。

    脈絡併進「唯一一則 system」再接對話歷史 —— 線上 LLM（gemma chat template）
    遇到兩則 system 會直接 500，system 只能有一則。
    """
    asked_clean = [q.strip() for q in (asked_questions or []) if q and q.strip()]
    context_block = CHAT_CONTEXT_TEMPLATE.format(
        context=(context_hint or "").strip() or "（未提供）",
        transcript=(transcript or "").strip() or "（目前還沒有逐字稿）",
        asked="\n".join(f"- {q}" for q in asked_clean) if asked_clean else "（尚未產生）",
    )
    out: list[dict[str, str]] = [
        {"role": "system", "content": f"{CHAT_SYSTEM_PROMPT}\n\n{context_block}"},
    ]
    for m in messages:
        role = m.get("role")
        content = (m.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            out.append({"role": role, "content": content})
    return out


def _flatten_chat_for_claude(messages: list[dict[str, str]]) -> tuple[str, str]:
    """把 build_chat_messages 的結果拆成 (system, 單輪 prompt)；多輪歷史以逐行對話帶入。"""
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    turns = [m for m in messages if m.get("role") in ("user", "assistant")]
    if len(turns) == 1:
        return system, turns[0]["content"]
    lines = [f"{'使用者' if m['role'] == 'user' else 'AI'}：{m['content']}" for m in turns]
    prompt = "以下是到目前為止的對話，請以 AI 身分回覆最後一則使用者訊息。\n\n" + "\n\n".join(lines)
    return system, prompt


async def stream_chat(
    messages: list[dict[str, str]], *, engine: str | None = None
) -> AsyncIterator[str]:
    """Streaming chat completion；逐段 yield content delta 文字。

    上層（routes）負責把 delta 包成 SSE。本函式只處理「打 LLM、解 stream、吐文字」。
    """
    if engine == ENGINE_CLAUDE:
        system, prompt = _flatten_chat_for_claude(messages)
        async for delta in claude_client.stream(system, prompt):
            yield delta
        return

    payload = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": LLM_TEMPERATURE,
        "max_tokens": LLM_MAX_TOKENS_CHAT,
        "stream": True,
    }
    url = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"

    async with httpx.AsyncClient(timeout=_llm_timeout()) as client:
        yielded_any = False
        for attempt in range(LLM_MAX_RETRIES + 1):
            try:
                async with client.stream("POST", url, headers=_llm_headers(), json=payload) as resp:
                    resp.raise_for_status()

                    # 線上 LLM（vLLM）會無視 stream:true 回完整 JSON —— 走非 SSE fallback
                    ctype = resp.headers.get("content-type", "")
                    if "text/event-stream" not in ctype:
                        body = await resp.aread()
                        try:
                            data = json.loads(body)
                            content = data["choices"][0]["message"]["content"]
                        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
                            raise LLMOutputFormatError(
                                f"LLM non-SSE response unparseable: {body[:200]!r}"
                            ) from exc
                        if content:
                            yielded_any = True
                            yield content
                        return

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[len("data:"):].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            delta = chunk["choices"][0]["delta"].get("content")
                        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                            continue
                        if delta:
                            yielded_any = True
                            yield delta
                return
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                # 只在「還沒吐過任何 delta」時重試；串到一半失敗直接拋，避免重複內容
                await _backoff_or_raise(exc, attempt, retryable=not yielded_any)


# ── JSON 容錯解析 ─────────────────────────────────────────────────────────────

_MARKDOWN_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def parse_questions_json(raw: str) -> list[dict[str, str]]:
    """把 LLM 回傳的字串解析成 questions list。

    嚴格 → strip markdown fences → 失敗就拋 LLMOutputFormatError。
    回傳的每個 element 至少包含 q 與 why 兩個 key。
    """
    if not raw or not raw.strip():
        raise LLMOutputFormatError("LLM returned empty content")

    candidates = [raw.strip()]
    fence_match = _MARKDOWN_FENCE_RE.match(raw.strip())
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    # 再退一步：找 raw 內第一個 {...} 區塊
    brace_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if brace_match:
        candidates.append(brace_match.group(0))

    last_err: Exception | None = None
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_err = exc
            continue
        questions = data.get("questions") if isinstance(data, dict) else None
        if not isinstance(questions, list) or not questions:
            last_err = LLMOutputFormatError(f"questions missing or empty: {data!r}")
            continue
        cleaned: list[dict[str, str]] = []
        for item in questions:
            if not isinstance(item, dict):
                continue
            q = str(item.get("q", "")).strip()
            why = str(item.get("why", "")).strip()
            if q:
                cleaned.append({"q": q, "why": why})
        if cleaned:
            return cleaned
        last_err = LLMOutputFormatError(f"no valid question items in: {data!r}")

    raise LLMOutputFormatError(f"failed to parse LLM output: {last_err}") from last_err


# ── 對外主入口 ────────────────────────────────────────────────────────────────

async def generate_questions(
    transcript: str,
    prior_summary: str | None = None,
    older_transcript: str | None = None,
    context_hint: str | None = None,
    asked_questions: list[str] | None = None,
    recent_chat: list[dict[str, str]] | None = None,
    *,
    engine: str | None = None,
) -> dict[str, Any]:
    """產生 3-5 個追問問題（聚焦最新發言）。

    Args:
        transcript: 要聚焦提問的逐字稿；增量模式下＝上次產問後的新行
        prior_summary: 前端帶回的「前段摘要」cache；有值直接當背景，省摘要 token
        older_transcript: 游標前已問過的舊原文；無 prior_summary 時由後端摘要成背景並回傳
        context_hint: 乙方提供的會議背景／角色提示；非空時注入 prompt 引導提問方向
        asked_questions: 畫面上已存在的問題文字清單；注入 prompt 叫 LLM 避免重複或近似
        recent_chat: 使用者與 AI 助理最近幾則對話 [{role, content}]；反映當下關注點，引導追問方向

    Returns:
        {
          "questions": [{"q","why"}, ...],
          "summary": str | None,    # 本次有新產出摘要才會有值，前端應 cache
          "truncated": bool,        # 是否走了滑動視窗
        }

    Raises:
        ValueError: transcript 為空
        LLMOutputFormatError: LLM 輸出無法解析
        httpx.HTTPError: LLM 服務通訊失敗
    """
    if not transcript or not transcript.strip():
        raise ValueError("transcript 不可為空")

    text = transcript.strip()
    has_prior = bool(prior_summary and prior_summary.strip())
    has_older = bool(older_transcript and older_transcript.strip())

    # 四種情境（依序判斷）：
    # 1) 有 prior_summary：增量模式，前端已 cache 舊摘要 → 直接當背景，新行＝最新發言，不再摘要
    # 2) 無 prior 但有 older_transcript：增量首批 → 摘要舊原文當背景並回傳 cache，新行＝最新發言
    # 3) 無 older 但 transcript 超長：全文模式，後端自切滑動視窗
    # 4) 無 older 且夠短：原文直送（系統 prompt 仍引導聚焦最新）
    new_summary: str | None = None
    if has_prior:
        context = RECENT_WITH_PRIOR_TEMPLATE.format(
            prior=prior_summary.strip(),
            recent=text,
        )
        truncated = True
    elif has_older:
        summary = await _summarize_async(older_transcript.strip(), engine=engine)
        new_summary = summary
        context = RECENT_WITH_PRIOR_TEMPLATE.format(prior=summary, recent=text)
        truncated = True
    elif len(text) <= SUMMARY_TRIGGER_CHARS:
        context = text
        truncated = False
    else:
        recent = text[-WINDOW_RECENT_CHARS:]
        older = text[:-WINDOW_RECENT_CHARS]
        summary = await _summarize_async(older, engine=engine)
        new_summary = summary
        context = RECENT_WITH_PRIOR_TEMPLATE.format(prior=summary, recent=recent)
        truncated = True

    user_prompt = USER_PROMPT_TEMPLATE.format(transcript=context)

    # 已問過清單在前：去重指令在動筆前就被讀到
    asked_clean = [q.strip() for q in (asked_questions or []) if q and q.strip()]
    if asked_clean:
        asked_block = "\n".join(f"- {q}" for q in asked_clean)
        user_prompt = ASKED_BLOCK_TEMPLATE.format(asked=asked_block) + user_prompt

    # 近期討論在背景之後、user_prompt 之前：讓「乙方當下在意什麼」最貼近提問指令
    chat_lines: list[str] = []
    for m in recent_chat or []:
        content = (m.get("content") or "").strip() if isinstance(m, dict) else ""
        if not content:
            continue
        who = "乙方" if (m.get("role") == "user") else "AI"
        chat_lines.append(f"{who}：{content}")
    if chat_lines:
        chat_block = "\n".join(chat_lines)
        user_prompt = RECENT_CHAT_BLOCK_TEMPLATE.format(chat=chat_block) + user_prompt

    if context_hint and context_hint.strip():
        user_prompt = CONTEXT_BLOCK_TEMPLATE.format(context=context_hint.strip()) + user_prompt
    raw = await _chat_completion(
        SYSTEM_PROMPT, user_prompt, max_tokens=LLM_MAX_TOKENS_QUESTIONS, engine=engine
    )
    questions = parse_questions_json(raw)

    return {
        "questions": questions,
        "summary": new_summary,
        "truncated": truncated,
    }
