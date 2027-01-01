"""Closed-object field validation shared by manifest readers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any


class InvalidManifest(ValueError):
    """A manifest violation with a stable conformance code."""

    def __init__(self, message: str, *, code: str = "invalid_manifest") -> None:
        super().__init__(message)
        self.code = code


class _Fields:
    """Read one closed object from the authored manifest without YAML coercion."""

    def __init__(self, data: Mapping[str, Any], allowed: set[str], where: str) -> None:
        if not isinstance(data, Mapping):
            raise InvalidManifest(f"{where} must be a mapping, got {type(data).__name__}.")
        for key in data:
            if key not in allowed:
                raise InvalidManifest(f"{where} has unsupported field {key!r}.")
        self.data = data
        self.where = where

    def text(self, key: str, *, allow_empty: bool = False) -> str:
        if key not in self.data:
            raise InvalidManifest(f"{self.where} is missing required field {key!r}.")
        value = self.data[key]
        if not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value):
            raise InvalidManifest(f"{self.where} expects {key!r} to be a Unicode string.")
        if not value and not allow_empty:
            raise InvalidManifest(f"{self.where} has an empty {key!r}.")
        return value

    def strings(self, key: str) -> list[str]:
        values = self.data.get(key, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value) for value in values
        ):
            raise InvalidManifest(f"{self.where} expects {key!r} to be a list of strings.")
        return values
