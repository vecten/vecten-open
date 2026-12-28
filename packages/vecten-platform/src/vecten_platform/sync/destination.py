"""The dlt destination, derived from the provider's connection and the loader's credential."""

from __future__ import annotations

from dataclasses import replace
from typing import Never, assert_never

import dlt

from vecten_platform.sync import dlt_json as dlt_json
from vecten_platform.sync.context import RuntimeContext
from vecten_shared.config import load_config, not_on_bigquery
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import ConnectionSpec, snowflake_names

LOADER_SECRET = "LOADER_PASSWORD"
SNOWFLAKE_LOADER_KEY_SECRET = "SNOWFLAKE_LOADER_PRIVATE_KEY"


def _refused_auth(spec: ConnectionSpec) -> Failure:
    return Failure(
        ExitCode.PREREQUISITE,
        "the loader connects with a password, or by key pair on Snowflake; "
        f"the provider offered {spec.auth!r} on {spec.kind}",
    )


def _no_destination(kind: Never) -> Failure:
    # Typed `Never` so that a kind with no case of its own fails the type check; a spec built
    # from an unchecked value still gets this refusal at run time.
    return Failure(
        ExitCode.PREREQUISITE,
        f"no loader destination for warehouse kind {kind!r}; one of: postgres, snowflake",
    )


def build_destination(spec: ConnectionSpec, secret: str):
    """`secret` is the password, or the PEM private key when `spec.auth` is `key_pair`."""
    match spec.kind:
        case "postgres":
            if spec.auth != "password":
                raise _refused_auth(spec)
            return dlt.destinations.postgres(
                credentials={
                    "host": spec.host,
                    "port": spec.port,
                    "username": spec.role,
                    "password": secret,
                    "database": spec.database,
                    **({"query": spec.tls.parameters()} if spec.tls else {}),
                }
            )
        case "snowflake":
            key_pair = spec.auth == "key_pair"
            if spec.auth != "password" and not key_pair:
                raise _refused_auth(spec)
            credential = {"private_key": secret} if key_pair else {"password": secret}
            return dlt.destinations.snowflake(
                credentials={
                    "host": spec.account,
                    "username": spec.role,
                    **credential,
                    "database": spec.database,
                    "role": spec.role,
                    "warehouse": spec.warehouse,
                }
            )
        case "bigquery":
            raise not_on_bigquery("loading with dlt")
        case unknown:
            if spec.auth != "password":
                raise _refused_auth(spec)
            raise _no_destination(unknown)


def loader_connection(ctx: RuntimeContext) -> tuple[ConnectionSpec, str]:
    """The connection dlt and dbt load and build through, and its credential.

    On Snowflake the provider's warehouse connection is the analysts'; loads and builds run
    as the loader service user, which signs in only by key pair. `build_destination` passes
    the role as the user, which holds because the loader's user and role share one name.
    """
    spec = ctx.provider.connection(ctx.env, "warehouse")
    match spec.kind:
        case "snowflake":
            names = snowflake_names(load_config(ctx.project_root), ctx.env)
            spec = replace(spec, role=names.loader_role, auth="key_pair")
            return spec, ctx.provider.get_secret(SNOWFLAKE_LOADER_KEY_SECRET)
        case "postgres":
            return spec, ctx.provider.get_secret(LOADER_SECRET)
        case "bigquery":
            raise not_on_bigquery("loading with dlt")
        case unreachable:
            assert_never(unreachable)


def warehouse_destination(ctx: RuntimeContext):
    return build_destination(*loader_connection(ctx))
