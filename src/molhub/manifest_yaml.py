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
        # Composition visits each definition once, before aliases are expanded.
        node = super().compose_mapping_node(anchor)
        explicit = {}
        merge = None
        for key, value in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                if merge is not None:
                    raise yaml.YAMLError(f"duplicate key '<<' at {key.start_mark}")
                merge = value
                continue
            if not isinstance(key, yaml.ScalarNode) or key.tag != self.DEFAULT_SCALAR_TAG:
                raise yaml.YAMLError(
                    f"Manifest keys must be strings. Found a non-string key at {key.start_mark}"
                )
            if key.value in explicit:
                raise yaml.YAMLError(f"duplicate key {key.value!r} at {key.start_mark}")
            explicit[key.value] = (key, value)

        if merge is not None:
            # PyYAML flattening deduplicates key nodes by identity. A repeated
            # alias can then lose precedence to an intervening override.
            # Each composed source already contains its effective string keys.
            sources = merge.value if isinstance(merge, yaml.SequenceNode) else [merge]
            for source in sources:
                if not isinstance(source, yaml.MappingNode):
                    raise yaml.YAMLError(f"expected a mapping for merging at {source.start_mark}")
                for key, value in source.value:
                    explicit.setdefault(key.value, (key, value))
            node.value = list(explicit.values())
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

    def compose_scalar_node(self, anchor: str | None) -> yaml.ScalarNode:
        """Validate every scalar before a merge can discard an overridden default."""
        node = super().compose_scalar_node(anchor)
        value = node.value
        tag = node.tag.removeprefix("tag:yaml.org,2002:")
        if tag == "int" and (self._decimal.fullmatch(value) or self._based.fullmatch(value)):
            # The inherited constructor treats a leading zero as octal.
            number = int(value, 10 if self._decimal.fullmatch(value) else 0)
            try:
                float(number)
            except OverflowError as error:
                raise yaml.YAMLError(f"!!int overflow at {node.start_mark}") from error
            node.value = str(number)
            return node
        if tag == "float":
            if self._special.fullmatch(value):
                return node
            if self._real.fullmatch(value):
                if not math.isfinite(float(value)):
                    raise yaml.YAMLError(f"!!float overflow at {node.start_mark}")
                return node
        elif tag == "bool" and self._boolean.fullmatch(value):
            return node
        elif tag == "null" and self._null.fullmatch(value):
            return node
        elif tag in ("str", "merge"):
            return node
        raise yaml.YAMLError(f"invalid !!{tag} scalar at {node.start_mark}")
