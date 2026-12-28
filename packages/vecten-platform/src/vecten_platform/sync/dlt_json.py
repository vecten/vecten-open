"""dlt writes JSON through simplejson with the results orjson gives.

orjson has memory-safety advisories without a fixed release, so `vecten_platform.sync` selects
simplejson. Left as dlt calls it, simplejson refuses NaN and infinity, refuses dates and UUIDs
as keys, and marks a UUID value as a type dlt has no column for. Importing this module replaces
the two writing functions dlt's adapter calls; every module that runs a pipeline imports it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, time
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


def dumps(obj: Any, *, default: Callable[[Any], Any], **options: Any) -> str:
    options.update(default=_text_uuid(default), ignore_nan=True)
    try:
        return simplejson.dumps(obj, **options)
    except TypeError:
        # Rewriting the keys copies the whole object, so only one simplejson refused is copied.
        return simplejson.dumps(_text_keys(obj), **options)


def dump(obj: Any, fp: Any, **options: Any) -> None:
    fp.write(dumps(obj, **options))


# The adapter reaches simplejson through this one module attribute.
vars(_simplejson)["simplejson"] = SimpleNamespace(
    dump=dump, dumps=dumps, load=simplejson.load, loads=simplejson.loads
)
