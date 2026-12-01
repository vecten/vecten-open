"""In-memory stand-ins for what Runtime's maintenance drives, each shaped by its protocol."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from vecten_mcp.extensions import McpExtensions


def _nothing() -> None:
    return None


@dataclass
class FakeKeys:
    maintain: Callable[[], None] = _nothing


@dataclass
class FakeAuth:
    clock: Callable[[], float] = lambda: 0.0
    keys: FakeKeys = field(default_factory=FakeKeys)
    maintain: Callable[[], None] = _nothing
    close: Callable[[], None] = _nothing


@dataclass
class FakeState:
    get: Callable[[str, str], Mapping[str, object] | None] = lambda kind, key: None
    scan: Callable[[str], Iterable[tuple[str, Mapping[str, object]]]] = lambda kind: ()
    maintain_audit: Callable[[int], None] = lambda retention_days: None
    close: Callable[[], None] = _nothing


@dataclass
class FakePools:
    expire: Callable[[], None] = _nothing
    close: Callable[[], None] = _nothing


@dataclass
class FakeAccess:
    reconcile: Callable[[], None] = _nothing
    admit: Callable[[], None] = _nothing


@dataclass
class FakeModel:
    reload: Callable[[], None] = _nothing


@dataclass
class FakeRotation:
    tick: Callable[[], None] = _nothing


@dataclass
class FakeAudit:
    start: Callable[[], None] = _nothing
    close: Callable[[], None] = _nothing


def no_extensions() -> McpExtensions:
    return McpExtensions(tools={}, auth={}, provisioning={}, audit_sinks={})
