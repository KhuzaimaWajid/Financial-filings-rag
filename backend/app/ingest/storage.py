"""Raw filing storage on disk.

Keeping the downloaded HTML means chunking or parsing can be re-run (to tune
chunk size, fix a parser bug) without hitting EDGAR again.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def raw_path_for(base_dir: str, cik: int, accession_no: str, suffix: str = ".htm") -> str:
    safe = accession_no.replace("/", "_")
    return str(Path(base_dir) / str(int(cik)) / f"{safe}{suffix}")


def write_atomic(path: str, data: bytes) -> None:
    """Write via temp file + rename so a crash never leaves a half-written file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=target.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_bytes(path: str) -> bytes:
    return Path(path).read_bytes()


def exists_nonempty(path: str | None) -> bool:
    return bool(path) and os.path.isfile(path) and os.path.getsize(path) > 0  # type: ignore[arg-type]
