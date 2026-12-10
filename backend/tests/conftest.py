"""Shared isolation for tests that do not need a built guide index."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Prevent configuration in a developer's untracked .env from changing tests.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["DEMO_MODE"] = "0"
os.environ["USE_GEOCODING"] = "0"
os.environ["USE_OSRM"] = "0"
os.environ["PER_USER_DAILY_CALLS"] = "5"
os.environ["MAX_MODEL_CALLS_PER_DAY"] = "15"
os.environ["LLM_PROVIDER_ORDER"] = "primary,secondary"
os.environ["LLM_TOTAL_BUDGET_SECONDS"] = "120"
os.environ["PROVIDER_COOLDOWN_SECONDS"] = "300"

REAL_INDEX_DIR = Path(__file__).resolve().parents[2] / "index"


def pytest_collection_modifyitems(items):
    if REAL_INDEX_DIR.is_dir():
        return
    skip = pytest.mark.skip(reason="requires the local built index/ directory")
    for item in items:
        if item.get_closest_marker("requires_real_index"):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def isolate_local_application_data(tmp_path, monkeypatch, request):
    """Keep index, cache and database writes inside each test's temp folder."""
    if not request.node.get_closest_marker("requires_real_index"):
        runtime_dir = tmp_path / "test-runtime"
        index_dir = runtime_dir / "index"
        runtime_dir.mkdir()
        index_dir.mkdir()
        from backend.app import retrieve
        from backend.app.graph import nodes

        monkeypatch.setattr(retrieve, "INDEX_DIR", index_dir)
        monkeypatch.setattr(nodes, "INDEX_DIR", index_dir)
        monkeypatch.setattr(nodes, "retrieve", lambda *args, **kwargs: [])
        monkeypatch.setattr(nodes, "retrieve_activity_passages", lambda *args, **kwargs: [])
        retrieve.clear_index_cache()

    isolated_cache = tmp_path / "cache"
    isolated_cache.mkdir()
    database_path = tmp_path / "var" / "test.db"
    database_path.parent.mkdir()
    monkeypatch.setenv("DATABASE_PATH", str(database_path))

    # Import lazily above is safe: the dotenv-disable flag is already set.
    from backend.app import tools, llm, quota, http_guard

    http_guard.reset_rate_limiter()
    monkeypatch.setattr(tools, "CACHE_DIR", isolated_cache)
    monkeypatch.setattr(quota, "CACHE_DIR", isolated_cache)
    monkeypatch.setattr(llm, "_CACHE_DIR", str(isolated_cache / "responses"))
    yield

    if not request.node.get_closest_marker("requires_real_index"):
        retrieve.clear_index_cache()
