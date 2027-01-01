"""Project domain tests with injected role metadata."""

import pytest

from molhub.project.manifest import ProjectError, ProjectManifest


class TestProjectManifest:
    def test_draft_views_are_detached(self):
        draft = ProjectManifest().add("qm9@v2", ["main"]).add("qm9@v3")
        view = draft.selections
        view["dataset:molcrafts/qm9@v2"].append("other")
        view.clear()
        assert draft.selections == {
            "dataset:molcrafts/qm9@v2": ["main"],
            "dataset:molcrafts/qm9@v3": None,
        }

    def test_resolution_freezes_roles(self):
        draft = ProjectManifest().add("qm9@v2")
        with pytest.raises(ProjectError, match="invalid_project"):
            draft.to_toml()
        resolved = draft.resolve(lambda _: ["main"])
        edited = ProjectManifest.parse(resolved.to_toml()).add("qm9@v2", ["main"])
        assert edited.resolve(lambda _: ["main", "later"]).entries == [
            {"coordinate": "dataset:molcrafts/qm9@v2", "roles": ["main"]}
        ]

    def test_only_resolve_distinct_retained_entries(self):
        seen = []

        def lookup(pin):
            seen.append(pin)
            return ["main"]

        draft = ProjectManifest().add("qm9@v1").add("qm9@v2").add("qm9@v2", ["main"])
        draft.remove("qm9@v1").resolve(lookup)
        assert seen == ["dataset:molcrafts/qm9@v2"]

    @pytest.mark.parametrize("value", ["'''main'''", '"\\uD800"', "1", "''", '"bad\\q"'])
    def test_invalid_role_syntax(self, value):
        with pytest.raises(ProjectError, match="invalid_project"):
            ProjectManifest.parse(
                f"schema_version=1\n[[artifacts]]\ncoordinate='dataset:lab/a@1'\nroles=[{value}]"
            )

    def test_escapes_and_crlf(self):
        doc = ProjectManifest.parse(
            "schema_version=1\r\n[[artifacts]]\r\ncoordinate='dataset:lab/a@1'\r\n"
            "roles=[\"\\U0001F600#\\n\\u007F\", 'x\\y'] # done"
        )
        result = doc.resolve(lambda _: ["😀#\n\x7f", "x\\y"])
        assert result.to_toml().endswith('roles = ["x\\\\y", "😀#\\n\\u007f"]\n')

    def test_reject_invalid_registry_role(self):
        with pytest.raises(ProjectError, match="invalid_project"):
            ProjectManifest().add("qm9@v2").resolve(lambda _: [""])

    @pytest.mark.parametrize(
        "declared", ["main", 2, False, [], [2], [[]], ["main", "main"], ["\ud800"]]
    )
    def test_invalid_lookup_result(self, declared):
        with pytest.raises(ProjectError) as caught:
            ProjectManifest().add("qm9@v2").resolve(lambda _: declared)
        assert caught.value.code == "invalid_project"

    def test_role_views_and_generators_round_trip(self):
        names = {"main": 1, "exclude": 2}
        resolved = ProjectManifest().add("qm9@v2").resolve(lambda _: names.keys())
        assert resolved.entries == [
            {"coordinate": "dataset:molcrafts/qm9@v2", "roles": ["exclude", "main"]}
        ]
        assert ProjectManifest.parse(resolved.to_toml()).resolve(lambda _: iter(names)) == resolved

    def test_invalid_edit_role(self):
        with pytest.raises(ProjectError, match="invalid_project"):
            ProjectManifest().add("qm9@v2", ["\ud800"])
