"""Route handlers that do not await anything are plain `def`.

FastAPI runs an `async def` handler on the event loop itself. Ours call
SQLite synchronously, so such a handler blocked every other request while
it ran: one slow report made a 2 ms `/agent/status` wait seconds. A `def`
handler runs in the thread pool, with its own thread-local connection
(`db/database.py`). Only a handler that awaits (an upload, a stream) is
`async def`.
"""

import ast
from pathlib import Path

ROUTES = Path(__file__).resolve().parent.parent / "api" / "routes"


def test_async_route_handlers_await_something() -> None:
    blocking = []
    for path in sorted(ROUTES.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.AsyncFunctionDef) and not any(
                isinstance(inner, (ast.Await, ast.AsyncFor, ast.AsyncWith))
                for inner in ast.walk(node)
            ):
                blocking.append(f"{path.name}:{node.lineno} {node.name}")
    assert (
        blocking == []
    ), "async def without await blocks the event loop; make it def: " + ", ".join(
        blocking
    )
