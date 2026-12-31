"""Citation projections own their text and preserve non-ASCII DOI distinctions."""

import json
from types import SimpleNamespace

import pytest

from molhub.project.citation import ProjectCitation
from molhub.project.manifest import ProjectError


class TestProjectCitation:
    def test_detached_ascii_grouping(self):
        pins = [
            dict(
                coordinate=f"dataset:lab/a@{i}",
                manifest=dict(
                    title="水\u2028line", kind="dataset", version=str(i), doi="10.1234/" + suffix
                ),
            )
            for i, suffix in enumerate(["É", "é", "É"])
        ]
        lock = SimpleNamespace(
            document=dict(registry=dict(source_revision=None), artifacts=pins[::-1])
        )
        citation = ProjectCitation(lock)
        pins[0]["manifest"]["title"] = "changed"
        records = json.loads(citation.render("csl-json"))
        assert [row["DOI"] for row in records] == ["10.1234/É", "10.1234/é"]
        assert records[0]["title"] == "水 line"
        assert "dataset:lab/a@2" in records[0]["note"]
        assert "dataset:lab/a@1" not in records[0]["note"]

    def test_missing(self):
        with pytest.raises(ProjectError, match="^missing_lock$"):
            ProjectCitation(None)
