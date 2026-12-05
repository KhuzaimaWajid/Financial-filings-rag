"""POST /ask: grounded answer streamed as Server-Sent Events."""

from __future__ import annotations

import json
import math
from typing import AsyncIterator, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from app.answer.budget import BudgetExceeded, RateLimited
from app.answer.pipeline import AnswerPipeline
from app.api.deps import CurrentUser, get_current_user
from app.api.schemas import AskRequest
from app.search.queryparse import SearchFilters

router = APIRouter(tags=["ask"])


@router.post("/ask")
async def ask(
    body: AskRequest,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
) -> EventSourceResponse:
    """Streams `meta`, `token`*, `verification`, `done` events (see answer/pipeline.py)."""
    pipeline: AnswerPipeline = request.app.state.pipeline
    if pipeline.llm is None:
        raise HTTPException(status_code=503, detail="The answer service is not configured (ANTHROPIC_API_KEY missing)")
    filters = SearchFilters(tuple(body.tickers), tuple(body.fiscal_years), tuple(body.sections))
    try:
        prepared = await run_in_threadpool(pipeline.prepare, user.id, body.question, filters, body.auto_filters)
    except RateLimited as exc:
        raise HTTPException(
            status_code=429, detail="Too many questions. Slow down.", headers={"Retry-After": str(math.ceil(exc.retry_after))}
        ) from exc
    except BudgetExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=f"Daily token budget used up ({exc.used}/{exc.limit}). It resets at 00:00 UTC.",
            headers={"Retry-After": str(math.ceil(exc.resets_in))},
        ) from exc

    async def events() -> AsyncIterator[Dict[str, str]]:
        async for ev in pipeline.run(prepared):
            yield {"event": ev["event"], "data": json.dumps(ev["data"])}

    return EventSourceResponse(events(), headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
