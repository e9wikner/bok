"""Database connection and initialization.

Thread-safe SQLite database manager using thread-local connections.
Each thread gets its own connection, which is required for SQLite
with FastAPI/uvicorn (which may use multiple threads).
"""

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from config import settings

# Python 3.12 deprecated sqlite3's built-in date/datetime adapters. These
# write exactly what they wrote (date: "2026-03-01", datetime:
# "2026-03-01 12:00:00"), so stored values are unchanged. sqlite3 looks
# adapters up by exact type, so datetime needs its own despite subclassing
# date.
sqlite3.register_adapter(date, date.isoformat)
sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))


class Database:
    """Thread-safe SQLite database manager.

    Uses thread-local storage so each thread gets its own connection.
    This is required because SQLite connections cannot be shared across threads.
    """

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = settings.database_url.replace("sqlite:///", "")
        self.db_path = db_path
        # Ensure directory exists
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._local = threading.local()

    def _get_connection(self) -> sqlite3.Connection:
        """Get thread-local database connection.

        A thread can outlive a change of `db_path`: anyio's worker threads are
        shared by the whole process, and the tests give each test its own file.
        A connection to another file than the current one is replaced.
        """
        conn = getattr(self._local, "connection", None)
        if conn is not None and self._local.path != self.db_path:
            self.disconnect()
            conn = None
        if conn is None:
            path = self.db_path
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "PRAGMA journal_mode = WAL"
            )  # Better concurrent read performance
            self._local.connection = conn
            self._local.path = path
        return conn

    def connect(self) -> sqlite3.Connection:
        """Connect to database (returns thread-local connection)."""
        return self._get_connection()

    def disconnect(self) -> None:
        """Disconnect current thread's connection."""
        conn = getattr(self._local, "connection", None)
        if conn is not None:
            conn.close()
            self._local.connection = None

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """Execute SQL query."""
        return self._get_connection().execute(sql, params)

    def executemany(self, sql: str, params_list: list) -> sqlite3.Cursor:
        """Execute SQL for multiple parameter sets."""
        return self._get_connection().executemany(sql, params_list)

    def commit(self) -> None:
        """Commit current thread's transaction."""
        conn = getattr(self._local, "connection", None)
        if conn is not None:
            conn.commit()

    def rollback(self) -> None:
        """Rollback current thread's transaction."""
        conn = getattr(self._local, "connection", None)
        if conn is not None:
            conn.rollback()

    @contextmanager
    def transaction(self):
        """Context manager for database transactions.

        Usage:
            with db.transaction():
                db.execute("INSERT ...")
                db.execute("INSERT ...")
            # auto-commits on success, rolls back on exception
        """
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def init_db(self) -> None:
        """Initialize database schema from migration files."""
        conn = self._get_connection()

        # Create schema_version table if not exists
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_version (
                version INTEGER PRIMARY KEY,
                applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

        # Get current schema version
        cursor = conn.execute("SELECT MAX(version) as v FROM schema_version")
        row = cursor.fetchone()
        current_version = row["v"] if row["v"] else 0

        # Apply migrations
        migrations_dir = Path(__file__).parent / "migrations"
        migration_files = sorted(migrations_dir.glob("*.sql"))

        for migration_file in migration_files:
            # Extract version from filename (e.g., 001_initial_schema.sql → 1)
            version = int(migration_file.name.split("_")[0])

            if version > current_version:
                print(f"  📝 Applying migration {version}: {migration_file.name}")
                with open(migration_file, "r") as f:
                    sql_script = f.read()

                conn.executescript(sql_script)

                # Record migration version (migration file may have already inserted it)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version (version) VALUES (?)",
                    (version,),
                )
                conn.commit()

        print(f"✓ Database initialized: {self.db_path}")


# Global database instance
db = Database()


def get_db():
    """Get database connection for dependency injection.

    Usage:
        from db.database import get_db

        @router.get("/items")
        def list_items(db = Depends(get_db)):
            cursor = db.execute("SELECT * FROM items")
            return cursor.fetchall()
    """
    return db
