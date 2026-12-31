"""Typed, declarative metadata shared by manifests and registry entries."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import Any, Literal, Self

from molhub.coordinate import Coordinate, InvalidCoordinate

_SAFE_INTEGER = 9007199254740991


@dataclass(frozen=True)
class _Record:
    """Closed records use the same field names on the wire and in Python."""

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> Self:
        """Read a closed record, distinguishing omitted fields from explicit null."""
        if not isinstance(data, Mapping):
            raise ValueError("expected an object")
        values = dict(data)
        if "kind" in cls.__dataclass_fields__ and values.pop("kind", None) != getattr(cls, "kind"):
            raise ValueError("kind does not match the enclosing artifact")
        for key, value in values.items():
            if not isinstance(key, str) or value is None:
                raise ValueError(f"invalid {key!r}")
            if isinstance(value, list):
                values[key] = tuple(value)
        try:
            return cls(**values)
        except TypeError as error:
            raise ValueError(str(error)) from error

    def to_mapping(self) -> dict[str, Any]:
        """Return a detached JSON-compatible profile or declaration."""
        result = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, tuple):
                value = [v.to_mapping() if isinstance(v, _Record) else v for v in value]
            elif isinstance(value, Mapping):
                value = dict(value)
            if value is not None:
                result[item.name] = value
        return result

    def _strings(self, *names: str) -> None:
        for name in names:
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a nonempty string")

    def _vocabulary(self, *names: str) -> None:
        for name in names:
            items = getattr(self, name)
            if not isinstance(items, tuple) or not all(isinstance(v, str) and v for v in items):
                raise ValueError(f"{name} must be an array of nonempty strings")

    @staticmethod
    def _pin(value: str, path: str) -> None:
        message = f"{path} must be a canonical pinned dataset coordinate"
        try:
            pin = Coordinate.parse(value)
        except InvalidCoordinate as error:
            raise ValueError(message) from error
        if pin.kind != "dataset" or pin.canonical != value:
            raise ValueError(message)


@dataclass(frozen=True)
class DatasetProfile(_Record):
    """Discovery vocabulary and optional published counts."""

    domains: tuple[str, ...]
    tasks: tuple[str, ...]
    splits: tuple[str, ...]
    roles: tuple[str, ...]
    authors: tuple[str, ...]
    sample_count: int | None = None
    structure_count: int | None = None
    elements: tuple[str, ...] | None = None
    kind: Literal["dataset"] = field(default="dataset", init=False)

    def __post_init__(self) -> None:
        self._vocabulary("domains", "tasks", "splits", "roles", "authors")
        if self.elements is not None:
            self._vocabulary("elements")
        for key in ("sample_count", "structure_count"):
            value = getattr(self, key)
            if value is None:
                continue
            if isinstance(value, float) and value.is_integer():
                value = int(value)
                object.__setattr__(self, key, value)
            if type(value) is not int or not 0 <= value <= _SAFE_INTEGER:
                raise ValueError(f"{key} must be a nonnegative safe integer")


@dataclass(frozen=True)
class ModelDeclaration(_Record):
    """One model input or output."""

    name: str
    type: str
    units: str | None = None

    def __post_init__(self) -> None:
        self._strings("name", "type")
        if self.units is not None:
            self._strings("units")


@dataclass(frozen=True)
class Evaluation(_Record):
    """A reported metric with its published reference."""

    metric: str
    value: float
    reference: str
    unit: str | None = None
    split: str | None = None
    dataset: str | None = None

    def __post_init__(self) -> None:
        self._strings("metric", "reference")
        for key in ("unit", "split", "dataset"):
            if getattr(self, key) is not None:
                self._strings(key)
        if self.dataset is not None:
            self._pin(self.dataset, "dataset")
        if type(self.value) not in (int, float):
            raise ValueError("value must be a finite number")
        # Evidence uses the same binary64 representation as the JavaScript reader.
        try:
            number = float(self.value)
        except OverflowError as error:
            raise ValueError("value must be a finite number") from error
        if not math.isfinite(number):
            raise ValueError("value must be a finite number")
        if abs(number) > _SAFE_INTEGER:
            object.__setattr__(self, "value", number)


@dataclass(frozen=True)
class ModelProfile(_Record):
    """Model interface, scalar parameters and declared provenance."""

    framework: str
    format: str
    task: str
    elements: tuple[str, ...]
    inputs: tuple[ModelDeclaration, ...]
    outputs: tuple[ModelDeclaration, ...]
    hyperparameters: Mapping[str, str | bool | int | float]
    training_datasets: tuple[str, ...]
    checkpoint_roles: tuple[str, ...]
    evaluations: tuple[Evaluation, ...]
    kind: Literal["model"] = field(default="model", init=False)

    def __reduce__(self):
        """Rebuild the read-only parameter mapping from ordinary data."""
        return type(self).from_mapping, (self.to_mapping(),)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> Self:
        """Decode nested declarations without loading any model or dataset."""
        if not isinstance(data, Mapping):
            raise ValueError("expected an object")
        values = dict(data)
        for key, record in (
            ("inputs", ModelDeclaration),
            ("outputs", ModelDeclaration),
            ("evaluations", Evaluation),
        ):
            if not isinstance(values.get(key), list):
                raise ValueError(f"{key} must be an array")
            try:
                values[key] = tuple(record.from_mapping(v) for v in values[key])
            except ValueError as error:
                raise ValueError(f"{key}: {error}") from error
        return super().from_mapping(values)

    def __post_init__(self) -> None:
        self._strings("framework", "format", "task")
        self._vocabulary("elements", "training_datasets", "checkpoint_roles")
        for key in ("inputs", "outputs"):
            items = getattr(self, key)
            if (
                not isinstance(items, tuple)
                or not items
                or not all(isinstance(item, ModelDeclaration) for item in items)
            ):
                raise ValueError(f"{key} must contain model declarations")
        if not isinstance(self.evaluations, tuple) or not all(
            isinstance(e, Evaluation) for e in self.evaluations
        ):
            raise ValueError("evaluations must contain published metrics")
        for index, dataset in enumerate(self.training_datasets):
            self._pin(dataset, f"training_datasets[{index}]")
        if not self.checkpoint_roles or len(set(self.checkpoint_roles)) != len(
            self.checkpoint_roles
        ):
            raise ValueError("checkpoint_roles must be nonempty and unique")
        if not isinstance(self.hyperparameters, Mapping):
            raise ValueError("hyperparameters must be an object")
        for name, value in self.hyperparameters.items():
            if not isinstance(name, str) or not name:
                raise ValueError("hyperparameters require nonempty string names")
            if type(value) in (str, bool):
                continue
            if not isinstance(value, (int, float)) or not -_SAFE_INTEGER <= value <= _SAFE_INTEGER:
                raise ValueError(
                    f"hyperparameters.{name} must be a string, boolean or safe finite number"
                )
        object.__setattr__(self, "hyperparameters", MappingProxyType(dict(self.hyperparameters)))


@dataclass(frozen=True)
class PluginProfile(_Record):
    """Plugin declarations. No entry point is imported or executed."""

    host: str
    host_version: str
    entry_points: tuple[str, ...]
    capabilities: tuple[str, ...]
    package: str
    permissions: tuple[str, ...]
    kind: Literal["plugin"] = field(default="plugin", init=False)

    def __post_init__(self) -> None:
        self._strings("host", "host_version", "package")
        self._vocabulary("entry_points", "capabilities", "permissions")
        if not self.entry_points:
            raise ValueError("entry_points must be nonempty")


Profile = DatasetProfile | ModelProfile | PluginProfile
