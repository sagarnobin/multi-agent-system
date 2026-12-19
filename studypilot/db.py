"""SQLite connection and schema. Queries live with the code that needs them."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

from studypilot.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, sha256 TEXT NOT NULL,
  n_chunks INTEGER NOT NULL, indexed_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS topics (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, summary TEXT NOT NULL,
  file TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'archived')),
  UNIQUE (name, file));

CREATE TABLE IF NOT EXISTS quizzes (
  quiz_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('in_progress', 'paused', 'completed', 'abandoned')),
  n_questions INTEGER NOT NULL, score REAL);

CREATE TABLE IF NOT EXISTS answers (
  question_id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes,
  topic TEXT NOT NULL, qtype TEXT NOT NULL, score REAL NOT NULL,
  original_score REAL, disputed INTEGER NOT NULL DEFAULT 0, answered_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, exam_date TEXT NOT NULL,
  plan_json TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
"""


def init() -> None:
    """Create the database and its tables if they do not exist."""
    settings.ensure_dirs()
    with closing(sqlite3.connect(settings.DB_PATH)) as connection:
        connection.executescript(SCHEMA)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open the database; commits on success, rolls back on an error, always closes."""
    if not settings.DB_PATH.exists():
        init()
    with closing(sqlite3.connect(settings.DB_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
