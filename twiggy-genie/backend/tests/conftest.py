"""Shared pytest fixtures using an isolated seeded SQLite test database."""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.base import Base
from app.db.seed import seed_database
from app.db.session import get_engine, reset_engine, session_scope


@pytest.fixture(scope="session")
def test_db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    db_file: Path = tmp_path_factory.mktemp("twiggy_test") / "test.db"
    url = f"sqlite:///{db_file.as_posix()}"
    os.environ["DATABASE_URL"] = url
    os.environ["ENVIRONMENT"] = "test"
    os.environ["ENFORCE_OPEN_HOURS"] = "false"  # Deterministic defaults; hours tested explicitly with injected clocks.
    os.environ["ORDER_ACCEPT_SECONDS"] = "1"
    os.environ["ORDER_PREPARE_SECONDS"] = "2"
    os.environ["ORDER_OUT_FOR_DELIVERY_SECONDS"] = "3"
    os.environ["ORDER_DELIVER_SECONDS"] = "4"
    os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-pytest-only-must-be-long-enough-123456"
    get_settings.cache_clear()
    engine = reset_engine(url)
    Base.metadata.create_all(bind=engine)
    with session_scope() as db:
        seed_database(db)
    return url


@pytest.fixture()
def client(test_db_url: str) -> Generator[TestClient, None, None]:
    from app.main import create_app

    fresh_app = create_app()
    with TestClient(fresh_app) as tc:
        yield tc


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def live_server_url(test_db_url: str) -> Generator[str, None, None]:
    """Spin up a real Uvicorn ASGI server to verify Streamable HTTP `/mcp` externally."""
    port = _pick_free_port()
    os.environ["MCP_PUBLIC_URL"] = f"http://127.0.0.1:{port}/mcp"
    os.environ["MCP_INTERNAL_URL"] = f"http://127.0.0.1:{port}/mcp"
    get_settings.cache_clear()

    from app.main import create_app

    live_app = create_app()
    config = uvicorn.Config(
        live_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait until /health responds.
    import httpx

    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base}/health", timeout=1.0)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        raise RuntimeError("Live test Uvicorn server did not start in time.")

    yield base

    server.should_exit = True
    thread.join(timeout=5.0)
