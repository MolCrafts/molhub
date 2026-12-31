"""Offline public SDK and CLI profile parity. Run after building the Node SDK."""

import json
import subprocess
import tempfile
from pathlib import Path

from molhub import ModelProfile, Molhub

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
    hub = Molhub(SOURCE)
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
