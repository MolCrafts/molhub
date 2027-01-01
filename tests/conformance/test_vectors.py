"""Run the language-neutral MolHub contract against the Python client."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from molhub.comparison import FamilyMismatch
from molhub.coordinate import Coordinate, InvalidCoordinate
from molhub.manifest import InvalidManifest, Manifest
from molhub.project import ProjectError, ProjectLock, ProjectManifest
from molhub.project.citation import ProjectCitation
from molhub.project.file import AtomicFile
from molhub.project.status import ProjectStatus
from molhub.project.sync import SyncPlan
from molhub.registry import Registry, UnknownArtifact
from molhub.snapshot_errors import SnapshotError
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
    return [
        pytest.param({**case, "vector_file": name}, id=f"{name}:{case['name']}") for case in cases
    ]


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
        document = _document("registry.yaml")["registry"]
        model = next(entry for entry in document["entries"] if entry["kind"] == "model")
        model["profile"] = case["profile"]
        with pytest.raises(SnapshotError) as failure:
            Registry.from_document(document)
        assert failure.value.code == case["expect"]["error"]
        assert "profile" in str(failure.value)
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
    return Registry.from_document(source["registry"])


@pytest.mark.parametrize("case", _cases("family_versions.yaml") + _cases("discovery.yaml"))
def test_family_vectors(case: dict[str, Any]) -> None:
    registry = _registry(case["vector_file"])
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
                actual = [
                    entry.coordinate.canonical
                    for entry in registry.search(**case.get("filters", {}))
                ]
            case _:
                pytest.fail(case["action"])
    except (InvalidCoordinate, UnknownArtifact, FamilyMismatch) as error:
        actual = {"error": error.code}
    # Plain Python equality conflates true and 1.
    assert json.dumps(actual, sort_keys=True) == json.dumps(case["expect"], sort_keys=True)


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
        with pytest.raises(SnapshotError, match="offline_artifact"):
            fetcher.fetch(case["locators"], key, offline=True)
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


PINNED_COUNTS = {
    "authored.yaml": 31,
    "discovery.yaml": 41,
    "family_versions.yaml": 32,
    "coordinate.yaml": 6,
    "digest.yaml": 4,
    "cache_layout.yaml": 4,
    "manifest.yaml": 49,
    "registry.yaml": 10,
    "project_intent.yaml": 39,
    "project-cite.yaml": 12,
    "project-lock.yaml": 232,
    "project-sync.yaml": 5,
    "registry-snapshots.yaml": 25,
    "http-locators.yaml": 32,
    "fallback.yaml": 16,
}


def _check_coverage(file, corpus, registered):
    assert len(corpus) == PINNED_COUNTS[file]
    assert len(set(corpus)) == len(corpus)
    assert registered == corpus


def test_every_vector_case_is_collected(request) -> None:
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
    names = {path.name for path in VECTOR_ROOT.glob("*.yaml")}
    assert names == set(PINNED_COUNTS)
    registered = {}
    for item in request.session.items:
        if item.path != Path(__file__) or not hasattr(item, "callspec"):
            continue
        case = item.callspec.params.get("case")
        if case:
            registered.setdefault(case["vector_file"], []).append(case["name"])
    assert set(registered) == names
    for name in names:
        _check_coverage(name, [case["name"] for case in _document(name)["cases"]], registered[name])


def test_coverage_refuses_deleted_and_unregistered_cases():
    file = "coordinate.yaml"
    corpus = [case["name"] for case in _document(file)["cases"]]
    with pytest.raises(AssertionError):
        _check_coverage(file, corpus[1:], corpus[1:])
    with pytest.raises(AssertionError):
        _check_coverage(file, corpus, corpus[1:])


def test_runner_rejects_an_intentionally_wrong_expectation() -> None:
    coordinate = Coordinate.parse("qm9@v2")
    with pytest.raises(AssertionError):
        assert coordinate.canonical == "dataset:molcrafts/qm9@wrong"


@pytest.mark.parametrize("case", _cases("registry-snapshots.yaml"))
def test_snapshot_vectors(case):
    document = _document("registry.yaml")["registry"]
    entries = document["entries"]
    artifacts = entries[0]["artifacts"]
    match case["name"]:
        case "baseline":
            assert [m.coordinate.canonical for m in Registry.from_document(document)] == list(
                _document("registry-snapshots.yaml")["roles"]
            )[:2]
            return
        case "inconsistent":
            entries[0]["version"] = "3"
        case "unordered":
            entries.reverse()
        case "duplicate":
            entries.append(entries[0])
        case "duplicate_role":
            artifacts.append(artifacts[0])
        case "unordered_roles":
            artifacts.append(dict(artifacts[0], role="a"))
        case "unsafe_role":
            artifacts[0]["role"] = "../escape"
        case "bad_locator":
            artifacts[0]["locators"] = ["mock:// "]
        case "bad_digest":
            artifacts[0]["digest"] = "md5:1"
        case "extra_field":
            document["unknown"] = True
        case _:
            if not ("entry" in case or "artifact" in case):
                pytest.fail(str(case))
            entries[0].update(case.get("entry", {}))
            artifacts[0].update(case.get("artifact", {}))
            if "error" not in case:
                manifest = Registry.from_document(document).get("qm9@v2")
                assert [str(x) for x in manifest.artifact("main").locators] == case["artifact"][
                    "locators"
                ]
                return
    with pytest.raises(SnapshotError) as failure:
        Registry.from_document(document)
    assert failure.value.code == case["error"]


@pytest.mark.parametrize("case", _cases("http-locators.yaml"))
def test_http_locator_admission(case):
    authored = _document("manifest.yaml")["cases"][0]["document"]
    aggregate = _document("registry.yaml")["registry"]
    entry = aggregate["entries"][0]
    for record in (authored, entry):
        record["artifacts"][0]["locators"] = [case["url"]]
    if "error" in case:
        with pytest.raises(InvalidManifest):
            Manifest.from_mapping(authored)
        with pytest.raises(SnapshotError) as failure:
            Registry.from_document(aggregate)
        assert failure.value.code == case["error"]
    else:
        for manifest in (
            Manifest.from_mapping(authored),
            Registry.from_document(aggregate).get("qm9@v2"),
        ):
            assert str(manifest.artifact("main").locators[0]) == case["url"]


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


@pytest.mark.parametrize("case", _cases("project-lock.yaml"))
def test_project_lock_vectors(case, tmp_path, monkeypatch):
    fixture = _document("project-lock.yaml")
    golden = fixture["golden"]
    revision = case.get("revision")
    candidate = (
        golden.replace('"source_revision":null', f'"source_revision":"{revision}"')
        if revision
        else golden
    )
    if "old" in case:
        assert case["old"] in candidate
        candidate = candidate.replace(case["old"], case["new"], 1)
    original = ProjectLock.parse(golden)
    assert original.to_json() == golden
    action = case["action"]
    if action == "precedence":
        registry = Registry.from_bytes(
            fixture["registry_json"].replace(case["old"], case["new"]).encode()
        )
        intent = ProjectManifest.parse(fixture["intent"].replace(case["missing"], "absent"))
        with pytest.raises(ProjectError) as failure:
            ProjectLock.resolve(intent, registry.evidence, None)
        assert failure.value.code == case["error"]
        return
    if action == "admission":
        old, new = case["old"], case["new"]
        text = golden.replace(old, new)
        if "error" in case:
            with pytest.raises(ProjectError) as failure:
                ProjectLock.parse(text)
            assert failure.value.code == case["error"]
        else:
            assert ProjectLock.parse(text).to_json() == text
        raw = fixture["registry_json"].replace(old, new).encode()
        if "source_error" in case:
            with pytest.raises(SnapshotError) as failure:
                Registry.from_bytes(raw)
            assert failure.value.code == case["source_error"]
            return
        registry = Registry.from_bytes(raw)
        intent = ProjectManifest.parse(fixture["intent"].replace(old, new))
        if "error" in case:
            with pytest.raises(ProjectError) as failure:
                ProjectLock.resolve(intent, registry.evidence, None)
            assert failure.value.code == case["error"]
        else:
            assert (
                ProjectLock.resolve(intent, registry.evidence, None).to_json().encode()
                == text.encode()
            )
        return
    if action == "interrupt":
        target = tmp_path / "molhub.lock"
        target.write_text(golden)
        new = golden.replace('"source_revision":null', '"source_revision":"' + "b" * 40 + '"')
        replace = os.replace

        def interrupt(src, dst):
            if case["after"]:
                replace(src, dst)
            raise OSError("interrupted")

        monkeypatch.setattr(os, "replace", interrupt)
        with pytest.raises(ProjectError) as error:
            AtomicFile(target).publish(new, create=False)
        assert error.value.code == case["error"]
        assert target.read_bytes() == (new if case["after"] else golden).encode()
        assert list(tmp_path.iterdir()) == [target]
        return
    if action in {"generate", "status"}:
        registry = Registry.from_bytes(fixture["registry_json"].encode())
        intent = ProjectManifest.parse(fixture["intent"])
        if action == "status":
            assert (
                ProjectStatus(BlobStore(tmp_path)).compare(
                    intent, original, registry.evidence, "a" * 40
                )
                == fixture["status"]
            )
        else:
            assert (
                ProjectLock.resolve(intent, registry.evidence, revision).to_json().encode()
                == candidate.encode()
            )
        return
    if action == "parse":
        with pytest.raises(ProjectError) as error:
            ProjectLock.parse(candidate)
        assert error.value.code == case["error"]
        return
    assert action == "transition"
    lock = ProjectLock.parse(candidate)
    try:
        result = lock.replaces(original, refresh=case.get("refresh", False))
    except ProjectError as exc:
        assert exc.code == case["error"]
    else:
        assert result is case["write"]


@pytest.mark.parametrize("case", _cases("project-sync.yaml"))
def test_project_sync(case, tmp_path):
    fixture = _document("project-sync.yaml")
    text = _document("project-lock.yaml")["golden"].replace("md5:" + "a" * 32, fixture["digest"])
    plan = SyncPlan(ProjectLock.parse(text), BlobStore(tmp_path))
    assert plan.plan() == fixture["plan"]
    if "blocked_parent" in case:
        parent = tmp_path / case["blocked_parent"]
        parent.parent.mkdir(parents=True)
        parent.write_text("stale")
    expected = []
    for row, body, state in zip(fixture["plan"], case["bodies"], case["states"], strict=True):
        if body is not None:
            path = tmp_path / row["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        expected.append({**row, "state": state})
    assert plan.verify() == expected
    assert plan.sync(offline=True, into=tmp_path / "out") == expected
    for row, body in zip(expected, case["bodies"], strict=True):
        copy = tmp_path / "out" / row["path"].removeprefix("files/")
        if row["state"] == "verified":
            assert copy.read_text() == body
        else:
            assert not copy.exists()


@pytest.mark.parametrize("case", _cases("project-cite.yaml"))
def test_project_cite_vectors(case):
    expected = case["expect"]
    if "error" in expected:
        with pytest.raises(ProjectError) as raised:
            lock = ProjectLock.parse(case["input"]) if case["input"] is not None else None
            ProjectCitation(lock).render(case.get("format", "plain"))
        assert raised.value.code == expected["error"]
    else:
        citation = ProjectCitation(ProjectLock.parse(case["input"]))
        assert citation.render() == expected["plain"]
        for fmt in ("plain", "bibtex", "csl-json"):
            assert citation.render(fmt).encode() == expected[fmt].encode()
