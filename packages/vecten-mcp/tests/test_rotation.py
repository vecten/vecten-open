import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from vecten_mcp.rotation import PasswordRotation, password_candidates
from vecten_mcp.state import StateStore


class Store:
    def __init__(self):
        self.value = "old-password"
        self.fail_finalize = False

    def get_secret(self, name):
        return self.value

    def put_secret(self, name, value):
        if self.fail_finalize and not value.startswith("{"):
            raise OSError("store temporarily unavailable")
        self.value = value


def fixture():
    provider = Store()
    warehouse = SimpleNamespace(password="old-password", closed=0)

    def connect(password):
        if password != warehouse.password:
            raise ValueError("authentication failed")

        class Connection:
            def execute(self, query):
                # The final literal in the safely composed ALTER ROLE query is the new value.
                warehouse.password = query._obj[-1]._obj

            def close(self):
                warehouse.closed += 1

        return Connection()

    state = StateStore("sqlite://")
    return provider, warehouse, PasswordRotation(state, provider, connect, clock=lambda: 100)


def test_rotation_persists_new_password_and_leaves_active_connections_alone():
    provider, warehouse, rotation = fixture()
    rotation.rotate()
    assert provider.value == warehouse.password != "old-password"
    assert warehouse.closed == 1
    assert rotation.state.get("rotation", "impersonator")["at"] == 100


def test_interruption_after_database_change_keeps_both_candidates_recoverable():
    provider, warehouse, rotation = fixture()
    provider.fail_finalize = True
    with pytest.raises(OSError):
        rotation.rotate()
    pending = json.loads(provider.value)
    assert pending["current"] == "old-password"
    assert warehouse.password in password_candidates(provider.value)
    provider.fail_finalize = False
    rotation.rotate()
    assert provider.value == warehouse.password


def test_a_store_that_does_not_serve_the_envelope_leaves_the_password_alone():
    provider, warehouse, rotation = fixture()

    def refuse(name, value):
        raise OSError("stored, but not served yet")

    provider.put_secret = refuse
    with pytest.raises(OSError):
        rotation.rotate()
    assert warehouse.password == "old-password"
    assert rotation.state.get("rotation", "impersonator") is None


DUE = 31 * 86400


class SharedLock:
    """The Postgres lock two servers share, over one state store."""

    def __init__(self, state):
        self.state, self.held = state, False
        self.get, self.put = state.get, state.put

    @contextmanager
    def try_lock(self, number):
        if self.held:
            yield False
            return
        self.held = True
        try:
            yield True
        finally:
            self.held = False


def due_servers():
    """Two servers over one secret store, one database and one state, both past the schedule."""
    provider, warehouse, first = fixture()
    state = SharedLock(first.state)
    state.put("rotation", "impersonator", {"at": 0})
    servers = [
        PasswordRotation(state, provider, first.connect, clock=lambda: DUE) for _ in range(2)
    ]
    return provider, warehouse, servers


def test_a_second_server_leaves_a_running_rotation_alone():
    provider, warehouse, (first, second) = due_servers()
    store, writes = provider.put_secret, []

    def overtaken(name, value):
        store(name, value)
        writes.append(value)
        # The other server's check comes due between this one's write and its password change.
        second.tick()

    provider.put_secret = overtaken
    first.tick()
    assert len(writes) == 2
    assert provider.value == warehouse.password == writes[-1]


def test_a_server_that_was_late_does_not_rotate_again():
    provider, warehouse, (first, second) = due_servers()
    first.tick()
    rotated = provider.value
    # It read the old schedule before the first server finished.
    reads = iter([{"at": 0}, {"at": 0}])
    current = second.state.get
    second.state.get = lambda kind, key: next(reads, None) or current(kind, key)
    second.tick()
    assert provider.value == warehouse.password == rotated


def test_a_failed_rotation_frees_the_lock_for_the_next_check():
    provider, warehouse, (first, second) = due_servers()
    provider.fail_finalize = True
    with pytest.raises(OSError):
        first.tick()
    provider.fail_finalize = False
    second.tick()
    assert provider.value == warehouse.password


def test_a_rotation_waits_for_its_schedule():
    provider, warehouse, rotation = fixture()
    rotation.tick()
    rotation.tick()
    assert provider.value == warehouse.password == "old-password"
