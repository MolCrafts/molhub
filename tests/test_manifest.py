"""Tests for manifest parsing."""

from __future__ import annotations

import pickle
import textwrap

import pytest
import yaml

from molhub.manifest import Artifact, InvalidManifest, Manifest, TargetDeclaration

from .conftest import MAIN_MD5, manifest_yaml


class TestManifestYaml:
    @pytest.mark.parametrize(
        ("original", "duplicate"),
        [
            ("title:", "<<: {}\n<<: {}\ntitle:"),
            ("title:", "title: first\ntitle:"),
            ("- role: main", '- "r\\u006fle": other\n    role: main'),
            ("  atom_level: []", "  atom_level: [x]\n  atom_level: []"),
        ],
    )
    def test_duplicate_mapping_keys(self, original, duplicate):
        with pytest.raises(InvalidManifest, match="duplicate key"):
            Manifest.from_yaml(manifest_yaml().replace(original, duplicate))

    def test_artifact_can_override_inherited_fields(self):
        text = manifest_yaml(with_side=False).replace("- role: main", "- &base\n    role: main")
        text = text.replace(
            "targets:", "  - <<: *base\n    role: copy\n    filename: other.tar.bz2\ntargets:"
        )
        manifest = Manifest.from_yaml(text)
        original = manifest.artifact("main")
        copy = manifest.artifact("copy")
        assert original.filename == "qm9.tar.bz2"
        assert copy.filename == "other.tar.bz2"
        assert copy.format == original.format == "tar-bz2"
        assert copy.locators == original.locators
        assert copy.size == original.size == 19

    def test_merge_sequence_prefers_earlier_sources_and_explicit_keys(self):
        text = (
            manifest_yaml()
            .replace(
                "- role: main",
                "- role: main\n    <<: [{role: first, format: csv}, {role: second, format: txt}]",
            )
            .replace("    format: tar-bz2\n", "")
        )
        assert Manifest.from_yaml(text).artifact("main").format == "csv"

    @pytest.mark.parametrize(
        "source",
        [
            "{role: first, role: second}",
            r'[{role: first, "r\u006fle": second}, {}]',
            "{<<: {}, <<: {}}",
            "{<<: {}, !!merge other: {}}",
        ],
    )
    def test_duplicate_keys_in_merge_only_source(self, source):
        text = manifest_yaml().replace("- role: main", f"- <<: {source}\n    role: main")
        with pytest.raises(InvalidManifest, match="duplicate key"):
            Manifest.from_yaml(text)

    def test_nonstring_key_in_merge_source(self):
        text = manifest_yaml().replace("- role: main", "- <<: {1: bad}\n    role: main")
        with pytest.raises(InvalidManifest, match="keys must be strings"):
            Manifest.from_yaml(text)

    def test_plain_core_scalars_are_text(self):
        text = manifest_yaml().replace('"v2"', "2025-02-29")
        label = "1" + ":01" * 210 + ".0"
        manifest = Manifest.from_yaml(text.replace("title:", f"title: {label} #"))
        assert manifest.coordinate.version == "2025-02-29"
        assert manifest.title == label

    def test_quoted_date_and_independent_artifact_keys(self):
        manifest = Manifest.from_yaml(manifest_yaml(version="2025-02-29"))
        assert manifest.coordinate.version == "2025-02-29"
        assert set(manifest.artifacts) == {"main", "exclude"}

    @pytest.mark.parametrize(
        "scalar",
        [
            "!!timestamp 2025-02-29",
            "!!float 1" + ":01" * 210 + ".0",
            "!!timestamp bad",
            "!!bool bad",
            '!!int ""',
        ],
    )
    def test_construction_failures(self, scalar):
        with pytest.raises(InvalidManifest, match="bad.yaml is not valid YAML"):
            Manifest.from_yaml(manifest_yaml().replace('"v2"', scalar), where="bad.yaml")


class TestManifestFields:
    @pytest.fixture
    def manifest(self):
        return Manifest.from_yaml(manifest_yaml())

    def test_coordinate(self, manifest):
        assert manifest.coordinate.canonical == "dataset:molcrafts/qm9@v2"

    def test_descriptive_fields(self, manifest):
        assert manifest.title.startswith("QM9")
        assert manifest.license == "CC0-1.0"
        assert manifest.doi == "10.1038/sdata.2014.22"

    def test_targets(self, manifest):
        assert manifest.targets.graph_level == ("U0", "gap", "homo")
        assert manifest.targets.atom_level == ()

    def test_artifacts_are_keyed_by_role(self, manifest):
        assert set(manifest.artifacts) == {"main", "exclude"}

    def test_digest_is_the_platforms_published_value(self, manifest):
        digest = manifest.artifact("main").digest
        assert digest.algorithm == "md5"
        assert digest.hexdigest == MAIN_MD5

    def test_locators_keep_their_order(self, manifest):
        assert [str(loc) for loc in manifest.artifact("main").locators] == [
            "fake://main",
            "fake://main-backup",
        ]

    def test_size_is_optional(self, manifest):
        assert manifest.artifact("exclude").size is None

    def test_format_metadata_is_explicit(self, manifest):
        artifact = manifest.artifact("main")
        assert artifact.format == "tar-bz2"
        assert artifact.media_type == "application/x-bzip2"

    def test_format_metadata_is_optional(self, manifest):
        artifact = manifest.artifact("exclude")
        assert artifact.format is None
        assert artifact.media_type is None

    def test_comments_do_not_reach_the_parsed_result(self, manifest):
        """Manifests are reviewed by people; explaining a mirror must be free."""
        without_comments = "\n".join(
            line for line in manifest_yaml().splitlines() if not line.strip().startswith("#")
        )
        assert Manifest.from_yaml(without_comments) == manifest

    def test_unknown_role_names_the_alternatives(self, manifest):
        with pytest.raises(KeyError, match="exclude"):
            manifest.artifact("nope")


class TestArtifact:
    @pytest.mark.parametrize(
        ("locator", "size"),
        [
            ("fake://a", None),
            ("fake://a", True),
            ("hf://ns/repo@main/X", 1),
            ("figshare://123/file", 1),
            ("fake:// ", 1),
        ],
    )
    def test_direct_construction(self, locator, size):
        from molhub.sources import Locator

        with pytest.raises(InvalidManifest):
            Artifact("main", "file", (Locator.parse(locator),), size=size)


class TestArtifactCrossCheck:
    """An artifact must record at least one thing to check a transfer against.

    Neither field is required on its own: a platform may publish no checksum,
    and molhub never computes one of its own. But an artifact carrying neither
    leaves a completed download with nothing at all to be compared to. A
    ``size`` comes from a HEAD request's content-length, so requiring one of
    the two never forces the registry to haul an artifact in order to list it.
    """

    def _artifact(self, **extra) -> Artifact:
        entry = {"role": "main", "filename": "qm9.tar.bz2", "locators": ["fake://main"]}
        return Artifact.from_mapping({**entry, **extra}, where="manifest")

    @pytest.mark.parametrize("role", [2, True, ["main"], "\ud800"])
    def test_invalid_role(self, role):
        with pytest.raises(InvalidManifest, match="role"):
            self._artifact(role=role, size=1)

    @pytest.mark.parametrize("size", ["6 KB", "6", True, 1.5, None])
    def test_invalid_size(self, size):
        with pytest.raises(InvalidManifest, match="size"):
            self._artifact(size=size, digest=f"md5:{MAIN_MD5}")

    def test_a_digest_alone_is_enough(self):
        artifact = self._artifact(digest=f"md5:{MAIN_MD5}")
        assert artifact.digest.hexdigest == MAIN_MD5
        assert artifact.size is None

    def test_a_size_alone_is_enough(self):
        """Platforms publishing no checksum stay describable; molhub does not
        invent one, and a HEAD request answers for size without downloading."""
        artifact = self._artifact(size=19)
        assert artifact.digest is None
        assert artifact.size == 19

    def test_both_together_are_accepted(self):
        artifact = self._artifact(digest=f"md5:{MAIN_MD5}", size=19)
        assert artifact.digest.hexdigest == MAIN_MD5
        assert artifact.size == 19

    def test_integral_float_is_normalized_to_int(self):
        size = self._artifact(size=4096.0).size
        assert type(size) is int
        assert size == 4096

    @pytest.mark.parametrize("size", [True, "4", 4.9, None, float("inf"), float("nan"), 2**53])
    def test_bad_size_is_not_coerced_or_ignored(self, size):
        with pytest.raises(InvalidManifest, match="size"):
            self._artifact(size=size, digest=f"md5:{MAIN_MD5}")

    @pytest.mark.parametrize("digest", ["", None, False, f"MD5:{MAIN_MD5}"])
    def test_invalid_digest_is_not_omission(self, digest):
        with pytest.raises(InvalidManifest, match="digest"):
            self._artifact(size=19, digest=digest)

    def test_a_zero_size_is_refused(self):
        """`size: 0` would satisfy the cross-check rule while checking nothing.

        This repo's own history is a 202 response with an empty body cached as
        a valid exclusion list. Since a size may be the only cross-check an
        artifact carries, `size: 0` would let that exact empty download verify
        as correct — the wire failure reintroduced through the registry.
        """
        with pytest.raises(InvalidManifest) as error:
            self._artifact(size=0)
        assert "failed transfer" in str(error.value)

    def test_a_zero_size_is_refused_even_alongside_a_digest(self):
        """The digest does not launder it: a declared size must still be real."""
        with pytest.raises(InvalidManifest):
            self._artifact(digest=f"md5:{MAIN_MD5}", size=0)

    def test_a_negative_size_is_refused(self):
        with pytest.raises(InvalidManifest):
            self._artifact(size=-1)

    def test_neither_is_refused(self):
        with pytest.raises(InvalidManifest, match="neither a digest nor a size"):
            self._artifact()

    def test_display_label_is_not_a_format_identifier(self):
        with pytest.raises(InvalidManifest, match="stable lowercase identifier"):
            self._artifact(size=19, format="Extended XYZ")

    def test_media_type_has_no_response_parameters(self):
        with pytest.raises(InvalidManifest, match="without response parameters"):
            self._artifact(size=19, media_type="text/csv; charset=utf-8")

    def test_the_refusal_names_the_artifact_and_the_way_out(self):
        """The message is the deliverable a contributor actually reads."""
        with pytest.raises(InvalidManifest) as caught:
            self._artifact()
        message = str(caught.value)
        assert "'main'" in message
        assert "HEAD" in message

    def test_a_manifest_carrying_such_an_artifact_is_refused(self):
        bad = textwrap.dedent("""

            kind: dataset
            namespace: molcrafts
            name: qm9
            version: v2
            title: QM9
            artifacts:
              - role: main
                filename: qm9.tar.bz2
                locators: [fake://main]
        """)
        with pytest.raises(InvalidManifest, match="neither a digest nor a size"):
            Manifest.from_yaml(bad)


class TestTargetDeclaration:
    @pytest.mark.parametrize("data", [None, [], {"graph_level": "gap"}, {"atom_level": [1]}])
    def test_rejects_invalid_targets(self, data):
        with pytest.raises(InvalidManifest, match="targets"):
            TargetDeclaration.from_mapping(data)

    def test_absent_levels_are_empty(self):
        assert TargetDeclaration.from_mapping({"atom_level": ["x"]}) == TargetDeclaration(
            graph_level=(), atom_level=("x",)
        )


class TestManifestRejection:
    @pytest.mark.parametrize("field", ["version", "namespace", "name"])
    def test_coordinate_fields_must_be_single_line(self, field):
        data = yaml.safe_load(manifest_yaml())
        data[field] += "\n"
        with pytest.raises(InvalidManifest, match="coordinate"):
            Manifest.from_mapping(data)

    def test_empty_optional_text_and_absent_targets(self):
        data = yaml.safe_load(manifest_yaml())
        data.update(license="", description="")
        del data["targets"]
        manifest = Manifest.from_mapping(data)
        assert manifest.description == manifest.license == ""
        assert manifest.targets == TargetDeclaration()

    def test_nested_error_names_source(self):
        data = yaml.safe_load(manifest_yaml())
        data["targets"]["graph_level"] = ["gap", 42]
        with pytest.raises(InvalidManifest, match="example.yaml.*targets.*graph_level"):
            Manifest.from_mapping(data, where="example.yaml")

    def test_invalid_locator_becomes_manifest_error(self):
        data = yaml.safe_load(manifest_yaml())
        data["artifacts"][0]["locators"] = ["fake:// "]
        with pytest.raises(InvalidManifest, match="locator"):
            Manifest.from_mapping(data)

    def test_malformed_digest_is_refused(self):
        bad = manifest_yaml().replace(f'"md5:{MAIN_MD5}"', '"not-a-digest"')
        with pytest.raises(InvalidManifest, match="digest"):
            Manifest.from_yaml(bad)

    def test_error_says_which_artifact_is_at_fault(self):
        bad = manifest_yaml().replace(f'"md5:{MAIN_MD5}"', '"md5:zz"', 1)
        with pytest.raises(InvalidManifest, match="'main'"):
            Manifest.from_yaml(bad)

    @pytest.mark.parametrize("field", ["kind", "namespace", "name", "version", "title"])
    def test_missing_required_field(self, field):
        lines = [ln for ln in manifest_yaml().splitlines() if not ln.startswith(f"{field}:")]
        with pytest.raises(InvalidManifest, match=field):
            Manifest.from_yaml("\n".join(lines))

    def test_no_artifacts(self):
        bad = manifest_yaml().split("artifacts:")[0] + "artifacts: []\n"
        with pytest.raises(InvalidManifest, match="artifacts"):
            Manifest.from_yaml(bad)

    def test_artifact_without_locators(self):
        bad = manifest_yaml().replace("    locators:\n", "    locators: []\n", 1)
        bad = bad.replace("      - fake://main          # preferred mirror\n", "")
        bad = bad.replace("      - fake://main-backup\n", "")
        with pytest.raises(InvalidManifest, match="locators"):
            Manifest.from_yaml(bad)

    def test_duplicate_roles(self):
        doubled = manifest_yaml().replace("  - role: exclude", "  - role: main", 1)
        with pytest.raises(InvalidManifest, match="twice"):
            Manifest.from_yaml(doubled)

    def test_broken_yaml(self):
        with pytest.raises(InvalidManifest, match="not valid YAML"):
            Manifest.from_yaml("artifacts: [unclosed\n")

    def test_non_mapping_document(self):
        with pytest.raises(InvalidManifest, match="mapping"):
            Manifest.from_yaml("- just\n- a\n- list\n")

    def test_error_carries_the_file_path(self, tmp_path):
        path = tmp_path / "broken.yaml"
        path.write_text("kind: dataset\n")
        with pytest.raises(InvalidManifest, match="broken.yaml"):
            Manifest.from_path(path)


class TestManifestSearchMatching:
    @pytest.fixture
    def manifest(self):
        return Manifest.from_yaml(manifest_yaml())

    @pytest.mark.parametrize(
        "query", ["qm9", "  QM9 ", "molecules", "U0", "molcrafts", "sdata", "QM9", "CC0-1.0"]
    )
    def test_matches_across_the_searchable_fields(self, manifest, query):
        assert manifest.matches(query)

    def test_does_not_match_unrelated_text(self, manifest):
        assert not manifest.matches("revmd17")


class TestManifestProfiles:
    def test_yaml_and_direct_relationships(self):
        from dataclasses import replace

        from molhub.profiles import ModelProfile

        text = (
            manifest_yaml(kind="model")
            + """
profile:
  kind: model
  framework: torch
  format: pt
  task: energy
  elements: []
  inputs: [{name: xyz, type: tensor}]
  outputs: [{name: energy, type: scalar}]
  hyperparameters: {rate: 1e-3, enabled: false, label: "001", mode: on, answer: yes}
  training_datasets: []
  checkpoint_roles: [main]
  evaluations: []
"""
        )
        manifest = Manifest.from_yaml(text)
        assert isinstance(manifest.profile, ModelProfile)
        assert manifest.profile.hyperparameters == {
            "rate": 0.001,
            "enabled": False,
            "label": "001",
            "mode": "on",
            "answer": "yes",
        }
        assert manifest.profile.hyperparameters["enabled"] is False
        with pytest.raises(InvalidManifest, match="checkpoint_roles"):
            replace(manifest, artifacts={})
        main = manifest.artifact("main")
        with pytest.raises(InvalidManifest, match="disagrees"):
            replace(manifest, artifacts={"main": replace(main, role="last")})
        for role in (1, True, ""):
            with pytest.raises(InvalidManifest, match="role"):
                replace(main, role=role)
        with pytest.raises(InvalidManifest, match="role"):
            Manifest.from_yaml(text.replace("role: main", "role: 1").replace("[main]", '["1"]'))
        original = {"main": main}
        detached = replace(manifest, artifacts=original)
        original.clear()
        restored = pickle.loads(pickle.dumps(detached))
        assert restored == detached
        assert restored.artifacts is not detached.artifacts
        assert restored.profile.checkpoint_roles == ("main",)
        assert restored.artifact(restored.profile.checkpoint_roles[0]) == main
        with pytest.raises(TypeError):
            restored.artifacts["main"] = replace(main, role="other")
        assert detached.to_entry()["artifacts"][0]["role"] == "main"
        with pytest.raises(TypeError):
            detached.artifacts["main"] = replace(main, role="other")
        with pytest.raises(InvalidManifest, match="profile.kind"):
            replace(manifest, coordinate=replace(manifest.coordinate, kind="dataset"))
        with pytest.raises(InvalidManifest, match="hyperparameters"):
            Manifest.from_yaml(text.replace("1e-3", ".inf"))

    @pytest.mark.parametrize("value", ["!!bool 0", "!!int nope", "!!float invalid", "!!null 1"])
    def test_explicit_tag_error_is_a_manifest_diagnostic(self, value):
        with pytest.raises(InvalidManifest, match="not valid YAML"):
            Manifest.from_yaml(manifest_yaml() + f"extra: {value}\n")


@pytest.mark.parametrize(
    "locator",
    [
        "hf://team/qm9@main/file",
        "figshare://12/file",
        "https://github.com/team/qm9/blob/master/file",
    ],
)
def test_authored_locator_requires_a_pin(locator):
    with pytest.raises(InvalidManifest, match="Pin"):
        Manifest.from_yaml(manifest_yaml().replace("fake://main", locator))


class TestAuthoredTypes:
    @pytest.mark.parametrize(
        "key", ["kind", "namespace", "name", "version", "title", "description", "license", "doi"]
    )
    def test_non_string_metadata(self, key):
        data = dict(
            kind="dataset",
            namespace="lab",
            name="gas",
            version="1",
            title="A",
            artifacts=[dict(role="main", filename="a", size=12, locators=["fake://a"])],
        )
        data[key] = False
        with pytest.raises(InvalidManifest, match=key):
            Manifest.from_mapping(data)

    @pytest.mark.parametrize("key", ["filename", "role", "format", "media_type", "digest"])
    def test_non_string_artifact_fields(self, key):
        data = dict(role="main", filename="a", size=12, locators=["fake://a"])
        data[key] = 0
        with pytest.raises(InvalidManifest, match=key):
            Artifact.from_mapping(data, where="test")

    @pytest.mark.parametrize("size", [True, "12", 1.2])
    def test_size_must_be_integral_number(self, size):
        data = dict(role="main", filename="a", size=size, locators=["fake://a"])
        with pytest.raises(InvalidManifest, match="size"):
            Artifact.from_mapping(data, where="test")

    def test_aggregate_conversion_omits_only_absent_evidence(self):
        entry = {
            "coordinate": "dataset:lab/gas@v1",
            "description": None,
            "license": "",
            "doi": None,
            "artifacts": [
                {"role": "main", "size": 12, "digest": None, "format": None, "media_type": None}
            ],
        }
        assert Manifest.authored_fields(entry) == {
            "license": "",
            "artifacts": [{"role": "main", "size": 12}],
        }
        assert "digest" in entry["artifacts"][0]

    @pytest.mark.parametrize(
        "targets", [False, [], {"atom_level": "NO"}, {"graph_level": [False]}, {"atom_level": None}]
    )
    def test_targets_must_be_arrays_of_strings(self, targets):
        with pytest.raises(InvalidManifest, match="targets"):
            TargetDeclaration.from_mapping(targets)
