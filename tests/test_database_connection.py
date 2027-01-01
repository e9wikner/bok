"""The thread-local connection follows `db_path` (db/database.py)."""

from concurrent.futures import ThreadPoolExecutor

from db.database import Database


def _file(database: Database) -> str:
    return database.execute("PRAGMA database_list").fetchone()["file"]


def test_a_reused_thread_follows_a_changed_path(tmp_path):
    first, second = str(tmp_path / "first.db"), str(tmp_path / "second.db")
    database = Database(first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(_file, database).result() == first
        database.db_path = second
        assert pool.submit(_file, database).result() == second
        pool.submit(database.disconnect).result()


def test_a_thread_keeps_its_connection_while_the_path_stands(tmp_path):
    database = Database(str(tmp_path / "only.db"))
    try:
        assert database.connect() is database.connect()
    finally:
        database.disconnect()
