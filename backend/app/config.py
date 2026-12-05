"""Runtime configuration, read from environment variables.

Plain dataclass on purpose: no extra dependency, trivially testable
(`Settings.from_env({...})`), and every knob that affects retrieval quality or
cost is visible in one place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping, Optional

EMBEDDING_DIM = 384  # all-MiniLM-L6-v2. Changing it needs a new migration.

# Bumped (Redis INCR) whenever a filing becomes searchable; part of the answer-cache key,
# so cached answers are never served from an older version of the index.
CORPUS_VERSION_KEY = "finrag:corpus_version"

_DEFAULT_DB = "postgresql+psycopg://finrag:finrag@localhost:5432/finrag"
_DEFAULT_REDIS = "redis://localhost:6379/0"
_PLACEHOLDER_SECRETS = {"", "change-me", "changeme", "secret"}


class ConfigError(RuntimeError):
    """Required configuration is missing or unsafe."""


def _str(env: Mapping[str, str], name: str, default: str = "") -> str:
    value = env.get(name)
    return default if value is None or value == "" else value


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # infrastructure
    env: str
    database_url: str
    redis_url: str
    celery_broker_url: str
    raw_filings_dir: str
    # SEC EDGAR
    sec_user_agent: str
    sec_rate_per_sec: float
    sec_burst: float
    sec_max_retries: int
    ingest_years: int
    # chunking
    chunk_max_tokens: int
    chunk_overlap_tokens: int
    table_max_tokens: int
    # embeddings / retrieval
    embedding_backend: str
    embedding_model: str
    embedding_batch_size: int
    candidates_per_retriever: int
    rrf_k: int
    hnsw_ef_search: int
    answer_top_k: int
    # LLM / answers
    anthropic_api_key: str
    llm_model: str
    llm_max_output_tokens: int
    number_check_mode: str  # "flag" or "reject"
    answer_cache_ttl_seconds: int
    # users / abuse protection
    jwt_secret: str
    jwt_ttl_minutes: int
    allow_registration: bool
    user_rate_per_min: float
    user_rate_burst: float
    daily_token_budget: int
    cors_origins: tuple[str, ...]

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        e: Mapping[str, str] = os.environ if env is None else env
        redis_url = _str(e, "REDIS_URL", _DEFAULT_REDIS)
        mode = _str(e, "NUMBER_CHECK_MODE", "flag").lower()
        if mode not in {"flag", "reject"}:
            raise ConfigError("NUMBER_CHECK_MODE must be 'flag' or 'reject'")
        backend = _str(e, "EMBEDDING_BACKEND", "minilm").lower()
        if backend not in {"minilm", "hash"}:
            raise ConfigError("EMBEDDING_BACKEND must be 'minilm' or 'hash'")
        origins = tuple(
            o.strip()
            for o in _str(e, "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
            if o.strip()
        )
        return cls(
            env=_str(e, "ENV", "development").lower(),
            database_url=_str(e, "DATABASE_URL", _DEFAULT_DB),
            redis_url=redis_url,
            celery_broker_url=_str(e, "CELERY_BROKER_URL", redis_url),
            raw_filings_dir=_str(e, "RAW_FILINGS_DIR", "./data/raw"),
            sec_user_agent=_str(e, "SEC_USER_AGENT", ""),
            # EDGAR allows 10 requests/second. A token bucket with rate r and
            # capacity c can emit at most c + r requests in any 1 s window, so
            # 7 + 2 = 9 keeps us strictly under the cap even with a full burst.
            sec_rate_per_sec=_float(e, "SEC_RATE_PER_SEC", 7.0),
            sec_burst=_float(e, "SEC_BURST", 2.0),
            sec_max_retries=_int(e, "SEC_MAX_RETRIES", 4),
            ingest_years=_int(e, "INGEST_YEARS", 3),
            chunk_max_tokens=_int(e, "CHUNK_MAX_TOKENS", 220),
            chunk_overlap_tokens=_int(e, "CHUNK_OVERLAP_TOKENS", 40),
            table_max_tokens=_int(e, "TABLE_MAX_TOKENS", 1500),
            embedding_backend=backend,
            embedding_model=_str(e, "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
            embedding_batch_size=_int(e, "EMBEDDING_BATCH_SIZE", 64),
            candidates_per_retriever=_int(e, "CANDIDATES_PER_RETRIEVER", 50),
            rrf_k=_int(e, "RRF_K", 60),
            hnsw_ef_search=_int(e, "HNSW_EF_SEARCH", 100),
            answer_top_k=_int(e, "ANSWER_TOP_K", 5),
            anthropic_api_key=_str(e, "ANTHROPIC_API_KEY", ""),
            llm_model=_str(e, "LLM_MODEL", "claude-sonnet-5-5"),
            llm_max_output_tokens=_int(e, "LLM_MAX_OUTPUT_TOKENS", 700),
            number_check_mode=mode,
            answer_cache_ttl_seconds=_int(e, "ANSWER_CACHE_TTL_SECONDS", 86400),
            jwt_secret=_str(e, "JWT_SECRET", ""),
            jwt_ttl_minutes=_int(e, "JWT_TTL_MINUTES", 720),
            allow_registration=_bool(e, "ALLOW_REGISTRATION", True),
            user_rate_per_min=_float(e, "USER_RATE_PER_MIN", 20.0),
            user_rate_burst=_float(e, "USER_RATE_BURST", 5.0),
            daily_token_budget=_int(e, "DAILY_TOKEN_BUDGET", 200_000),
            cors_origins=origins,
        )

    # -- validation helpers: raise early with a message that says what to do --

    def require_jwt_secret(self) -> str:
        secret = self.jwt_secret
        if secret.lower() in _PLACEHOLDER_SECRETS:
            raise ConfigError("JWT_SECRET is not set (see .env.example)")
        if self.env == "production" and (len(secret) < 32 or secret.startswith("change-me")):
            raise ConfigError("JWT_SECRET must be a random string of 32+ characters in production")
        return secret

    def require_llm_key(self) -> str:
        if not self.anthropic_api_key:
            raise ConfigError("ANTHROPIC_API_KEY is not set; /ask needs an LLM")
        return self.anthropic_api_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
