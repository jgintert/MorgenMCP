"""Tests for persistent virtual ID registry."""

import re

import pytest
from fastmcp import Client
from key_value.aio.stores.filetree import FileTreeStore

from morgenmcp.server import lifespan, mcp
from morgenmcp.tools.id_registry import (
    IDNotFoundError,
    clear_registry,
    flush_pending,
    load_from_store,
    register_id,
    resolve_id,
    set_store,
)

_COLLECTION = "id_mappings"


@pytest.fixture()
def store(tmp_path):
    """Create a FileTreeStore backed by a temp directory."""
    return FileTreeStore(
        data_directory=tmp_path,
        default_collection=_COLLECTION,
    )


@pytest.fixture(autouse=True)
def _clean_registry():
    """Clear the in-memory registry before and after each test."""
    clear_registry()
    yield
    clear_registry()
    set_store(None)


class TestPersistenceWithFileTreeStore:
    async def test_register_persists_to_store(self, store, tmp_path):
        """register_id writes through to the FileTreeStore."""
        await store.setup()
        set_store(store)

        real_id = "507f1f77bcf86cd799439011"
        virtual_id = register_id(real_id)

        # Let the fire-and-forget task complete
        await flush_pending()

        result = await store.get(virtual_id)
        assert result is not None
        assert result["real_id"] == real_id

    async def test_load_restores_mappings(self, store, tmp_path):
        """load_from_store populates in-memory dicts from persisted data."""
        await store.setup()
        set_store(store)

        real_id = "507f1f77bcf86cd799439011"
        virtual_id = register_id(real_id)
        await flush_pending()

        # Wipe in-memory state
        clear_registry()
        with pytest.raises(IDNotFoundError):
            resolve_id(virtual_id)

        # Load from store
        count = await load_from_store(tmp_path, _COLLECTION)
        assert count == 1
        assert resolve_id(virtual_id) == real_id

    async def test_cross_session_persistence(self, tmp_path):
        """IDs survive a full store teardown and recreation."""
        # Session 1: register an ID
        store1 = FileTreeStore(
            data_directory=tmp_path,
            default_collection=_COLLECTION,
        )
        await store1.setup()
        set_store(store1)

        real_id = "640a62c9aa5b7e06cf420000"
        virtual_id = register_id(real_id)
        await flush_pending()

        # Tear down completely
        set_store(None)
        clear_registry()

        # Session 2: new store on same directory
        store2 = FileTreeStore(
            data_directory=tmp_path,
            default_collection=_COLLECTION,
        )
        await store2.setup()
        set_store(store2)

        count = await load_from_store(tmp_path, _COLLECTION)
        assert count == 1
        assert resolve_id(virtual_id) == real_id

    async def test_duplicate_registration_no_extra_writes(self, store, tmp_path):
        """Registering the same real ID twice doesn't create duplicate entries."""
        await store.setup()
        set_store(store)

        real_id = "507f1f77bcf86cd799439011"
        vid1 = register_id(real_id)
        await flush_pending()

        # Register again — should be a no-op (early return)
        vid2 = register_id(real_id)
        assert vid1 == vid2

        # Only one file in the collection
        col_path = tmp_path / _COLLECTION
        files = list(col_path.glob("*.json"))
        assert len(files) == 1

    async def test_multiple_ids_persist(self, store, tmp_path):
        """Multiple distinct IDs are all persisted and loadable."""
        await store.setup()
        set_store(store)

        ids = {
            "aaaa00000000000000000001": None,
            "bbbb00000000000000000002": None,
            "cccc00000000000000000003": None,
        }
        for real_id in ids:
            ids[real_id] = register_id(real_id)
        await flush_pending()

        clear_registry()
        count = await load_from_store(tmp_path, _COLLECTION)
        assert count == 3

        for real_id, virtual_id in ids.items():
            assert resolve_id(virtual_id) == real_id


class TestCollisions:
    # Two different real IDs whose MD5s share their first 42 bits, the part a virtual ID
    # keeps. Found by a birthday search; both hash to "pXWy43U".
    _REAL_A = "task-512312@morgen.so"
    _REAL_B = "task-2216790@morgen.so"

    def test_colliding_real_ids_get_different_virtual_ids(self):
        """A shared virtual ID would point a delete at the wrong task, with no error."""
        virtual_a = register_id(self._REAL_A)
        virtual_b = register_id(self._REAL_B)

        assert virtual_a != virtual_b
        assert resolve_id(virtual_a) == self._REAL_A
        assert resolve_id(virtual_b) == self._REAL_B

    def test_first_holder_keeps_the_derived_id(self):
        """An ID a client already holds must not start meaning something else."""
        virtual_a = register_id(self._REAL_A)
        register_id(self._REAL_B)

        assert virtual_a == "pXWy43U"
        assert register_id(self._REAL_A) == virtual_a

    def test_second_holder_gets_a_valid_stable_id(self):
        """The ID the loser gets is still a 7-character virtual ID, and it stays put."""
        register_id(self._REAL_A)

        virtual_b = register_id(self._REAL_B)

        assert re.fullmatch(r"[A-Za-z0-9_-]{7}", virtual_b)
        assert register_id(self._REAL_B) == virtual_b

    async def test_both_survive_a_restart(self, store, tmp_path):
        """Each mapping needs its own file, or the second write erases the first."""
        await store.setup()
        set_store(store)
        virtual_a = register_id(self._REAL_A)
        virtual_b = register_id(self._REAL_B)
        await flush_pending()

        clear_registry()
        await load_from_store(tmp_path, _COLLECTION)

        assert resolve_id(virtual_a) == self._REAL_A
        assert resolve_id(virtual_b) == self._REAL_B
        assert register_id(self._REAL_B) == virtual_b


class TestShutdown:
    async def test_write_in_flight_at_shutdown_reaches_the_store(
        self, tmp_path, monkeypatch
    ):
        """An ID registered just before shutdown must still resolve after a restart.

        register_id writes in the background. Teardown used to drop the store first,
        so the write found no store and that mapping was lost.
        """
        monkeypatch.setenv("MORGENMCP_DATA_DIR", str(tmp_path))
        real_id = "507f1f77bcf86cd799439011"

        async with lifespan(mcp):
            virtual_id = register_id(real_id)

        clear_registry()
        async with lifespan(mcp):
            assert resolve_id(virtual_id) == real_id

    async def test_write_in_flight_when_a_client_leaves_reaches_the_store(
        self, tmp_path, monkeypatch
    ):
        """Client(mcp) runs teardown inside a cancelled scope.

        Unshielded, the first await there raises: the write is cancelled, the rest of
        teardown is skipped, and FastMCP never runs the lifespan for the next client.
        """
        monkeypatch.setenv("MORGENMCP_DATA_DIR", str(tmp_path))
        real_id = "640a62c9aa5b7e06cf420000"

        async with Client(mcp):
            virtual_id = register_id(real_id)

        clear_registry()
        async with Client(mcp):
            assert resolve_id(virtual_id) == real_id


class TestWithoutStore:
    def test_register_works_without_store(self):
        """In-memory registration works when no store is configured."""
        set_store(None)
        real_id = "507f1f77bcf86cd799439011"
        virtual_id = register_id(real_id)
        assert resolve_id(virtual_id) == real_id

    async def test_load_returns_zero_without_store(self, tmp_path):
        """load_from_store is a graceful no-op when store is None."""
        set_store(None)
        count = await load_from_store(tmp_path, _COLLECTION)
        assert count == 0

    async def test_load_returns_zero_for_missing_directory(self, store, tmp_path):
        """load_from_store returns 0 when the collection directory doesn't exist."""
        await store.setup()
        set_store(store)
        count = await load_from_store(tmp_path, "nonexistent_collection")
        assert count == 0
