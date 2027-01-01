"""Portable lock evidence and deterministic update policy."""

from __future__ import annotations

import json
import math
import re
import unicodedata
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

# Credential names retain their meaning across provider and service prefixes.
_SECRET = re.compile(
    r"(?:token|apikey|password|passwd|credentials?|accesskey(?:id)?|privatekey|authkey|"
    r"secretkey|accountkey|sshkey|secret|authorization|cookie|signature|signedurl)$"
)
_TOKENIZER = re.compile(
    r"(?:use|add)?(?:additional(?:special)?|mask|pad|cls|sep|unk|bos|eos|sos|special|decoderstart|"
    r"start|end|blank|replacement|image|audio|video)token"
)
_EVENT = re.compile(r"^(?:[Oo][Nn][_.-]|on[A-Z])")
_ASSIGNMENT = re.compile(
    r"""(?<![a-zA-Z0-9_.-])([a-zA-Z0-9_.-]+)["']?\s*(?::?=|[：:](?!//))(?=\s*[^=\s])"""
)
# Scan token starts once. Punctuation and Markdown quoting separate tokens,
# except for internal name characters, path separators and remote scheme slashes.
_BOUNDARY = re.compile(r"""(?<![\w./\\:-])|(?<=:)(?!//)""")
_MARKUP = re.compile(r"""[\x60*~"'‘’“”]+|(?<!\w)_+|_+(?!\w)""")
_ARGUMENT = re.compile(
    r"""(?:--?([a-zA-Z0-9_.-]+)|bearer)(?=(?:"?\s*[,，、]\s*|"?\s+|")\S)""", re.I
)
_SHELL_EXPANSION = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*):?[-=+?]")
# Preserve word boundaries for script (e.g. transcript is scientific evidence).
_EXECUTION = re.compile(
    r"(?:^|[^a-z0-9])(?:scripts?|commands?|cmd|exec|execute|executable|shell|entrypoint)"
    r"(?:[_.-]?(?:path|file)s?)?$",
    re.I,
)
_HOOK = re.compile(
    r"[a-z0-9]*(?:hook|callback)s?|on(?:sanity|optimizer|eval|log|train|test|validat(?:e|ion)|predict|fit|save|load|"
    r"checkpoint|batch|epoch|step|before|after|exception|init)[a-z0-9]*"
    r"|(?:pre|post|on)?(?:install|load|run|download|fetch|exec|sync|import|python|shell|train|fit)?"
    r"(?:script|command)s?|exec(?:ute|utable)?|shell|entrypoint"
    r"|(?:pre|post|on)(?:install|load|download|fetch|sync)|trustremotecode|remotecode|pythoncode|cmd"
)
# Use the union of Python and ECMAScript whitespace on the scanning view.
_SPACE = re.compile(r"[\s\ufeff]")
# Only the separator is exempt. Require a complete unit/basis token,
# including paired groups, before a boundary other than a path separator.
_SCIENTIFIC_SLASH = re.compile(
    r"(\([\w,+-]+(?:/[\w,+-]+)*\))/(?=[\w+-]+"
    r"(?:(?:\([\w,+-]+\)|\[[\w,+-]+\]|\{[\w,+-]+\})[\w+-]*)*"
    r"\.*(?![\w./\\(\[{+-]))"
)
# Exclude only the unit expression from path detection, keeping surrounding prose.
_ENERGY_UNIT = re.compile(r"\((?:[mkM]?eV|[mkM]?J|k?cal|Ha|Ry)[ \t]+/(?:atoms?|molecules?|mol)\)")
_PATH = re.compile(r"[/\\](?!\s)|[a-zA-Z]:[/\\](?!/)|file:(?!\"\s)(?=\S)|local:///", re.I)
_PARENT = re.compile(r"(?<![\w.-])\.\.(?![\w.-])")
_URL = re.compile(r"(?<![a-zA-Z])[a-zA-Z][a-zA-Z0-9+.-]*://[^\s]+")
# Keep the outer path intact (including & and ;). In the query, stop each
# nested URL at the next field so a separate local value stays visible.
_URL_FIELDS = re.compile(r"(^[^?#]+|[&;])")
# A slash following punctuation inside a remote path is still a separator.
# Keep it a non-word boundary so traversal and credentials remain visible.
_REMOTE_PATH = re.compile(r"(?<![a-zA-Z])([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s?#]+)(/[^\s?#]*)")
_AUTH = re.compile(
    r"://[^/\s?#]*@|[?&;#](?:[^=&\s]*(?:token|signature|credential|secret|password|"
    r"(?:api|access|auth|secret|account)[_-]?key(?:[_-]?id)?)|sig|key|auth|authorization|policy|key-pair-id)=",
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

    @staticmethod
    def _unsafe_field(name: str, value: Any = None) -> bool:
        words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
        field = re.sub("[^a-z0-9]", "", name.lower())
        return bool(
            (_SECRET.search(field) and not _TOKENIZER.fullmatch(field))
            or (_EVENT.match(name) and not isinstance(value, bool))
            or _EXECUTION.search(words)
            or _HOOK.fullmatch(field)
            or (field == "entrypoints" and not (name == "entry_points" and isinstance(value, list)))
        )

    @classmethod
    def _scan_url(cls, match: re.Match[str]) -> str:
        """Mark remote separators before decoding can introduce whitespace."""
        raw = match[0]
        marked = "".join(
            _REMOTE_PATH.sub(lambda m: m[1] + m[2].replace("/", "|"), field)
            for field in _URL_FIELDS.split(raw)
        )
        if _AUTH.search(unquote(raw, errors="strict")):
            raise ProjectError("unsafe_lock")
        if "%" in marked and cls._unsafe_text(_SPACE.sub(" ", unquote(marked, errors="strict"))):
            raise ProjectError("unsafe_lock")
        return marked

    @classmethod
    def _unsafe_text(cls, value: str) -> bool:
        # Fold delimiters only on the scanning view. Keep the original evidence.
        text = _SCIENTIFIC_SLASH.sub(r"\1 ", value)
        text = "".join(
            '"' if unicodedata.category(char) in {"Pi", "Pf", "Ps", "Pe"} else char
            for char in _ENERGY_UNIT.sub("(unit)", text)
        )
        text = _MARKUP.sub('"', text)
        for start in _BOUNDARY.finditer(text):
            if _PATH.match(text, start.start()):
                return True
            option = _ARGUMENT.match(text, start.start())
            if option and (not option[1] or cls._unsafe_field(option[1])):
                return True
        if (
            _PARENT.search(text)
            or re.search(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----", text)
            or "\0" in text
        ):
            return True
        return any(
            cls._unsafe_field(match[1])
            for pattern, source in ((_ASSIGNMENT, text), (_SHELL_EXPANSION, value))
            for match in pattern.finditer(source)
        )

    @classmethod
    def check(cls, value: Any, *, safety: bool = True) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ProjectError("invalid_lock")
                cls.check(key, safety=safety)
                if safety and cls._unsafe_field(key, item):
                    raise ProjectError("unsafe_lock")
                cls.check(item, safety=safety)
        elif isinstance(value, list):
            for item in value:
                cls.check(item, safety=safety)
        elif isinstance(value, str):
            value.encode("utf-8")
            if not safety:
                return
            # Percentages in ordinary scientific prose are not URL escapes.
            scan = _URL.sub(cls._scan_url, _SPACE.sub(" ", value))
            if cls._unsafe_text(scan):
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
            paths = {}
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
                if any(_BAD_NAME.search(part) for part in prefix.split("/")):
                    raise ProjectError("unsafe_lock")
                for file in manifest["artifacts"]:
                    file.setdefault("digest", None)
                    # Registry admission restricts roles to segments that the
                    # shared cache preserves verbatim. No lossy alias is valid.
                    key = prefix + "/" + file["role"]
                    normalized = unicodedata.normalize("NFC", key).upper().lower()
                    if normalized in paths:
                        code = "invalid_lock" if paths[normalized] == key else "unsafe_lock"
                        raise ProjectError(code)
                    paths[normalized] = key
                    if any(
                        _BAD_NAME.search(unquote(name, errors="strict"))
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
    def project(
        entry: dict[str, Any], pin: str | None = None, *, safety: bool = True
    ) -> dict[str, Any]:
        """Admit and detach lookup evidence before projecting unavailable digests."""
        try:
            LockJson.check(entry, safety=safety)
            admitted = Registry.from_document({"entries": [entry]})
            detached = admitted.evidence(pin if pin is not None else entry["coordinate"])
        except ProjectError:
            raise
        except (SnapshotError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            raise ProjectError("invalid_lock") from exc
        if detached is None:
            raise ProjectError("invalid_lock")
        for file in detached["artifacts"]:
            if file["digest"] is None:
                del file["digest"]
        return detached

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
            evidence[pin] = cls.project(entry, pin, safety=False)
            return [a["role"] for a in evidence[pin]["artifacts"]]

        selections = intent.resolve(roles).selections
        return cls(
            {
                "schema_version": 1,
                "registry": {"schema": Registry.schema_id(), "source_revision": revision},
                "artifacts": [
                    {
                        "coordinate": pin,
                        "selected_roles": names,
                        "manifest": evidence[pin],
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
