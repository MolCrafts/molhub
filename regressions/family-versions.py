"""Run both installed CLI entry points against the family vector, entirely offline."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import yaml

from molhub import InvalidCoordinate, Manifest, Molhub, UnknownArtifact
from molhub.coordinate import Coordinate

ROOT = Path(__file__).resolve().parents[1]
VECTOR = ROOT / "spec/conformance/vectors/family_versions.yaml"


def main() -> None:
    """Exercise public command parsing, output and failures against literal expectations."""
    data = yaml.safe_load(VECTOR.read_text())
    with TemporaryDirectory() as directory:
        root = Path(directory)
        env = {**os.environ, "MOLHUB_HOME": str(root / "home")}
        snapshot = root / "registry.json"
        snapshot.write_text(json.dumps(data["registry"]))
        for entry in data["registry"]["entries"]:
            path = root / entry["kind"] / entry["namespace"] / entry["name"]
            path.mkdir(parents=True, exist_ok=True)
            authored = Manifest.authored_fields(entry)
            assert all(value is not None for value in authored.values())
            assert all(
                value is not None for item in authored["artifacts"] for value in item.values()
            )
            assert Manifest.from_mapping(entry) == Manifest.from_mapping(authored)
            (path / (entry["version"] + ".yaml")).write_text(yaml.safe_dump(authored))

        fetcher = Mock()
        fetcher.blobs.root = root / "home"
        hub = Molhub(root, fetcher=fetcher)
        family = "dataset:molcrafts/a"
        group = hub.registry.family(family)
        assert group and group.head_coordinate == family + "@v10"
        assert hub.resolve("a@2").coordinate.canonical == family + "@2"
        assert not hub.registry.compare(Coordinate.parse("a@2"), "a@2").changes
        for operation in (hub.resolve, hub.fetch):
            try:
                operation(family)
            except InvalidCoordinate as error:
                assert error.code == "invalid_coordinate"
            else:
                raise AssertionError("An unversioned family resolved")
        try:
            hub.resolve("a@missing")
        except UnknownArtifact as error:
            assert "beta, 01, 1.2, 1.10, 2, v2, 10, v10" in str(error)
        else:
            raise AssertionError("An unknown pin resolved")
        try:
            hub.registry.family("model:lab/absent", head="2")
        except UnknownArtifact as error:
            assert error.code == "unknown_artifact"
        else:
            raise AssertionError("An override manufactured a missing family")
        fetcher.fetch.assert_not_called()
        expected_diff = next(case["expect"] for case in data["cases"] if case["name"] == "2 to 10")
        discovery = yaml.safe_load(VECTOR.with_name("discovery.yaml").read_text())
        local = root / "discovery.json"
        local.write_text(json.dumps(discovery["registry"]))
        catalog = Molhub(local, offline=True, fetcher=fetcher)
        for case in discovery["cases"]:
            if case["action"] == "search":
                pins = catalog.search(**case["filters"])
                assert [item.coordinate.canonical for item in pins] == case["expect"], case
        fetcher.fetch.assert_not_called()
        subprocess.run(
            [
                "node",
                "regressions/family-versions.mjs",
                str(snapshot),
                json.dumps(expected_diff),
                str(local),
                json.dumps(discovery["cases"]),
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )

        for command, source in [
            (["molhub"], root),
            (["node", "packages/typescript/dist/cli.js"], snapshot),
        ]:
            for case in discovery["cases"]:
                if case["action"] == "search":
                    args = ["search"]
                    for key, value in case["filters"].items():
                        if key != "query":
                            args.append("--" + key)
                        args.append(value)
                else:
                    args = ["compare", case["left"], case["right"]]
                result = subprocess.run(
                    [*command, *args, "--offline", "--registry", str(local), "--json"],
                    cwd=ROOT,
                    env=env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                assert result.returncode == 0 and not result.stderr, (case["name"], result)
                assert json.dumps(json.loads(result.stdout), sort_keys=True) == json.dumps(
                    case["expect"], sort_keys=True
                ), (case["name"], result)
            for case in data["cases"]:
                if "head" in case or case["action"] not in {"families", "family", "compare"}:
                    continue
                args = ["versions"]
                if case["action"] == "family":
                    args.append(case["family"])
                if case["action"] == "compare":
                    args = ["compare", case["left"], case["right"]]
                if not all(isinstance(arg, str) for arg in args):
                    continue  # JSON runtime types cannot be passed as argv.
                result = subprocess.run(
                    [*command, *args, "--registry", str(source), "--json"],
                    cwd=ROOT,
                    env=env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                expected = case["expect"]
                failed = isinstance(expected, dict) and "error" in expected
                assert result.returncode == int(failed), (case["name"], result)
                assert json.loads(result.stderr if failed else result.stdout) == expected, result
                if failed:
                    assert not result.stdout
            for args in (
                ["compare", "a@2"],
                ["compare", "a@2", "a@10", "extra"],
                ["versions", "dataset:molcrafts/a", "extra"],
            ):
                result = subprocess.run(
                    [*command, *args, "--registry", str(source)],
                    env=env,
                    cwd=ROOT,
                    capture_output=True,
                    check=False,
                )
                assert result.returncode and not result.stdout, result


if __name__ == "__main__":
    main()
