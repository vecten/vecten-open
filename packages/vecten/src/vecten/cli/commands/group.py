import typer

from vecten.cli.runner import JsonFlag, run_command
from vecten_shared.output import ExitCode, Failure, Result

group = typer.Typer(help="MCP groups and membership.")


@group.command("add")
def add(
    name: str | None = typer.Argument(None),
    role: str | None = typer.Option(
        None, "--role", help="The warehouse role to create for the group; its name by default."
    ),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        if not name:
            raise Failure(ExitCode.USAGE, "group add needs a name")
        client = AdminClient(ctx.require_project(), env)
        existing = next((g for g in client.call("groups") if g["name"] == name), None)
        request = {"name": name, **({"role": role} if role else {})}
        data = existing or client.call("groups/create", request)
        return Result(data=data, message=f"Group {name} is available.")

    run_command(json_output, run)


@group.command("bind")
def bind(
    name: str | None = typer.Argument(None),
    role: str | None = typer.Argument(None, help="A role the warehouse already has."),
    confirm: bool = typer.Option(
        False, "--confirm", help="Record the binding once an administrator ran the statement."
    ),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        if not name or not role:
            raise Failure(ExitCode.USAGE, "group bind needs a group and an existing role")
        client = AdminClient(ctx.require_project(), env)
        request = {"group": name, "role": role}
        if confirm:
            data = client.call("groups/confirm-role", request)
            return Result(data=data, message=f"Group {name} reads through {role}.")
        data = client.call("groups/bind", request)
        if data.get("confirmed"):
            return Result(
                data=data,
                message=(
                    f"The binding of {role} to {name} is confirmed. If the grant is gone, a "
                    f"warehouse administrator runs: {data['statement']}"
                ),
            )
        return Result(
            data=data,
            message=(
                f"Review what {role} reads first: {data['review']}\n"
                f"Then a warehouse administrator runs: {data['statement']}\n"
                f"Then record it: vecten group bind {name} {role} --confirm --env {env}"
            ),
        )

    run_command(json_output, run)


@group.command("unbind")
def unbind(
    name: str | None = typer.Argument(None),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        if not name:
            raise Failure(ExitCode.USAGE, "group unbind needs a group")
        data = AdminClient(ctx.require_project(), env).call("groups/unbind", {"group": name})
        return Result(
            data=data,
            message=f"Binding forgotten. A warehouse administrator runs: {data['statement']}",
        )

    run_command(json_output, run)


@group.command("list")
def list_groups(env: str = typer.Option("prod", "--env"), json_output: bool = JsonFlag):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        data = AdminClient(ctx.require_project(), env).call("groups")
        return Result(data={"groups": data}, message=str(data))

    run_command(json_output, run)


@group.command("delete")
def delete(
    name: str | None = typer.Argument(None),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        if not name:
            raise Failure(ExitCode.USAGE, "group delete needs a name")
        data = AdminClient(ctx.require_project(), env).call("groups/delete", {"name": name})
        return Result(data=data, message=f"Deleted group {name}.")

    run_command(json_output, run)


def member(group_name, principal, enabled, env, json_output):
    def run(ctx):
        from vecten.mcp_client import AdminClient

        if not group_name or not principal:
            raise Failure(ExitCode.USAGE, "membership needs a group and a principal ID or email")
        client = AdminClient(ctx.require_project(), env)
        principal_id = principal
        if "@" in principal:
            email = principal.strip().lower()
            principal_id = next(
                (
                    person["id"]
                    for person in client.call("users")
                    if person["email"].lower() == email
                ),
                None,
            )
            if principal_id is None:
                raise Failure(
                    ExitCode.REFUSED,
                    f"No user with email {email} in {env}. Check vecten user list --env {env}.",
                )
        data = client.call(
            "groups/member", {"group": group_name, "id": principal_id, "member": enabled}
        )
        return Result(data=data, message="Membership updated.")

    run_command(json_output, run)


@group.command("add-member")
def add_member(
    name: str | None = typer.Argument(None),
    principal: str | None = typer.Argument(
        None, help="A principal ID or a person's email address."
    ),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    member(name, principal, True, env, json_output)


@group.command("remove-member")
def remove_member(
    name: str | None = typer.Argument(None),
    principal: str | None = typer.Argument(
        None, help="A principal ID or a person's email address."
    ),
    env: str = typer.Option("prod", "--env"),
    json_output: bool = JsonFlag,
):
    member(name, principal, False, env, json_output)


def register(app):
    app.add_typer(group, name="group")
