"""Offline public SDK and CLI profile parity. Run after building the Node SDK."""

import json
import pickle
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

import molhub
from molhub import ModelProfile, Molhub, SnapshotError
from molhub.dataset.qm9 import QM9
from molhub.manifest import Artifact, InvalidManifest, Manifest, TargetDeclaration

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "packages/registry-tools/test/fixtures/profiles"
PIN = "model:lab/demo@v1"
MODEL = {
    "kind": "model",
    "framework": "torch",
    "format": "pt",
    "task": "energy",
    "elements": ["O", "H"],
    "inputs": [{"name": "xyz", "type": "tensor", "units": "angstrom"}],
    "outputs": [{"name": "energy", "type": "scalar"}],
    "hyperparameters": {
        "rate": 0.001,
        "bias": False,
        "mode": "on",
        "answer": "yes",
        "code": "007",
        "seed": 0,
        "day": "2026-01-01",
    },
    "training_datasets": ["dataset:lab/demo@v1"],
    "checkpoint_roles": ["main"],
    "evaluations": [{"metric": "MAE", "value": 0.2, "unit": "eV", "reference": "doi:10.0000/demo"}],
}


EXPECTED = {
    "model": MODEL,
    "dataset": {
        "kind": "dataset",
        "domains": ["chemistry"],
        "tasks": ["energy"],
        "splits": ["train", "test"],
        "roles": ["main"],
        "authors": ["Ada"],
        "sample_count": 0,
    },
    "plugin": {
        "kind": "plugin",
        "host": "molhub",
        "host_version": ">=1",
        "entry_points": ["missing:run"],
        "capabilities": [],
        "package": "missing",
        "permissions": [],
    },
}

if __name__ == "__main__":
    assert molhub.Manifest is Manifest
    assert molhub.Artifact is Artifact
    hub = Molhub(SOURCE)
    worker = pickle.loads(pickle.dumps(QM9(hub=hub)))
    assert isinstance(worker, QM9)
    assert worker.source_id == "dataset:molcrafts/qm9@v2"

    restored_hub = pickle.loads(pickle.dumps(hub))
    restored = restored_hub.resolve(PIN)
    assert str(restored.coordinate) == PIN
    assert isinstance(restored.profile, ModelProfile)
    assert json.dumps(restored.profile.to_mapping(), sort_keys=True) == json.dumps(
        MODEL, sort_keys=True
    )

    copy = pickle.loads(pickle.dumps(restored))
    assert copy == restored
    assert type(copy) is Manifest
    assert type(copy.artifact("main")) is Artifact
    assert type(copy.targets) is TargetDeclaration
    assert copy.to_entry() == restored.to_entry()

    template = (SOURCE / "model/lab/demo/v1.yaml").read_text()
    for case in json.loads((ROOT / "spec/conformance/profile-yaml.json").read_text()):
        text = re.sub(
            r"  hyperparameters:.*", lambda _: "  hyperparameters: " + case["yaml"], template
        )
        try:
            parsed = Manifest.from_yaml(text).profile
        except InvalidManifest as error:
            assert "error" in case and case["error"] in str(error), (case, error)
        else:
            assert isinstance(parsed, ModelProfile)
            assert "expect" in case and json.dumps(
                parsed.to_mapping()["hyperparameters"], sort_keys=True
            ) == json.dumps(case["expect"], sort_keys=True), case

    profile = hub.resolve(PIN).profile
    assert isinstance(profile, ModelProfile)
    assert profile.to_mapping() == MODEL
    snapshot_json = json.dumps(hub.registry.snapshot(), allow_nan=False)
    # No envelope edits or profile conversions between Python export and JS admission.
    admitted = subprocess.check_output(
        [
            "node",
            "--input-type=module",
            "-e",
            """
import { Registry } from "@molcrafts/molhub/core";
import { readFileSync } from "node:fs";
const registry = new Registry(JSON.parse(readFileSync(0, "utf8")));
const values = Object.fromEntries(registry.entries.map(({coordinate,kind}) =>
  [kind,registry.resolve(coordinate).profile]));
process.stdout.write(JSON.stringify(values));
""",
        ],
        cwd=ROOT,
        input=snapshot_json,
        text=True,
    )
    assert json.dumps(json.loads(admitted), sort_keys=True) == json.dumps(EXPECTED, sort_keys=True)
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(
            [
                "node",
                "--import",
                "tsx",
                "packages/registry-tools/src/build-registry.ts",
                str(SOURCE),
                folder,
            ],
            cwd=ROOT,
            check=True,
        )
        snapshot = str(Path(folder) / "registry.json")
        assert json.loads(snapshot_json) == json.loads(Path(snapshot).read_text())
        for command, registry in [
            (["molhub"], str(SOURCE)),
            (["node", "packages/typescript/dist/cli.js"], snapshot),
        ]:
            for kind in ("model", "dataset", "plugin"):
                pin = f"{kind}:lab/demo@v1"
                result = subprocess.check_output(
                    [*command, "info", pin, "--registry", registry], cwd=ROOT, text=True
                )
                assert result.splitlines()[0] == pin and "demo.bin" not in result
                line = next(
                    line for line in result.splitlines() if line.strip().startswith("profile ")
                )
                actual = json.loads(line.strip().split(maxsplit=1)[1])
                assert json.dumps(actual, sort_keys=True) == json.dumps(
                    EXPECTED[kind], sort_keys=True
                )
                if kind != "dataset":
                    failure = subprocess.run(
                        [*command, "info", pin.split("@")[0], "--registry", registry],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                    )
                    assert failure.returncode and "@version" in failure.stderr, failure.stderr
            details = subprocess.check_output(
                [*command, "info", PIN, "--files", "--registry", registry], cwd=ROOT, text=True
            )
            assert "[main] demo.bin" in details

        vectors = yaml.safe_load((ROOT / "spec/conformance/vectors/registry.yaml").read_text())
        document = vectors["registry"]
        model = next(entry for entry in document["entries"] if entry["kind"] == "model")
        original = model["profile"]
        rejected = [case for case in vectors["cases"] if case["action"] == "reject"]
        assert len(rejected) == 4
        for case in [*rejected, {"name": "bad title", "expect": {"error": "invalid_registry"}}]:
            if "profile" in case:
                model["profile"] = case["profile"]
            else:
                model["profile"] = original
                model["title"] = False
            expected = case["expect"]["error"]
            Path(snapshot).write_text(json.dumps(document), encoding="utf-8")
            for source in (document, snapshot):
                try:
                    Molhub(source).resolve(model["coordinate"])
                except SnapshotError as error:
                    assert error.code == expected, (case["name"], error)
                else:
                    raise AssertionError(case["name"])
            subprocess.run(
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    """
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Molhub, InvalidManifest, SnapshotError } from "@molcrafts/molhub/node";
const [file, pin, code] = process.argv.slice(1);
const document = JSON.parse(readFileSync(file, "utf8"));
for (const [registry, type] of [[document, InvalidManifest], [file, SnapshotError]]) {
  await assert.rejects(() => new Molhub({registry}).resolve(pin),
    error => error instanceof type && error.code === code);
}
""",
                    snapshot,
                    model["coordinate"],
                    expected,
                ],
                cwd=ROOT,
                check=True,
            )
