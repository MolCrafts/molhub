"""Offline citation export from admitted project evidence."""

import re
from dataclasses import dataclass
from string import ascii_lowercase, ascii_uppercase

from molhub.project.manifest import ProjectError
from molhub.project_lock import LockJson, ProjectLock

_ASCII_FOLD = str.maketrans(ascii_uppercase, ascii_lowercase)
_TEX = str.maketrans(
    {
        **{char: "\\" + char for char in "#$%&_"},
        # BibTeX counts braces even when preceded by a backslash.
        "{": r"\textbraceleft{}",
        "}": r"\textbraceright{}",
        "\\": r"\textbackslash{}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
)


@dataclass(frozen=True)
class _Record:
    id: str
    type: str
    title: str
    version: str
    note: str
    link: str
    locator: str

    def fields(self):
        return (
            ("Title", self.title),
            ("Version", self.version),
            (self.link, self.locator),
            ("Note", self.note),
        )

    def plain(self) -> str:
        return "\n".join(f"{key}: {value}" for key, value in self.fields())

    def bibtex(self) -> str:
        fields = ",\n".join(
            f"  {key.lower()} = {{{value.translate(_TEX)}}}" for key, value in self.fields()
        )
        return f"@misc{{{self.id},\n{fields}\n}}"

    def csl(self) -> dict[str, str]:
        return {
            "id": self.id,
            "type": self.type,
            "title": self.title,
            "version": self.version,
            "note": self.note,
            self.link: self.locator,
        }


@dataclass(frozen=True, init=False)
class ProjectCitation:
    """Group a validated lock by published DOI, retaining every pin."""

    _records: tuple[_Record, ...]

    def __init__(self, lock: ProjectLock | None):
        if lock is None:
            raise ProjectError("missing_lock")
        document = lock.document
        revision = document["registry"]["source_revision"] or "unavailable"
        groups = {}
        for row in sorted(document["artifacts"], key=lambda row: row["coordinate"]):
            manifest = row["manifest"]
            doi = manifest["doi"]
            key = doi.translate(_ASCII_FOLD) if doi is not None else row["coordinate"]
            title = re.sub(r"\r\n|[\r\n\v\f\x85\u2028\u2029]", " ", manifest["title"])
            groups.setdefault(key, []).append((row, title))

        records = []
        for index, group in enumerate(groups.values(), 1):
            first, title = group[0]
            manifest = first["manifest"]
            notes = [
                f"{text} ({row['coordinate']}, version {row['manifest']['version']})"
                for row, text in group
            ]
            notes.append(f"Source revision: {revision}")
            doi = manifest["doi"]
            locator = doi
            if doi is None:
                # Admission guarantees sorted selected roles and nonempty locator lists.
                role = first["selected_roles"][0]
                locator = next(
                    file["locators"][0] for file in manifest["artifacts"] if file["role"] == role
                )
                notes.append("Access via declared upstream locator")
            records.append(
                _Record(
                    f"molhub{index}",
                    "dataset" if manifest["kind"] == "dataset" else "software",
                    title,
                    manifest["version"],
                    " | ".join(notes),
                    "URL" if doi is None else "DOI",
                    locator,
                )
            )
        object.__setattr__(self, "_records", tuple(records))

    def render(self, format: str = "plain") -> str:
        """Return plain, bibtex or csl-json text with a final LF."""
        if format == "csl-json":
            return LockJson.render([record.csl() for record in self._records]) + "\n"
        if format == "plain":
            return "\n\n".join(record.plain() for record in self._records) + "\n"
        if format == "bibtex":
            return "\n\n".join(record.bibtex() for record in self._records) + "\n"
        raise ProjectError("invalid_format")
