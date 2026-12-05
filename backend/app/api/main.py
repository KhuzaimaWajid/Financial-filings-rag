"""FastAPI application: wiring only. Behaviour lives in the modules it imports."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict

import redis
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.answer.budget import TokenBudget, UserRateLimiter
from app.answer.cache import AnswerCache
from app.answer.kv import RedisKV
from app.answer.llm import AnthropicLLM
from app.answer.pipeline import AnswerPipeline
from app.answer.store import SqlQueryStore
from app.api import routes_ask, routes_auth, routes_search
from app.config import get_settings
from app.db import session_scope
from app.ratelimit import RedisTokenBucket
from app.search.embedder import get_embedder
from app.search.results import RetrievalConfig
from app.search.retriever import Retriever


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.require_jwt_secret()  # fail at startup, not on the first login
    embedder = get_embedder(settings)
    warm = getattr(embedder, "warm_up", None)
    if warm is not None:
        await run_in_threadpool(warm)  # load the model now, not on the first user's request

    redis_client = redis.Redis.from_url(settings.redis_url)
    bucket = RedisTokenBucket(redis_client)
    kv = RedisKV(redis_client)
    retriever = Retriever(
        session_scope,
        embedder,
        RetrievalConfig(
            candidates=settings.candidates_per_retriever,
            rrf_k=settings.rrf_k,
            hnsw_ef_search=settings.hnsw_ef_search,
        ),
    )
    llm = AnthropicLLM(settings.anthropic_api_key, settings.llm_model) if settings.anthropic_api_key else None

    app.state.settings = settings
    app.state.redis = redis_client
    app.state.bucket = bucket
    app.state.retriever = retriever
    app.state.pipeline = AnswerPipeline(
        retriever,
        llm,
        cache=AnswerCache(kv, settings.answer_cache_ttl_seconds),
        budget=TokenBudget(kv, settings.daily_token_budget),
        rate_limiter=UserRateLimiter(bucket, settings.user_rate_per_min, settings.user_rate_burst),
        store=SqlQueryStore(),
        top_k=settings.answer_top_k,
        max_output_tokens=settings.llm_max_output_tokens,
        number_check_mode=settings.number_check_mode,
    )
    yield
    redis_client.close()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Financial Filings Intelligence", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(routes_auth.router)
    app.include_router(routes_search.router)
    app.include_router(routes_ask.router)

    @app.get("/health")
    def health() -> Dict[str, Any]:
        status: Dict[str, Any] = {"status": "ok"}
        try:
            with session_scope() as s:
                s.execute(text("SELECT 1"))
            status["db"] = True
            status["redis"] = bool(app.state.redis.ping())
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"unhealthy: {type(exc).__name__}") from exc
        return status

    return app


app = create_app()
