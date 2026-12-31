"""Run both installed CLI entry points against the family vector, entirely offline."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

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
            authored = {key: value for key, value in entry.items() if key != "coordinate"}
            (path / (entry["version"] + ".yaml")).write_text(yaml.safe_dump(authored))

        for command, source in [
            (["molhub"], root),
            (["node", "packages/typescript/dist/cli.js"], snapshot),
        ]:
            for case in data["cases"]:
                if "head" in case or case["action"] not in {"families", "family", "compare"}:
                    continue
                args = ["versions"]
                if case["action"] == "family":
                    args.append(case["family"])
                if case["action"] == "compare":
                    args = ["compare", case["left"], case["right"]]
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
