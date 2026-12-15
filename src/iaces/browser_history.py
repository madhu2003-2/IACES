"""SQLite history kept in a temporary directory for one browser session."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

SESSION_HEADER = "X-IACES-Session"


def new_browser_history(root: str) -> TemporaryDirectory:
    return TemporaryDirectory(prefix=f"session-{uuid4().hex}-", dir=root)


def browser_history_database(root: Path, session: str) -> Path | None:
    if not re.fullmatch(r"session-[0-9a-f]{32}-[a-z0-9_]+", session):
        return None
    folder = root / session
    return folder / "history.sqlite3" if folder.is_dir() else None
