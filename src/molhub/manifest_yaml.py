"""Safe YAML with the scalar vocabulary used by registry-tools (YAML core)."""

import math
import re
from typing import Any

import yaml


class ManifestLoader(yaml.SafeLoader):
    """Read plain and explicitly tagged scalars with the same core rules."""

    _decimal = re.compile(r"[+-]?[0-9]+")
    _based = re.compile(r"[+-]?0(?:b[01]+|o[0-7]+|x[0-9a-fA-F]+)")
    _real = re.compile(r"(?:[+-]?[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
    _boolean = re.compile(r"true|True|TRUE|false|False|FALSE")
    _null = re.compile(r"~|null|Null|NULL|")
    _special = re.compile(r"[+-]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)")

    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        # Composition visits each definition once. Later merge expansion can
        # revisit an alias after inherited and overriding keys have been combined.
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag not in (
                self.DEFAULT_SCALAR_TAG,
                "tag:yaml.org,2002:merge",
            ):
                raise yaml.YAMLError(f"Manifest keys must be strings at {key.start_mark}")
            name = "<<" if key.tag == "tag:yaml.org,2002:merge" else key.value
            if name in seen:
                raise yaml.YAMLError(f"duplicate key {name!r} at {key.start_mark}")
            seen.add(name)
        return node

    def resolve(self, kind: Any, value: Any, implicit: Any) -> str:
        if kind is yaml.ScalarNode and implicit[0]:
            if self._decimal.fullmatch(value) or self._based.fullmatch(value):
                return "tag:yaml.org,2002:int"
            if self._real.fullmatch(value) or self._special.fullmatch(value):
                return "tag:yaml.org,2002:float"
            if self._boolean.fullmatch(value):
                return "tag:yaml.org,2002:bool"
            if self._null.fullmatch(value):
                return "tag:yaml.org,2002:null"
            if value == "<<":
                return "tag:yaml.org,2002:merge"
            return self.DEFAULT_SCALAR_TAG
        return super().resolve(kind, value, implicit)

    def construct_scalar(self, node: yaml.ScalarNode) -> str:
        """Validate explicit tags before PyYAML's YAML 1.1 constructors see them."""
        value = super().construct_scalar(node)
        tag = node.tag.removeprefix("tag:yaml.org,2002:")
        if tag == "int" and (self._decimal.fullmatch(value) or self._based.fullmatch(value)):
            # The inherited constructor treats a leading zero as octal.
            number = int(value, 10 if self._decimal.fullmatch(value) else 0)
            try:
                float(number)
            except OverflowError as error:
                raise yaml.YAMLError(f"!!int overflow at {node.start_mark}") from error
            return str(number)
        if tag == "float":
            if self._special.fullmatch(value):
                return value
            if self._real.fullmatch(value):
                if not math.isfinite(float(value)):
                    raise yaml.YAMLError(f"!!float overflow at {node.start_mark}")
                return value
        elif tag == "bool" and self._boolean.fullmatch(value):
            return value
        elif tag == "null" and self._null.fullmatch(value):
            return value
        elif tag in ("str", "merge"):
            return value
        raise yaml.YAMLError(f"invalid !!{tag} scalar at {node.start_mark}")
