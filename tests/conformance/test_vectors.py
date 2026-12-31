"""Run the language-neutral MolHub contract against the Python client."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from molhub.comparison import FamilyMismatch
from molhub.coordinate import Coordinate, InvalidCoordinate
from molhub.manifest import InvalidManifest, Manifest
from molhub.project import ProjectError, ProjectManifest
from molhub.registry import Registry, UnknownArtifact
from molhub.sources import (
    AllLocatorsFailed,
    BadStatus,
    BlobStore,
    Digest,
    Drivers,
    Fetcher,
    InvalidDigest,
    Locator,
    RemoteFile,
)

VECTOR_ROOT = Path(__file__).parents[2] / "spec" / "conformance" / "vectors"


def _document(name: str) -> dict[str, Any]:
    return yaml.safe_load((VECTOR_ROOT / name).read_text(encoding="utf-8"))


def _cases(name: str) -> list[pytest.param]:
    cases = _document(name)["cases"]
    return [pytest.param(case, id=f"{name}:{case['name']}") for case in cases]


@pytest.mark.parametrize("case", _cases("coordinate.yaml"))
def test_coordinate_vectors(case: dict[str, Any]) -> None:
    expected = case["expect"]
    if expected.get("error"):
        assert expected["error"] == "invalid_coordinate"
        with pytest.raises(InvalidCoordinate):
            Coordinate.parse(case["input"])
        return

    coordinate = Coordinate.parse(case["input"])
    assert {
        "kind": coordinate.kind,
        "namespace": coordinate.namespace,
        "name": coordinate.name,
        "version": coordinate.version,
        "canonical": coordinate.canonical,
        "manifest_path": coordinate.relative_path(),
        "cache_path": coordinate.cache_path(),
    } == expected


@pytest.mark.parametrize("case", _cases("digest.yaml"))
def test_digest_vectors(case: dict[str, Any], tmp_path: Path) -> None:
    expected = case["expect"]
    if expected.get("error"):
        assert expected["error"] == "invalid_digest"
        with pytest.raises(InvalidDigest):
            Digest.parse(case["input"])
        return

    if "body_utf8" in case:
        sample = tmp_path / "sample"
        sample.write_bytes(case["body_utf8"].encode())
        actual = Digest.of_file(sample, algorithm=case["algorithm"])
    else:
        actual = Digest.parse(case["input"])
    assert str(actual) == expected["canonical"]


@pytest.mark.parametrize("case", _cases("cache_layout.yaml"))
def test_cache_layout_vectors(case: dict[str, Any], tmp_path: Path) -> None:
    relative = BlobStore(tmp_path).path_for(case["key"]).relative_to(tmp_path).as_posix()
    assert relative == case["expect_path"]


@pytest.mark.parametrize("case", _cases("manifest.yaml"))
def test_manifest_vectors(case: dict[str, Any]) -> None:
    expected = case["expect"]
    if expected.get("error"):
        with pytest.raises(InvalidManifest) as failure:
            Manifest.from_mapping(case["document"])
        assert failure.value.code == expected["error"]
        return
    manifest = Manifest.from_mapping(case["document"])
    assert manifest.coordinate.canonical == expected["coordinate"]
    assert Manifest.from_mapping(manifest.to_mapping()) == manifest
    for projection in (manifest.to_mapping(), manifest.to_entry()):
        assert ("profile" in projection) == ("profile" in expected)
        assert json.dumps(projection.get("profile"), sort_keys=True) == json.dumps(
            expected.get("profile"), sort_keys=True
        )


@pytest.mark.parametrize("case", _cases("authored.yaml"))
def test_authored_vectors(case: dict[str, Any]) -> None:
    try:
        manifest = Manifest.from_yaml(case["yaml"])
    except InvalidManifest:
        assert case["expect"] == {"error": "invalid_manifest"}
        return
    entry = manifest.to_entry()
    assert Manifest.from_mapping(manifest.to_mapping()).to_entry() == entry
    assert {
        "coordinate": entry["coordinate"],
        "targets": entry["targets"]["graph_level"],
        "artifacts": entry["artifacts"],
    } == case["expect"]


@pytest.mark.parametrize("case", _cases("registry.yaml"))
def test_registry_vectors(case: dict[str, Any]) -> None:
    if case["action"] == "reject":
        entries = _document("registry.yaml")["registry"]["entries"]
        model = next(entry for entry in entries if entry["kind"] == "model")
        with pytest.raises(InvalidManifest, match="profile") as failure:
            Manifest.from_mapping({**model, "profile": case["profile"]})
        assert failure.value.code == case["expect"]["error"]
        return
    registry = _registry("registry.yaml")
    if case["action"] == "resolve":
        manifest = registry.get(case["coordinate"])
        assert manifest.coordinate.canonical == case["expect"]["coordinate"]
        assert json.dumps(manifest.to_entry().get("profile"), sort_keys=True) == json.dumps(
            case["expect"].get("profile"), sort_keys=True
        )
    else:
        assert case["action"] == "search"
        result = registry.search(kind=case.get("kind"), query=case.get("query"))
        coordinates = [manifest.coordinate.canonical for manifest in result]
        assert coordinates == case["expect"]["coordinates"]


def _registry(name: str) -> Registry:
    source = _document(name)
    manifests = {
        entry["coordinate"]: Manifest.from_mapping(Manifest.authored_fields(entry))
        for entry in source["registry"]["entries"]
    }
    return Registry(manifests)


@pytest.mark.parametrize("case", _cases("family_versions.yaml"))
def test_family_vectors(case: dict[str, Any]) -> None:
    registry = _registry("family_versions.yaml")
    actual: object
    try:
        match case["action"]:
            case "families":
                actual = [asdict(group) for group in registry.families()]
            case "family":
                group = registry.family(case["family"], case.get("head"))
                actual = asdict(group) if group else None
            case "versions":
                actual = list(registry.versions(case["family"]))
            case "compare":
                actual = asdict(registry.compare(case["left"], case["right"]))
            case "search":
                actual = [entry.coordinate.canonical for entry in registry.search()]
            case _:
                pytest.fail(case["action"])
    except (InvalidCoordinate, UnknownArtifact, FamilyMismatch) as error:
        actual = {"error": error.code}
    assert actual == case["expect"]


class _VectorSource:
    scheme = "mock"

    def __init__(self, responses: dict[str, dict[str, Any]]) -> None:
        self.responses = responses
        self.resolutions: list[str] = []
        self.transfers: list[str] = []

    def resolve(self, locator: Locator) -> list[RemoteFile]:
        self.resolutions.append(str(locator))
        size = self.responses[str(locator)].get("remote_size")
        return [RemoteFile(url=str(locator), filename=locator.path, size=size)]

    def fetch(self, remote: RemoteFile, dest: Path) -> Path:
        self.transfers.append(remote.url)
        response = self.responses[remote.url]
        if response["status"] != 200:
            raise BadStatus(f"{remote.url} returned HTTP {response['status']}.")
        dest.write_bytes(response["body_utf8"].encode())
        if response.get("interrupted"):
            raise OSError("interrupted stream")
        return dest


@pytest.mark.parametrize("case", _cases("fallback.yaml"))
def test_fallback_vectors(case: dict[str, Any], tmp_path: Path) -> None:
    source = _VectorSource(case["responses"])
    store = BlobStore(tmp_path)
    key = "dataset/molcrafts/example@v1/main"
    if cached := case.get("cached_body_utf8"):
        cached_path = store.path_for(key)
        cached_path.parent.mkdir(parents=True)
        cached_path.write_text(cached, encoding="utf-8")

    fetcher = Fetcher(drivers=Drivers.of(source), blobs=store)
    expected = case["expect"]
    if expected.get("error"):
        assert expected["error"] == "all_locators_failed"
        with pytest.raises(AllLocatorsFailed) as failure:
            fetcher.fetch(case["locators"], key, digest=case.get("digest"), size=case.get("size"))
        assert [url for url, _ in failure.value.reasons] == case["locators"]
    else:
        result = fetcher.fetch(
            case["locators"], key, digest=case.get("digest"), size=case.get("size")
        )
        assert result.relative_to(tmp_path).as_posix() == "files/dataset/molcrafts/example@v1/main"
        assert result.read_bytes() == expected["body_utf8"].encode()

    attempted = case["locators"][: expected["network_calls"]]
    assert source.resolutions == expected.get("resolutions", attempted)
    assert len(source.transfers) == expected["network_calls"]
    assert source.transfers == expected.get("transfers", attempted)
    assert not list((tmp_path / "tmp").rglob("*.part"))
    files = [path for path in (tmp_path / "files").rglob("*") if path.is_file()]
    assert len(files) == expected["files_written"]


def test_every_vector_case_is_collected(request: pytest.FixtureRequest) -> None:
    required = json.loads((VECTOR_ROOT.parent / "required-cases.json").read_text())
    expected = [
        f"{path.name}:{case['name']}"
        for path in VECTOR_ROOT.glob("*.yaml")
        for case in _document(path.name)["cases"]
    ]
    collected = [
        item.callspec.id
        for item in request.session.items
        if item.path == request.node.path and hasattr(item, "callspec")
    ]
    assert sorted(expected) == required
    assert sorted(collected) == sorted(expected)


def test_runner_rejects_an_intentionally_wrong_expectation() -> None:
    coordinate = Coordinate.parse("qm9@v2")
    with pytest.raises(AssertionError):
        assert coordinate.canonical == "dataset:molcrafts/qm9@wrong"


@pytest.mark.parametrize("case", _cases("project_intent.yaml"))
def test_project_intent_vectors(case: dict[str, Any]) -> None:
    roles = _document("project_intent.yaml")["roles"]
    expected = case["expect"]
    try:
        project = ProjectManifest.parse(case["input"])
        if "add" in case:
            project = project.add(case["add"], case.get("roles"))
        if "remove" in case:
            project = project.remove(case["remove"])
        resolved = project.resolve(roles.get)
    except ProjectError as error:
        assert error.code == expected.get("error")
        return
    assert resolved.entries == expected["entries"]
    assert resolved.to_toml() == expected["toml"]
    assert ProjectManifest.parse(resolved.to_toml()).resolve(roles.get) == resolved


def test_project_schema() -> None:
    schema = yaml.safe_load((VECTOR_ROOT.parents[1] / "project-intent.schema.yaml").read_text())
    validator = Draft202012Validator(schema)
    for case in _document("project_intent.yaml")["schema_cases"]:
        assert validator.is_valid(case["document"]) == case["valid"]
