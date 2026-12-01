"""One process owns authentication, warehouse sessions and periodic maintenance."""

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from vecten_mcp.admin_service import AdminService
from vecten_mcp.administration import Administration
from vecten_mcp.apps import AppScopes
from vecten_mcp.auth.gate import GateService
from vecten_mcp.extensions import McpExtensions
from vecten_mcp.failures import describe_error
from vecten_mcp.feedback import FeedbackService
from vecten_mcp.queries import QueryService
from vecten_mcp.tool_service import ToolService
from vecten_mcp.warehouse.base import WarehouseAdapter

logger = logging.getLogger(__name__)

DEFAULT_AUDIT_RETENTION_DAYS = 90


# What maintenance asks of each collaborator it drives; the services in runtime_setup satisfy
# these, and a test drives the runtime with fakes that hold only these members.
class MaintainedState(Protocol):
    def get(self, kind: str, key: str) -> Mapping[str, object] | None: ...
    def scan(self, kind: str) -> Iterable[tuple[str, Mapping[str, object]]]: ...
    def maintain_audit(self, retention_days: int) -> None: ...
    def close(self) -> None: ...


class MaintainedKeys(Protocol):
    def maintain(self) -> None: ...


class MaintainedAuth(Protocol):
    @property
    def keys(self) -> MaintainedKeys: ...
    @property
    def clock(self) -> Callable[[], float]: ...
    def maintain(self) -> None: ...
    def close(self) -> None: ...


class ExpiringPools(Protocol):
    def expire(self) -> None: ...
    def close(self) -> None: ...


class ReconciledAccess(Protocol):
    def admit(self) -> None: ...
    def reconcile(self) -> None: ...


class Reconciled(Protocol):
    def reconcile(self) -> None: ...


class Reloaded(Protocol):
    def reload(self) -> None: ...


class Ticking(Protocol):
    def tick(self) -> None: ...


class AuditWriter(Protocol):
    def start(self) -> None: ...
    def close(self) -> None: ...


@dataclass
class Runtime:
    state: MaintainedState
    oauth: MaintainedAuth
    extensions: McpExtensions
    adapter: WarehouseAdapter | None
    pools: ExpiringPools | None
    administration: Administration | None = None
    access: ReconciledAccess | None = None
    password_rotation: Ticking | None = None
    model: Reloaded | None = None
    audit: AuditWriter | None = None
    queries: QueryService | None = None
    feedback_resolution: Reconciled | None = None
    gate: GateService | None = None
    apps: AppScopes | None = None
    # Reads when the dbt DAG last finished a build; None where rebuilds keep their grants.
    build_finished: Callable[[], str | None] | None = None
    maintenance_task: asyncio.Task[None] | None = field(default=None, init=False)
    last_reconcile: float = field(default=0, init=False)
    last_build_finished: str | None = field(default=None, init=False)
    build_record_error: str | None = field(default=None, init=False)
    last_model_check: float = field(default=0, init=False)
    last_audit_maintenance: float = field(default=0, init=False)

    tool_service: ToolService = field(init=False)
    admin_service: AdminService = field(init=False)
    feedback: FeedbackService = field(init=False)

    def __post_init__(self):
        self.tool_service = ToolService(self)
        self.admin_service = AdminService(self)
        self.feedback = FeedbackService(self)

    def start(self):
        if self.adapter:
            registry = dict(self.state.scan("provisioner_registry"))
            bound = any(True for _ in self.state.scan("bindings"))
            self.adapter.check_scope(registry, bound=bound)
            self.adapter.cleanup_sessions()
        if self.model:
            self.model.reload()
        if self.apps and self.access:
            # A ship restarts the server with the new bundle, so admission follows its binding
            # from the first request, before the first reconciliation.
            self.access.admit()
        if self.feedback_resolution:
            try:
                self.feedback_resolution.reconcile()
            except Exception as exc:
                logger.error("MCP feedback reconciliation failed: %s", describe_error(exc))
        if self.audit:
            self.audit.start()
        self.maintenance_task = asyncio.create_task(self.maintenance())

    async def maintenance(self):
        while True:
            await asyncio.sleep(30)
            try:
                await asyncio.to_thread(self.tick)
            except Exception as exc:
                logger.error("MCP maintenance failed: %s", describe_error(exc))

    def tick(self):
        # Each maintenance concern retries independently; an unavailable warehouse must
        # not prevent token cleanup or signing-key rotation.
        def attempt(operation):
            try:
                operation()
                return True
            except Exception as exc:
                logger.error("MCP maintenance failed: %s", describe_error(exc))
                return False

        attempt(self.oauth.maintain)
        attempt(self.feedback.fold)
        if self.pools:
            attempt(self.pools.expire)
        now = self.oauth.clock()
        if self.audit and now - self.last_audit_maintenance >= 86400:

            def retain():
                setting = self.state.get("settings", "audit_retention_days")
                days = setting["value"] if setting else DEFAULT_AUDIT_RETENTION_DAYS
                if not isinstance(days, int):
                    raise ValueError(f"audit_retention_days must be a whole number, got {days!r}")
                self.state.maintain_audit(days)

            if attempt(retain):
                self.last_audit_maintenance = now
        if self.model and now - self.last_model_check >= 180:
            if attempt(self.model.reload):
                self.last_model_check = now
        if self.feedback_resolution:
            attempt(self.feedback_resolution.reconcile)
        if self.access:
            finished = None
            if self.build_finished:
                try:
                    finished = self.build_finished()
                    self.build_record_error = None
                except Exception as exc:
                    # Read every 30 seconds, so one failure is logged once until a read succeeds.
                    error = describe_error(exc)
                    if error != self.build_record_error:
                        logger.error("MCP build record unreadable: %s", error)
                    self.build_record_error = error
            rebuilt = finished is not None and finished != self.last_build_finished
            if (rebuilt or now - self.last_reconcile >= 900) and attempt(self.access.reconcile):
                self.last_reconcile = now
                if finished is not None:
                    self.last_build_finished = finished
        if self.password_rotation:
            attempt(self.password_rotation.tick)
        attempt(self.oauth.keys.maintain)

    async def close(self):
        if self.maintenance_task:
            self.maintenance_task.cancel()
            try:
                await self.maintenance_task
            except asyncio.CancelledError:
                pass
        if self.pools:
            await asyncio.to_thread(self.pools.close)
        if self.audit:
            await asyncio.to_thread(self.audit.close)
        self.oauth.close()
        self.state.close()


def build_runtime(root, config, extensions):
    import os

    from vecten_mcp.runtime_setup import configured_runtime
    from vecten_shared.declarations import check_settings
    from vecten_shared.extension_record import read_record

    # The server loads every extension now, so it checks their settings now, before /health
    # can answer: a tool must never run on settings its manifest refuses.
    check_settings(config, read_record(root) or {}, os.environ.get("VECTEN_ENV", "local"))
    return configured_runtime(root, config, extensions)
