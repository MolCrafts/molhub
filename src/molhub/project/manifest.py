"""Pinned project intent and role selection, independent of storage."""

import json
import re
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from molhub.coordinate import Coordinate, InvalidCoordinate


class ProjectError(ValueError):
    """Project failure with a cross-client code."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True)
class _Selection:
    coordinate: str
    roles: frozenset[str]
    expand: bool

    @staticmethod
    def check_shape(roles: Sequence[str] | None) -> None:
        if roles is not None and (
            not isinstance(roles, (list, tuple))
            or not roles
            or any(
                not isinstance(role, str) or not role or re.search(r"[\ud800-\udfff]", role)
                for role in roles
            )
        ):
            raise ProjectError("invalid_project", "Expected a nonempty array of role names.")

    @classmethod
    def selected(cls, pin: str, roles: Sequence[str] | None) -> "_Selection":
        names = frozenset(roles or ())
        if roles is not None and len(names) != len(roles):
            raise ProjectError("duplicate_role", pin)
        return cls(pin, names, roles is None)


# Mask strings and comments before checking bare keys and literal syntax.
# tomllib owns escaping, duplicate keys, array delimiters and TOML whitespace.
_TOKEN = re.compile(r"""[#][^\n]*|'[^'\n]*'|"(?:[^"\\\n]|\\[btnfr"\\uU])*" """, re.X)
_LINE = re.compile(
    r"(?:schema_version[ \t]*=[ \t]*1|\[\[[ \t]*artifacts[ \t]*\]\]"
    r"|coordinate[ \t]*=[ \t]*S|roles[ \t]*=[ \t]*\[[ S,\t\]]*|[ S,\t\]]*)"
)


@dataclass(frozen=True)
class ProjectManifest:
    """Immutable intent. Resolve edited selections before serializing."""

    _items: tuple[_Selection, ...] = ()
    _resolved: bool = True

    @staticmethod
    def pin(text: str, *, stored: bool = False) -> str:
        """Validate a project pin, requiring canonical form in stored documents."""
        try:
            pin = Coordinate.parse(text)
        except InvalidCoordinate as error:
            raise ProjectError("invalid_coordinate", text) from error
        version = pin.version.lower()
        if (
            (stored and text != pin.canonical)
            or not text.isascii()
            or any("\x1c" <= c <= "\x1f" for c in text)
            or "\n" in pin.canonical
            or version == "latest"
            or ".." in version
            or "x" in version.split(".")
        ):
            raise ProjectError("invalid_coordinate", text)
        return pin.canonical

    @classmethod
    def parse(cls, text: str) -> "ProjectManifest":
        """Parse the shared TOML subset without consulting a registry."""
        text = text.replace("\r\n", "\n")
        if "\r" in text:
            raise ProjectError("invalid_project", "Expected LF or CRLF line endings.")
        masked = _TOKEN.sub(lambda m: "" if m[0].startswith("#") else "S", text)
        # Adjacent string tokens can hide TOML triple quotes.
        if "SS" in masked or any(
            not _LINE.fullmatch(line.strip(" \t")) for line in masked.split("\n")
        ):
            raise ProjectError("invalid_project", "Unsupported TOML syntax.")
        try:
            text.encode("utf-8")
            doc = tomllib.loads(text)
        except (ValueError, OverflowError) as error:
            raise ProjectError("invalid_project", str(error)) from error
        if doc.get("schema_version") != 1 or doc.keys() - {"schema_version", "artifacts"}:
            raise ProjectError("invalid_project", "Expected schema_version = 1.")
        rows = doc.get("artifacts", [])
        for row in rows:
            if row.keys() - {"coordinate", "roles"} or not isinstance(row.get("coordinate"), str):
                raise ProjectError("invalid_project", "Expected coordinate and optional roles.")
            _Selection.check_shape(row.get("roles"))
        items = {}
        for row in rows:
            pin = ProjectManifest.pin(row["coordinate"], stored=True)
            if pin in items:
                raise ProjectError("duplicate_coordinate", pin)
            items[pin] = _Selection.selected(pin, row.get("roles"))
        return cls(tuple(items.values()), False)

    def add(self, coordinate: str, roles: Sequence[str] | None = None) -> "ProjectManifest":
        """Union selected roles, or request all roles at the next resolution."""
        _Selection.check_shape(roles)
        pin = ProjectManifest.pin(coordinate)
        new = _Selection.selected(pin, roles)
        items = {item.coordinate: item for item in self._items}
        if old := items.get(pin):
            new = _Selection(pin, old.roles | new.roles, old.expand or new.expand)
        items[pin] = new
        return ProjectManifest(tuple(items.values()), False)

    def remove(self, coordinate: str) -> "ProjectManifest":
        """Drop one pin, including a pin no longer in the registry."""
        pin = ProjectManifest.pin(coordinate)
        kept = tuple(item for item in self._items if item.coordinate != pin)
        if len(kept) == len(self._items):
            raise ProjectError("entry_missing", pin)
        return ProjectManifest(kept, False)

    def resolve(self, lookup: Callable[[str], Iterable[str] | None]) -> "ProjectManifest":
        """Validate against declared role names. Return None from lookup for a missing pin."""
        items = []
        for item in sorted(self._items, key=lambda entry: entry.coordinate):
            declared = lookup(item.coordinate)
            if declared is None:
                raise ProjectError("unknown_artifact", item.coordinate)
            if isinstance(declared, str) or not isinstance(declared, Iterable):
                raise ProjectError("invalid_project", "Expected an iterable of role names.")
            names = tuple(declared)
            _Selection.check_shape(names)
            available = frozenset(names)
            if len(available) != len(names):
                raise ProjectError("invalid_project", "Duplicate registry role.")
            if not item.roles <= available:
                raise ProjectError("unknown_role", item.coordinate)
            roles = available if item.expand else item.roles
            items.append(_Selection(item.coordinate, roles, False))
        return ProjectManifest(tuple(items))

    @property
    def selections(self) -> dict[str, list[str] | None]:
        """Detached draft selections. None means pending expansion."""
        return {
            item.coordinate: None if item.expand else sorted(item.roles) for item in self._items
        }

    @property
    def entries(self) -> list[dict[str, object]]:
        """Return normalized entries with explicit roles."""
        if not self._resolved:
            raise ProjectError("invalid_project", "Resolve the manifest first.")
        return [
            {"coordinate": item.coordinate, "roles": sorted(item.roles)} for item in self._items
        ]

    def to_toml(self) -> str:
        """Serialize resolved intent as canonical TOML with a trailing LF."""
        lines = ["schema_version = 1"]
        for entry in self.entries:
            roles = json.dumps(entry["roles"], ensure_ascii=False).replace("\x7f", "\\u007f")
            lines.extend(
                ["", "[[artifacts]]", f'coordinate = "{entry["coordinate"]}"', f"roles = {roles}"]
            )
        return "\n".join(lines) + "\n"
