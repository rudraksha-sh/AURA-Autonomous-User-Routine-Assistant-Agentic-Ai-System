"""Persistent virtual workspace. User-supplied paths never reach host filesystem APIs."""
import hashlib
import os
import re
import sqlite3
from datetime import datetime
from contextlib import contextmanager
from dataclasses import dataclass

from app.agents.execution.registry import Artifact

MAX_FILE = 1_048_576
MAX_WORKSPACE = 32 * MAX_FILE
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}")


def checked_path(value: str) -> str:
    if (not 1 <= len(value) <= 240 or any(
        not _SEGMENT.fullmatch(part) or part.endswith((" ", ".")) for part in value.split("/")
    )):
        raise ValueError("Invalid workspace path.")
    return value


@dataclass(frozen=True)
class Workspace:
    owner_id: int
    goal_id: int
    artifact_limit: int = MAX_FILE
    workflow_id: str | None = None
    deadline: datetime | None = None

    @contextmanager
    def transaction(self, *, write=False):
        # This setting is supplied by the operator and must be in a private directory.
        filename = os.environ.get("AURA_TOOL_WORKSPACE_DB")
        if not filename or not os.path.isabs(filename):
            raise PermissionError("No absolute workspace database path is configured.")
        db = sqlite3.connect(filename, timeout=1)
        try:
            db.execute("""
                CREATE TABLE IF NOT EXISTS files (
                    owner INTEGER, goal INTEGER, path TEXT, data BLOB, media TEXT,
                    PRIMARY KEY (owner, goal, path)
                )
            """)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    @property
    def scope(self):
        return self.owner_id, self.goal_id

    def get(self, db, path):
        row = db.execute("SELECT data, media FROM files WHERE owner=? AND goal=? AND path=?",
                         (*self.scope, checked_path(path))).fetchone()
        if row is None:
            raise FileNotFoundError("Workspace entry is missing.")
        return row

    def artifact(self, path, data, media):
        return Artifact(path=path, owner_id=self.owner_id, goal_id=self.goal_id, size=len(data),
                        sha256=hashlib.sha256(data).hexdigest(), media_type=media)

    def put(self, db, path, data, media, *, update=False):
        checked_path(path)
        if "/" in path:
            parent = path.rsplit("/", 1)[0]
            if self.get(db, parent)[0] is not None:
                raise ValueError("Workspace parent must be a directory.")
        if update and self.get(db, path)[0] is None:
            raise ValueError("Cannot update a directory.")
        size = len(data) if data is not None else 0
        count, used = db.execute(
            "SELECT count(*), coalesce(sum(length(data)), 0) FROM files WHERE owner=? AND goal=? AND path<>?",
            (*self.scope, path),
        ).fetchone()
        if size > self.artifact_limit or size > MAX_FILE or used + size > MAX_WORKSPACE or count >= 1024:
            raise ValueError("Workspace quota exceeded.")
        if update:
            db.execute("UPDATE files SET data=?, media=? WHERE owner=? AND goal=? AND path=?",
                       (data, media, *self.scope, path))
        else:
            db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?)", (*self.scope, path, data, media))
        return None if data is None else self.artifact(path, data, media)
