"""Fills ${name} references in JSON values and paths. Pure."""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

NAME = r"[a-z_][a-z0-9_]{0,31}"
_REFERENCE = re.compile(r"\$\{(" + NAME + r")\}")


def references(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(_REFERENCE.findall(value))
    if isinstance(value, dict):
        return references(list(value.keys())) | references(list(value.values()))
    if isinstance(value, list):
        return set().union(*map(references, value))
    return set()


def fill(value: Any, values: Mapping[str, Any]) -> Any:
    """Replace references in one pass. A value that is only a reference keeps its type."""
    if isinstance(value, str):
        whole = _REFERENCE.fullmatch(value)
        if whole:
            return values[whole[1]]
        return _REFERENCE.sub(lambda match: str(values[match[1]]), value)
    if isinstance(value, dict):
        return {str(fill(key, values)): fill(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item, values) for item in value]
    return value


def fill_path(path: str, values: Mapping[str, Any]) -> str:
    """Values are percent-encoded, so they cannot add a host, a segment or a query."""
    return _REFERENCE.sub(lambda match: quote(str(values[match[1]]), safe=""), path)
