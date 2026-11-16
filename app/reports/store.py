"""Durable, restricted artifact storage for report files.

A file is written to a temporary name, fsynced, renamed into place, and the directory is
fsynced.  Directories are 0700 and files 0600.  An existing final name is never
overwritten: identical bytes are reused, different bytes raise.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from app.reports.periods import Period


def artifact_relpath(contractor_id: str, period: Period, revision: int) -> Path:
    """Relative path of the CSV.  The summary sits beside it with a .txt suffix."""
    safe = "".join(c for c in contractor_id if c.isalnum() or c in "-_")
    if not safe:
        raise ValueError("contractor id has no usable characters")  # noqa: TRY003
    return Path(safe) / period.report_type / f"{period.label}-r{revision}.csv"


def summary_relpath(csv_relpath: Path) -> Path:
    return csv_relpath.with_suffix(".txt")


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_artifact(root: Path, relpath: Path, content: bytes) -> str:
    """Write ``content`` durably under ``root``.  Returns the SHA-256 hex digest."""
    digest = hashlib.sha256(content).hexdigest()
    final = root / relpath
    if final.exists():
        if hashlib.sha256(final.read_bytes()).hexdigest() == digest:
            return digest
        raise FileExistsError("artifact exists with different content")  # noqa: TRY003
    parent = final.parent
    created: list[Path] = []
    cur = parent
    while not cur.exists():
        created.append(cur)
        cur = cur.parent
    parent.mkdir(parents=True, exist_ok=True)
    for d in created:
        os.chmod(d, 0o700)
    tmp = final.with_name(f".{final.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _fsync_dir(parent)
    return digest
