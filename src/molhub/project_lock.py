"""Portable lock evidence and deterministic update policy."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from copy import deepcopy
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import yaml
from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator

from molhub.coordinate import Coordinate
from molhub.project.manifest import ProjectError, ProjectManifest
from molhub.registry import Registry
from molhub.snapshot_errors import SnapshotError

# Match normalized field names, not substrings such as token_count or activation.
_SECRET = re.compile(
    r"[a-z0-9]*(?:accesstoken|authtoken|apikey|password|credentials?|secretaccesskey|clientsecret)"
    r"|(?:access|auth|api|refresh|bearer|hf|github|private|session|download|registry)?token"
    r"|(?:api|private|access|secret|ssh)key|(?:client|aws|api)?secret"
    r"|passwd|authorization|cookie|signature|signedurl"
)
_HOOK = re.compile(
    r"(?:pre|post|on)?(?:install|load|run|download|fetch|exec|sync|import|python|shell)?"
    r"(?:hook|script|command)s?|exec(?:ute|utable)?|shell|entrypoint"
    r"|(?:pre|post|on)(?:install|load|download|fetch|sync)|trustremotecode|remotecode|pythoncode|cmd"
)
_PATH = re.compile(r"^(?:[/\\]|[a-zA-Z]:[/\\]|~[/\\])|(?:^|[/\\])\.\.(?:[/\\]|$)")
_AUTH = re.compile(
    r"://[^/\s?#]*@|(?:^|\s)bearer\s+\S|(?:^|[?&;#\s])(?:[^=&\s]*(?:token|signature|credential|secret|password|api[_-]?key)|sig|key|auth|awsaccesskeyid|policy|key-pair-id)=",
    re.I,
)
_BAD_NAME = re.compile(
    r'[/\\:*?"<>|\x00-\x1f\x7f-\x9f]|[. ]$|^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', re.I
)


class LockJson:
    """Scalar-ordered JSON with ECMAScript binary64 spelling."""

    @staticmethod
    def number(value: float) -> str:
        if not math.isfinite(value):
            raise ProjectError("invalid_lock")
        if not value:
            return "0"
        # repr supplies shortest round-trip digits. ECMAScript selects fixed
        # notation for [1e-6, 1e21) and never pads exponents.
        digits, _, exponent = repr(value).partition("e")
        if not exponent:
            return digits.removesuffix(".0")
        power = int(exponent)
        if -6 <= power < 21:
            return format(Decimal(repr(value)), "f")
        return f"{digits}e{power:+d}"

    @classmethod
    def render(cls, value: Any) -> str:
        if isinstance(value, dict):
            return (
                "{"
                + ",".join(cls.render(k) + ":" + cls.render(value[k]) for k in sorted(value))
                + "}"
            )
        if isinstance(value, list):
            return "[" + ",".join(map(cls.render, value)) + "]"
        if type(value) in (int, float):
            return cls.number(float(value))
        return json.dumps(value, ensure_ascii=False, allow_nan=False)

    @classmethod
    def check(cls, value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ProjectError("invalid_lock")
                cls.check(key)
                field = re.sub("[^a-z0-9]", "", key.lower())
                if (
                    _SECRET.fullmatch(field)
                    or _HOOK.fullmatch(field)
                    or (
                        field == "entrypoints"
                        and not (key == "entry_points" and isinstance(item, list))
                    )
                ):
                    raise ProjectError("unsafe_lock")
                cls.check(item)
        elif isinstance(value, list):
            for item in value:
                cls.check(item)
        elif isinstance(value, str):
            value.encode("utf-8")
            text = unquote(value, errors="strict")
            if (
                _PATH.search(text)
                or _AUTH.search(text)
                or re.search(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----", text)
                or "\0" in text
                or text.lower().startswith("file:")
            ):
                raise ProjectError("unsafe_lock")
        elif value is not None and (
            type(value) not in (int, float, bool) or not math.isfinite(value)
        ):
            raise ProjectError("invalid_lock")


class ProjectLock:
    """An admitted lock. All returned document views are detached."""

    @staticmethod
    @cache
    def _schema() -> Validator:
        path = Path(__file__).with_name("schema") / "project-lock.schema.yaml"
        return Draft202012Validator(yaml.safe_load(path.read_text(encoding="utf-8")))

    def __init__(self, document: dict[str, Any]):
        try:
            LockJson.check(document)
            if not self._schema().is_valid(document):
                raise ProjectError("invalid_lock")
            revision = document["registry"]["source_revision"]
            if revision is not None and len(revision) != 40:
                raise ProjectError("invalid_lock")
            entries = []
            paths = set()
            for row in document["artifacts"]:
                pin = ProjectManifest.pin(row["coordinate"], stored=True)
                manifest = deepcopy(row["manifest"])
                selected = row["selected_roles"]
                roles = {a["role"] for a in manifest["artifacts"]}
                if (
                    manifest["coordinate"] != pin
                    or selected != sorted(selected)
                    or not set(selected) <= roles
                ):
                    raise ProjectError("invalid_lock")
                prefix = Coordinate.parse(pin).cache_path()
                for file in manifest["artifacts"]:
                    file.setdefault("digest", None)
                    # Registry admission restricts roles to segments that the
                    # shared cache preserves verbatim. No lossy alias is valid.
                    key = prefix + "/" + file["role"]
                    if key in paths:
                        raise ProjectError("invalid_lock")
                    paths.add(key)
                    if any(
                        _BAD_NAME.search(unquote(name)) or unquote(name) in (".", "..")
                        for name in (file["filename"], file["role"])
                    ):
                        raise ProjectError("unsafe_lock")
                    for locator in file["locators"]:
                        if (
                            locator != locator.strip()
                            or "\\" in locator
                            or re.search(r"[\x00-\x1f\x7f-\x9f\ufeff]", locator)
                        ):
                            raise ProjectError("unsafe_lock")
                entries.append(manifest)
            Registry.from_document({"entries": entries})
            self._text = LockJson.render(document) + "\n"
        except ProjectError as exc:
            if exc.code == "unsafe_lock":
                raise
            raise ProjectError("invalid_lock") from exc
        except (SnapshotError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            raise ProjectError("invalid_lock") from exc

    @classmethod
    def parse(cls, raw: bytes | str) -> ProjectLock:
        """Reject duplicate keys and invalid UTF-8 before schema validation."""
        try:
            return cls(Registry.decode(raw.encode() if isinstance(raw, str) else raw))
        except ProjectError:
            raise
        except (ValueError, RecursionError) as exc:
            raise ProjectError("invalid_lock") from exc

    @property
    def document(self) -> dict[str, Any]:
        return json.loads(self._text)

    def to_json(self) -> str:
        """Return compact JSON including its final newline."""
        return self._text

    @staticmethod
    def project(entry: dict[str, Any]) -> dict[str, Any]:
        """Omit only unpublished digests in a detached registry entry."""
        entry = deepcopy(entry)
        for file in entry["artifacts"]:
            if "digest" not in file:
                raise ProjectError("invalid_lock")
            if file["digest"] is None:
                del file["digest"]
        return entry

    @classmethod
    def resolve(
        cls,
        intent: ProjectManifest,
        lookup: Callable[[str], dict[str, Any] | None],
        revision: str | None,
    ) -> ProjectLock:
        """Resolve one selected registry without fetching any artifact."""
        evidence: dict[str, dict[str, Any]] = {}

        def roles(pin: str):
            entry = lookup(pin)
            if entry is None:
                return None
            evidence[pin] = entry
            return [a["role"] for a in entry["artifacts"]]

        selections = intent.resolve(roles).selections
        return cls(
            {
                "schema_version": 1,
                "registry": {"schema": Registry.schema_id(), "source_revision": revision},
                "artifacts": [
                    {
                        "coordinate": pin,
                        "selected_roles": names,
                        "manifest": cls.project(evidence[pin]),
                    }
                    for pin, names in selections.items()
                ],
            }
        )

    def replaces(self, old: ProjectLock, *, refresh: bool = False) -> bool:
        """Check retained immutable evidence before allowing any replacement."""
        before, after = old.document, self.document
        prior = {row["coordinate"]: row for row in before["artifacts"]}
        for row in after["artifacts"]:
            pin = row["coordinate"]
            if pin in prior and LockJson.render(prior[pin]["manifest"]) != LockJson.render(
                row["manifest"]
            ):
                raise ProjectError("registry_drift", pin)
        if not refresh and before["registry"] != after["registry"]:
            if [(r["coordinate"], r["selected_roles"]) for r in before["artifacts"]] != [
                (r["coordinate"], r["selected_roles"]) for r in after["artifacts"]
            ]:
                raise ProjectError("refresh_required")
            return False
        return self._text != old._text
