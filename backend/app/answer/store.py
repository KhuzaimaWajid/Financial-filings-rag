"""Persist every answered question (usage, cost tracking, debugging)."""

from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import text

from app.db import session_scope

SQL_LOG_QUERY = """
INSERT INTO queries (user_id, question, answer, cited_chunk_ids, latency_ms, tokens_used,
                     cached, refused, verification_passed)
VALUES (:user_id, :question, :answer, CAST(:cited AS bigint[]), :latency_ms, :tokens_used,
        :cached, :refused, :verification_passed)
RETURNING id
"""


class SqlQueryStore:
    def log(
        self,
        *,
        user_id: Optional[int],
        question: str,
        answer: str,
        cited_chunk_ids: Sequence[int],
        latency_ms: int,
        tokens_used: int,
        cached: bool,
        refused: bool,
        verification_passed: Optional[bool],
    ) -> Optional[int]:
        with session_scope() as s:
            row = s.execute(
                text(SQL_LOG_QUERY),
                {
                    "user_id": user_id,
                    "question": question,
                    "answer": answer,
                    "cited": list(cited_chunk_ids),
                    "latency_ms": latency_ms,
                    "tokens_used": tokens_used,
                    "cached": cached,
                    "refused": refused,
                    "verification_passed": verification_passed,
                },
            )
            return int(row.scalar_one())
