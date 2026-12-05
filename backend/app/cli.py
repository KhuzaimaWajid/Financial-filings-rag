"""Command line tools:  python -m app.cli <command> --help

    ingest          queue EDGAR ingestion for tickers (needs a running worker)
    status          filings per status, chunk counts, failed steps
    reprocess       re-chunk filings from the saved raw HTML (after changing chunk settings)
    seed-fixtures   load the synthetic eval/fixtures filings (no EDGAR, no worker needed)
    find-evidence   show stored chunks containing a phrase (to write eval questions)
    create-user     create a login (works even when ALLOW_REGISTRATION=false)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from sqlalchemy import text

from app.config import get_settings
from app.db import session_scope


def read_universe(path: str) -> List[str]:
    tickers: List[str] = []
    for line in Path(path).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            tickers.append(line.upper())
    return tickers


def cmd_ingest(args: argparse.Namespace) -> int:
    from app.edgar.fetcher import validate_user_agent
    from app.ingest.tasks import sync_universe

    validate_user_agent(get_settings().sec_user_agent)
    tickers = [t.upper() for t in (args.tickers or [])]
    if args.universe:
        tickers.extend(read_universe(args.universe))
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        print("no tickers given (use --tickers or --universe)", file=sys.stderr)
        return 2
    sync_universe.apply_async(args=[tickers, args.years], queue="ingest")
    print(f"queued ingestion for {len(tickers)} tickers; follow progress with: python -m app.cli status")
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    with session_scope() as s:
        by_status = s.execute(text("SELECT status, count(*) AS n FROM filings GROUP BY status ORDER BY status")).all()
        totals = s.execute(
            text(
                "SELECT (SELECT count(*) FROM companies), (SELECT count(*) FROM filings), "
                "(SELECT count(*) FROM chunks), (SELECT count(*) FROM chunks WHERE embedding IS NULL)"
            )
        ).one()
        failed = s.execute(
            text(
                "SELECT co.ticker, f.fiscal_year, j.step, j.attempts, left(coalesce(j.error, ''), 140) "
                "FROM ingest_jobs j JOIN filings f ON f.id = j.filing_id JOIN companies co ON co.id = f.company_id "
                "WHERE j.status = 'failed' ORDER BY co.ticker, f.fiscal_year"
            )
        ).all()
    print(f"companies={totals[0]} filings={totals[1]} chunks={totals[2]} chunks_without_embedding={totals[3]}")
    for status, n in by_status:
        print(f"  filings {status:<11} {n}")
    for ticker, year, step, attempts, error in failed:
        print(f"  FAILED {ticker} FY{year} step={step} attempts={attempts}: {error}")
    return 0


def cmd_reprocess(args: argparse.Namespace) -> int:
    from app.ingest.tasks import schedule_filing

    clauses = ["f.raw_path IS NOT NULL", "f.status <> 'superseded'"]
    params: dict = {}
    if args.tickers:
        clauses.append("co.ticker = ANY(CAST(:tickers AS text[]))")
        params["tickers"] = [t.upper() for t in args.tickers]
    elif not args.all:
        print("pass --tickers T1 T2 or --all", file=sys.stderr)
        return 2
    sql = "SELECT f.id FROM filings f JOIN companies co ON co.id = f.company_id WHERE " + " AND ".join(clauses)
    with session_scope() as s:
        ids = [int(r[0]) for r in s.execute(text(sql), params).all()]
    for filing_id in ids:
        schedule_filing(filing_id, force_parse=True)
    print(f"queued re-parse + re-embed for {len(ids)} filings (unchanged chunks keep their embeddings)")
    return 0


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def cmd_seed_fixtures(args: argparse.Namespace) -> int:
    from app.ingest.seed import SeedError, seed_fixtures
    from app.search.embedder import get_embedder

    settings = get_settings()
    fixtures = Path(args.dir) if args.dir else repo_root() / "eval" / "fixtures"
    try:
        for line in seed_fixtures(fixtures, settings, get_embedder(settings)):
            print(line)
    except SeedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


SQL_FIND_EVIDENCE = """
SELECT co.ticker, f.fiscal_year, c.section, c.kind, c.id, c.text
FROM chunks c
JOIN filings f ON f.id = c.filing_id
JOIN companies co ON co.id = f.company_id
WHERE f.status <> 'superseded'
  AND position(CAST(:needle AS text) IN regexp_replace(lower(c.text), '\\s+', ' ', 'g')) > 0
ORDER BY co.ticker, f.fiscal_year, c.ordinal
LIMIT :limit
"""


def cmd_find_evidence(args: argparse.Namespace) -> int:
    needle = " ".join(args.phrase.lower().split())
    with session_scope() as s:
        rows = s.execute(text(SQL_FIND_EVIDENCE), {"needle": needle, "limit": args.limit}).all()
    if not rows:
        print("no chunk contains that phrase (matching ignores case and whitespace)")
        return 1
    for ticker, year, section, kind, chunk_id, body in rows:
        i = " ".join(body.lower().split()).find(needle)
        flat = " ".join(body.split())
        print(f"{ticker} FY{year} | {section} | {kind} | chunk {chunk_id}")
        print(f"    ...{flat[max(0, i - 60): i + len(needle) + 60]}...")
    print('\nevidence JSON: {"ticker": "%s", "fiscal_year": %d, "section": "%s", "contains": %s}' % (
        rows[0][0], rows[0][1], rows[0][2].split(".")[0], json.dumps(args.phrase)))
    return 0


def cmd_create_user(args: argparse.Namespace) -> int:
    import getpass

    from app.auth import security
    from app.auth.users import create_user

    email = security.normalize_email(args.email)
    if not security.is_valid_email(email):
        print("error: not a valid email address", file=sys.stderr)
        return 2
    password = args.password or getpass.getpass("Password: ")
    if len(password) < security.MIN_PASSWORD_LENGTH:
        print(f"error: password must have at least {security.MIN_PASSWORD_LENGTH} characters", file=sys.stderr)
        return 2
    with session_scope() as s:
        user = create_user(s, email, password)
    if user is None:
        print("error: that email is already registered", file=sys.stderr)
        return 1
    print(f"created user {user.email} (id {user.id})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="queue EDGAR ingestion")
    p.add_argument("--tickers", nargs="*", help="e.g. AAPL MSFT")
    p.add_argument("--universe", help="file with one ticker per line (see backend/data/universe_100.txt)")
    p.add_argument("--years", type=int, default=None, help="latest N fiscal years per company (default INGEST_YEARS)")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("status", help="ingestion progress")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("reprocess", help="re-chunk and re-embed from saved raw HTML")
    p.add_argument("--tickers", nargs="*")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_reprocess)

    p = sub.add_parser("seed-fixtures", help="load the synthetic fixture filings")
    p.add_argument("--dir", help="fixtures folder (default: eval/fixtures)")
    p.set_defaults(func=cmd_seed_fixtures)

    p = sub.add_parser("find-evidence", help="find chunks containing a phrase")
    p.add_argument("phrase")
    p.add_argument("--limit", type=int, default=5)
    p.set_defaults(func=cmd_find_evidence)

    p = sub.add_parser("create-user", help="create a user")
    p.add_argument("email")
    p.add_argument("--password", help="omit to be prompted (avoids shell history)")
    p.set_defaults(func=cmd_create_user)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
