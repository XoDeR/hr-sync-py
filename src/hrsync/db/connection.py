from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg

SQL_DIR = Path(__file__).resolve().parents[3] / "sql"


@contextmanager
def transaction(dsn: str) -> Iterator[psycopg.Connection]:
    """Open a connection; commit on success, roll back and re-raise on any error."""
    conn = psycopg.connect(dsn)
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()
    finally:
        conn.close()


def apply_schema(conn: psycopg.Connection) -> None:
    """Apply all sql/*.sql files in order (idempotent: they use IF NOT EXISTS)."""
    for path in sorted(SQL_DIR.glob("*.sql")):
        conn.execute(path.read_text(encoding="utf-8"))