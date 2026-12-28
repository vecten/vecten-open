"""dlt runs on simplejson and writes what orjson wrote; the expected texts are orjson's own."""

import io
import os
import subprocess
import sys
import tomllib
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import Enum
from pathlib import Path
from uuid import UUID

import duckdb
import pytest

from vecten_platform.sync import runner  # noqa: F401  # as a sync loads it

REPO = Path(__file__).parents[3]
KEY = UUID(int=1)


class Colour(Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (float("nan"), "null"),
        (float("-inf"), "null"),
        ([1.5, {"x": float("inf")}], '[1.5,{"x":null}]'),
        (KEY, f'"{KEY}"'),
        ({KEY: 1}, f'{{"{KEY}":1}}'),
        ({date(2026, 1, 2): {time(3, 4): 1}}, '{"2026-01-02":{"03:04:00":1}}'),
        ({Colour.RED: Colour.RED}, '{"red":"red"}'),
        ({2: "a", None: "b", True: "c"}, '{"2":"a","null":"b","true":"c"}'),
        ("zażółć\u2028", '"zażółć\u2028"'),
    ],
)
def test_values_are_written_as_orjson_writes_them(value, text):
    from dlt.common import json

    written, typed = io.BytesIO(), io.BytesIO()
    json.dump(value, written)
    json.typed_dump(value, typed)
    assert json.dumps(value) == json.typed_dumps(value) == text
    assert written.getvalue() == typed.getvalue() == text.encode()


def test_typed_values_survive_a_round_trip():
    from dlt.common import json

    row = {"at": datetime(2026, 1, 2, tzinfo=UTC), "day": date(2026, 1, 2), "sum": Decimal("1.10")}
    assert json.typed_loads(json.typed_dumps(row)) == row


def test_a_value_with_no_json_form_is_still_refused():
    from dlt.common import json

    with pytest.raises(TypeError, match="not JSON serializable"):
        json.dumps({"x": {1, 2}})


def test_a_sync_loads_nan_and_uuid_values(tmp_path):
    import dlt

    @dlt.resource(primary_key="id", write_disposition="merge", columns={"j": {"data_type": "json"}})
    def things():
        yield {"id": KEY, "n": 1.5, "j": {"x": float("nan")}}
        yield {"id": UUID(int=2), "n": float("nan"), "j": {"x": 1.0}}

    pipeline = dlt.pipeline(
        "json_values",
        destination=dlt.destinations.duckdb(str(tmp_path / "w.duckdb")),
        dataset_name="raw",
        pipelines_dir=str(tmp_path),
    )
    pipeline.run(things())
    with duckdb.connect(str(tmp_path / "w.duckdb")) as warehouse:
        rows = warehouse.execute("select id, n, j from raw.things order by id").fetchall()
    assert rows == [(str(KEY), 1.5, '{"x":null}'), (str(UUID(int=2)), None, '{"x":1.0}')]


def test_an_installed_orjson_is_never_imported(tmp_path):
    # Whoever installs the package gets orjson with dlt; the workspace alone leaves it out.
    (tmp_path / "orjson.py").write_text("raise SystemExit('orjson was imported')\n")
    env = {k: v for k, v in os.environ.items() if k != "DLT_USE_JSON"}
    env["PYTHONPATH"] = str(tmp_path)
    code = (
        "import vecten_platform.sync.runner\n"
        "from dlt.common import json\n"
        "assert json._impl_name == 'simplejson', json._impl_name\n"
    )
    script = tmp_path / "check.py"
    script.write_text(code)
    done = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_workspace_locks_no_orjson():
    lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
    assert "orjson" not in {package["name"] for package in lock["package"]}
