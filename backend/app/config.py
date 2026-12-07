from __future__ import annotations

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # 模型 / 裝置
    DEVICE: str = "auto"
    COMPUTE_TYPE: str = "int8"
    STREAM_MODEL: str = "phate334/Breeze-ASR-25-ct2"
    ASR_BACKEND: str = "faster-whisper"

    # 傳輸限制
    MAX_CHUNK_SIZE: int = 5 * 1024 * 1024  # 5 MB
    # 上傳音檔批次轉錄的大小上限（nginx client_max_body_size 需一併 ≥ 此值）
    UPLOAD_MAX_BYTES: int = 200 * 1024 * 1024  # 200 MB
    # CORS_ORIGINS 在 .env 以逗號分隔字串設定，由 _split_cors validator 轉為 list
    CORS_ORIGINS: str | list[str] = ["http://localhost:3000", "http://localhost:8081"]
    DEFAULT_LANGUAGE: str = "zh"

    # 前端 VAD（AudioProcessor RMS 能量門檻、靜音超時）
    FRONTEND_VAD_RMS_THRESHOLD: float = 300.0
    FRONTEND_VAD_SILENCE_TIMEOUT_S: float = 1.0
    # 累積上限：buffer 超過此秒數就強制切一刀轉錄，不光等靜音。
    # 避免長段連續語音（或餵檔時靜音偵測失準）無限累積、尾段被丟掉。
    FRONTEND_VAD_MAX_BUFFER_S: float = 8.0

    # 後端 VAD（faster-whisper 過濾靜音段）
    BACKEND_VAD_ENABLED: bool = True
    BACKEND_VAD_THRESHOLD: float = 0.3
    BACKEND_VAD_SILENCE_MS: int = 300
    BACKEND_VAD_SPEECH_PAD_MS: int = 200

    # LLM 追問產製服務（OpenAI-compatible）
    LLM_BASE_URL: str = "http://vllm-5090.wezoomtek.com.tw/v1"
    LLM_MODEL: str = "cyankiwi/gemma-4-26B-A4B-it-AWQ-4bit"
    LLM_API_KEY: str = ""
    LLM_TEMPERATURE: float = 0.2
    # 各用途輸出上限（tokens）。每次呼叫都帶 max_tokens，避免長輸出佔住共用 vLLM 的併發位子。
    LLM_MAX_TOKENS_QUESTIONS: int = 1024
    LLM_MAX_TOKENS_SUMMARY: int = 800
    LLM_MAX_TOKENS_MINUTES: int = 1500
    LLM_MAX_TOKENS_ACTION_ITEMS: int = 800
    LLM_MAX_TOKENS_TITLE: int = 40
    LLM_MAX_TOKENS_CHAT: int = 1024
    # 逾時（秒）：建立連線、等待回應（兩個 chunk 之間的讀取間隔）
    LLM_CONNECT_TIMEOUT: float = 10.0
    LLM_TIMEOUT: float = 120.0
    # 503／429／其他 5xx、連線錯誤、逾時：首發之外最多重試幾次；第 n 次重試前等 base * 2^(n-1) 秒
    LLM_MAX_RETRIES: int = 2
    LLM_RETRY_BACKOFF_BASE: float = 1.0
    # 前端模型選單上 vLLM 引擎顯示的名稱
    LLM_LABEL: str = "gemma4"

    # Claude 引擎：token 檔內容空白或檔案不存在時，Claude 選項標示未設定
    CLAUDE_TOKEN_FILE: str = ""
    CLAUDE_MODEL: str = ""
    CLAUDE_TIMEOUT: int = 240

    # SQLite 持久層
    LETSMEET_DB_PATH: str = "/data/letsmeet.db"

    # whisper.cpp HTTP 模式（設定後優先使用，否則使用 faster-whisper）
    WHISPER_CPP_URL: str = ""
    WHISPER_CPP_LANGUAGE: str = ""
    WHISPER_CPP_TIMEOUT: int = 30

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_cors(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",")]
        return v

    @field_validator("WHISPER_CPP_LANGUAGE", mode="after")
    @classmethod
    def _default_whisper_cpp_language(cls, v: str, info) -> str:
        if not v:
            return info.data.get("DEFAULT_LANGUAGE", "zh")
        return v

    @field_validator("ASR_BACKEND", mode="after")
    @classmethod
    def _normalize_asr_backend(cls, v: str) -> str:
        backend = v.strip().lower()
        allowed = {"faster-whisper", "transformers"}
        if backend not in allowed:
            raise ValueError(f"ASR_BACKEND must be one of: {', '.join(sorted(allowed))}")
        return backend

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",
    }


settings = Settings()

# 模組級別匯出（維持與既有 import 相容）
DEVICE = settings.DEVICE
COMPUTE_TYPE = settings.COMPUTE_TYPE
STREAM_MODEL = settings.STREAM_MODEL
ASR_BACKEND = settings.ASR_BACKEND
MAX_CHUNK_SIZE = settings.MAX_CHUNK_SIZE
UPLOAD_MAX_BYTES = settings.UPLOAD_MAX_BYTES
CORS_ORIGINS = settings.CORS_ORIGINS
DEFAULT_LANGUAGE = settings.DEFAULT_LANGUAGE

FRONTEND_VAD_RMS_THRESHOLD = settings.FRONTEND_VAD_RMS_THRESHOLD
FRONTEND_VAD_SILENCE_TIMEOUT_S = settings.FRONTEND_VAD_SILENCE_TIMEOUT_S
FRONTEND_VAD_MAX_BUFFER_S = settings.FRONTEND_VAD_MAX_BUFFER_S

BACKEND_VAD_ENABLED = settings.BACKEND_VAD_ENABLED
BACKEND_VAD_THRESHOLD = settings.BACKEND_VAD_THRESHOLD
BACKEND_VAD_SILENCE_MS = settings.BACKEND_VAD_SILENCE_MS
BACKEND_VAD_SPEECH_PAD_MS = settings.BACKEND_VAD_SPEECH_PAD_MS

LLM_BASE_URL = settings.LLM_BASE_URL
LLM_MODEL = settings.LLM_MODEL
LLM_API_KEY = settings.LLM_API_KEY
LLM_TEMPERATURE = settings.LLM_TEMPERATURE
LLM_MAX_TOKENS_QUESTIONS = settings.LLM_MAX_TOKENS_QUESTIONS
LLM_MAX_TOKENS_SUMMARY = settings.LLM_MAX_TOKENS_SUMMARY
LLM_MAX_TOKENS_MINUTES = settings.LLM_MAX_TOKENS_MINUTES
LLM_MAX_TOKENS_ACTION_ITEMS = settings.LLM_MAX_TOKENS_ACTION_ITEMS
LLM_MAX_TOKENS_TITLE = settings.LLM_MAX_TOKENS_TITLE
LLM_MAX_TOKENS_CHAT = settings.LLM_MAX_TOKENS_CHAT
LLM_CONNECT_TIMEOUT = settings.LLM_CONNECT_TIMEOUT
LLM_TIMEOUT = settings.LLM_TIMEOUT
LLM_MAX_RETRIES = settings.LLM_MAX_RETRIES
LLM_RETRY_BACKOFF_BASE = settings.LLM_RETRY_BACKOFF_BASE
LLM_LABEL = settings.LLM_LABEL

CLAUDE_TOKEN_FILE = settings.CLAUDE_TOKEN_FILE
CLAUDE_MODEL = settings.CLAUDE_MODEL
CLAUDE_TIMEOUT = settings.CLAUDE_TIMEOUT

WHISPER_CPP_URL = settings.WHISPER_CPP_URL
WHISPER_CPP_LANGUAGE = settings.WHISPER_CPP_LANGUAGE
WHISPER_CPP_TIMEOUT = settings.WHISPER_CPP_TIMEOUT

DB_PATH = settings.LETSMEET_DB_PATH
