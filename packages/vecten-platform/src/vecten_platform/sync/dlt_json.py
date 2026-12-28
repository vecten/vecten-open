"""dlt writes JSON through simplejson with the results orjson gives.

orjson has memory-safety advisories without a fixed release, so `vecten_platform.sync` selects
simplejson. Left as dlt calls it, simplejson refuses NaN and infinity, refuses dates and UUIDs
as keys, and marks a UUID value as a type dlt has no column for.

The text itself has to match too. dlt hashes a row's JSON and keeps the hashes in a pipeline's
state to recognise rows it has loaded, so a row written differently is loaded a second time.

Importing this module replaces the writing functions dlt's adapter calls; every module that runs
a pipeline imports it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from enum import Enum
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import simplejson
from dlt.common.json import _simplejson


def _text_uuid(encode: Callable[[Any], Any]) -> Callable[[Any], Any]:
    return lambda obj: str(obj) if isinstance(obj, UUID) else encode(obj)


def _key(key: Any) -> Any:
    if isinstance(key, Enum):
        return _key(key.value)
    if isinstance(key, (date, time)):
        return key.isoformat()
    return str(key) if isinstance(key, UUID) else key


def _text_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {_key(key): _text_keys(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_text_keys(value) for value in obj]
    return obj


# A string, which stays as it is, or a number Python writes with an exponent of -05 to -09.
_SMALL_FLOAT = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|(\d)(?:\.(\d+))?e-0(\d)')


def _small_float(match: re.Match[str]) -> str:
    """orjson writes 1e-05 as 0.00001, and 1e-06 to 1e-09 without the exponent's zero."""
    whole, fraction, exponent = match.groups()
    if whole is None:
        return match[0]
    if exponent == "5":
        return f"0.0000{whole}{fraction or ''}"
    return match[0].replace("e-0", "e-")


def _as_orjson(text: str) -> str:
    return _SMALL_FLOAT.sub(_small_float, text) if "e-0" in text else text


def dumps(obj: Any, *, default: Callable[[Any], Any], **options: Any) -> str:
    options.update(default=_text_uuid(default), ignore_nan=True)
    try:
        return _as_orjson(simplejson.dumps(obj, **options))
    except TypeError:
        # Rewriting the keys copies the whole object, so only one simplejson refused is copied.
        return _as_orjson(simplejson.dumps(_text_keys(obj), **options))


def dump(obj: Any, fp: Any, **options: Any) -> None:
    fp.write(dumps(obj, **options))


def _utc_z(value: datetime) -> str:
    text = value.isoformat()
    # orjson leaves a subclass, such as pendulum's, to dlt, which writes the offset.
    if type(value) is datetime and value.utcoffset() == timedelta(0):
        return text.removesuffix("+00:00") + "Z"
    return text


_adapter_dumps = _simplejson.dumps


def _dumps(
    obj: Any,
    sort_keys: bool = False,
    pretty: bool = False,
    utc_z: bool = False,
    datetime_encoder: Callable[[datetime], Any] | None = None,
) -> str:
    """dlt's adapter ignores `utc_z`, on which it relies to match hashes from before 1.29."""
    if utc_z and datetime_encoder is None:
        datetime_encoder = _utc_z
    return _adapter_dumps(obj, sort_keys, pretty, datetime_encoder=datetime_encoder)


vars(_simplejson)["dumps"] = _dumps
# The adapter reaches simplejson through this one module attribute.
vars(_simplejson)["simplejson"] = SimpleNamespace(
    dump=dump, dumps=dumps, load=simplejson.load, loads=simplejson.loads
)
