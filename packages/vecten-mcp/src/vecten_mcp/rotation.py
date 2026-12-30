"""Rotate only impersonator's own password without closing principal query connections."""

import json
import secrets
import time
from threading import RLock

from psycopg import sql

from vecten_shared.credentials import password_candidates

# Advisory locks share one number space per database; the feedback fold holds 7361616.
ROTATION_LOCK = 7361617


class PasswordRotation:
    def __init__(self, state, provider, connect, *, clock=time.time):
        self.state, self.provider, self.connect, self.clock = state, provider, connect, clock
        self.lock = RLock()

    def tick(self):
        if self.state.get("rotation", "impersonator") is None:
            self.state.put("rotation", "impersonator", {"at": self.clock()})
        elif self._due():
            # Two servers rotating at once would each store a password and set the other's, so
            # the next check finds the winner's rotation and the loser does nothing.
            with self.state.try_lock(ROTATION_LOCK) as alone:
                if alone and self._due():
                    self.rotate()

    def _due(self):
        return self.clock() - self.state.get("rotation", "impersonator")["at"] >= 30 * 86400

    def rotate(self):
        with self.lock:
            original = self.provider.get_secret("MCP_IMPERSONATOR_PASSWORD")
            connection = None
            for current in password_candidates(original):
                try:
                    connection = self.connect(current)
                    break
                except Exception:
                    continue
            if connection is None:
                raise ValueError("impersonator authentication failed during rotation")
            try:
                pending = secrets.token_urlsafe(48)
                # Persist before changing the database. Either candidate works at every crash
                # boundary; a retry identifies the active one by authenticating it.
                self.provider.put_secret(
                    "MCP_IMPERSONATOR_PASSWORD",
                    json.dumps(
                        {
                            "current": current,
                            "pending": pending,
                        }
                    ),
                )
                connection.execute(
                    sql.SQL("ALTER ROLE impersonator PASSWORD {}").format(sql.Literal(pending))
                )
                # A timeout can follow a committed ALTER; replace the envelope only on success.
                self.provider.put_secret("MCP_IMPERSONATOR_PASSWORD", pending)
                self.state.put("rotation", "impersonator", {"at": self.clock()})
            finally:
                connection.close()
