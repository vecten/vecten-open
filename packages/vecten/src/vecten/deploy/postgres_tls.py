"""Public trust anchors for PostgreSQL clients on the laptop and in host bundles."""

from __future__ import annotations

import re
import ssl
from pathlib import Path

import certifi

from vecten_shared.output import ExitCode, Failure

RDS_ROOTS = Path(__file__).parent / "aws" / "rds-roots.pem"
_CERTIFICATE = re.compile(rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----")


def external_ca(project: Path) -> Path:
    path = project / "deploy" / "warehouse-ca.pem"
    if not path.exists() and not path.is_symlink():
        return Path(certifi.where())
    try:
        if not path.resolve().is_relative_to(project.resolve()) or not path.is_file():
            raise ValueError()
        data = path.read_bytes()
        if _CERTIFICATE.sub(b"", data).strip():
            raise ValueError()
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=data.decode("ascii"))
    except OSError, ValueError, RuntimeError:
        raise Failure(
            ExitCode.CONFIG,
            "deploy/warehouse-ca.pem must contain only public PEM certificates inside the project",
        ) from None
    return path
