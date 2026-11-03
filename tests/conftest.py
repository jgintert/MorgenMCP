"""Shared pytest fixtures and helpers."""

import pytest


@pytest.fixture(autouse=True)
def _disable_persistent_store():
    """Prevent tests from writing to the real persistent store."""
    from morgenmcp.tools.id_registry import set_store

    set_store(None)
    yield
    set_store(None)
