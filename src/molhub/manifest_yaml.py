"""Safe YAML with the scalar vocabulary used by registry-tools (YAML core)."""

import math
import re
from typing import Any

import yaml


class ManifestLoader(yaml.SafeLoader):
    """Keep plain yes/on and dates as text, and read decimal exponents as numbers."""

    _decimal = re.compile(r"[+-]?[0-9]+")
    _based = re.compile(r"[+-]?0(?:b[01]+|o[0-7]+|x[0-9a-fA-F]+)")
    _real = re.compile(r"(?:[+-]?[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        # Inspect explicit keys before flattening so a merge can still be overridden.
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise yaml.YAMLError(f"duplicate key {key.value!r} at {key.start_mark}")
                seen.add(key.value)
        super().flatten_mapping(node)

    def resolve(self, kind: Any, value: Any, implicit: Any) -> str:
        tag = super().resolve(kind, value, implicit)
        if kind is yaml.ScalarNode and implicit[0]:
            if self._decimal.fullmatch(value):
                return "!decimal"
            if self._based.fullmatch(value):
                return "!based"
            if self._real.fullmatch(value):
                number = float(value)
                return (
                    "tag:yaml.org,2002:float" if math.isfinite(number) else self.DEFAULT_SCALAR_TAG
                )
            if tag.endswith(":bool") and value.lower() not in {"true", "false"}:
                return self.DEFAULT_SCALAR_TAG
            if tag.endswith((":timestamp", ":int")):
                return self.DEFAULT_SCALAR_TAG
            if tag.endswith(":float") and value.lower().lstrip("+-") not in {".inf", ".nan"}:
                return self.DEFAULT_SCALAR_TAG
        return tag


ManifestLoader.add_constructor("!decimal", lambda loader, node: int(loader.construct_scalar(node)))
ManifestLoader.add_constructor("!based", lambda loader, node: int(loader.construct_scalar(node), 0))
