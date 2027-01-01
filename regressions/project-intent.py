"""Exercise both installed CLI entry points with equivalent local registries."""

import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
EMPTY = b"schema_version = 1\n"
QM9 = EMPTY + (
    b'\n[[artifacts]]\ncoordinate = "dataset:molcrafts/qm9@v2"\nroles = ["exclude", "main"]\n'
)
MODEL = b'\n[[artifacts]]\ncoordinate = "model:example/mace@1.0"\nroles = ["weights"]\n'

MERGED = """kind: dataset
namespace: lab
name: sample
version: v1
title: Sample
doi: 10.1234/sample
artifacts:
  - &train
    role: train
    filename: train.csv
    format: csv
    media_type: text/csv
    locators: [zenodo://123/train.csv]
    size: 1200
  - <<: *train
    role: test
    filename: test.csv
    locators: [zenodo://123/test.csv]
    size: 300
"""


def registry(root: Path, *, extra: bool = False, defect: str = "") -> None:
    entries = []
    for kind, namespace, name, version, roles in (
        ("dataset", "molcrafts", "qm9", "v2", ["exclude", "main"] + (["new"] if extra else [])),
        ("model", "example", "mace", "1.0", ["weights"]),
    ):
        entry = {
            "kind": kind,
            "namespace": namespace,
            "name": name,
            "version": version,
            "title": name,
            "description": "Local fixture",
            "license": "MIT",
            "doi": "10.0000/example",
            "targets": {"graph_level": [], "atom_level": []},
            "artifacts": [
                {
                    "role": role,
                    "filename": role,
                    "format": "text",
                    "media_type": "text/plain",
                    "locators": [f"http://127.0.0.1:1/{role}"],
                    "size": 1,
                }
                for role in roles
            ],
        }
        if name == "qm9":
            first = entry["artifacts"][0]
            if defect == "role":
                first["role"] = 2
            elif defect == "size":
                first["size"] = "6 KB"
            elif defect == "unsafe-size":
                first["size"] = 2**53
            elif defect == "roles":
                entry["artifacts"].insert(1, dict(first, filename="other"))
            elif defect == "targets":
                entry["targets"] = ["energy"]
            elif defect == "digest":
                first["digest"] = ""
            elif defect == "filename":
                first["filename"] = 123
            elif defect == "version":
                entry["version"] = 1.0
            elif defect == "extra":
                entry["extra"] = 1
            elif defect == "artifact-key":
                first["extra"] = 1
            elif defect == "target-key":
                entry["targets"]["extra"] = 1
            elif defect == "target-name":
                entry["targets"]["graph_level"] = [1]
            elif defect == "doi":
                entry["doi"] = "10.123/bad"
            elif defect == "locator":
                first["locators"] = ["Bad://example"]
            version = entry["version"]
        file = root / "registry" / kind / namespace / name / f"{version}.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(yaml.safe_dump(entry))
        if defect == "pins" and name == "qm9":
            file.with_name("duplicate.yaml").write_bytes(file.read_bytes())
        entry["coordinate"] = f"{kind}:{namespace}/{name}@{version}"
        for artifact in entry["artifacts"]:
            artifact.setdefault("digest", None)
        entries.append(entry)
        if defect == "pins" and name == "qm9":
            entries.append(entry)
    (root / "snapshot.json").write_text(json.dumps({"entries": entries}))


def workflow(root: Path, command: list[str], source: str) -> None:
    registry(root)
    project = root / "work"
    project.mkdir()
    home = root / "home"
    doc = project / "molhub.toml"
    env = {k: v for k, v in os.environ.items() if not k.startswith("MOLHUB_REGISTRY")}
    env["MOLHUB_HOME"] = str(home)
    sentinels = {}
    for name in ["molhub.lock", "notes", ".molhub.toml.tmp"]:
        path = project / name
        path.write_bytes(b"keep")
        sentinels[path] = path.stat().st_mtime_ns

    def run(*args: str, error: str = "", catalog: Path = root) -> None:
        before = doc.read_bytes() if doc.exists() else None
        flags = [] if args[0] == "init" else ["--registry", str(catalog / source)]
        result = subprocess.run(
            [*command, *args, *flags], cwd=project, env=env, capture_output=True
        )
        assert b"Traceback" not in result.stderr, result
        if error:
            assert result.returncode and result.stderr.startswith(error.encode()), result
            assert (doc.read_bytes() if doc.exists() else None) == before
        else:
            assert result.returncode == 0, result
        assert not list(home.rglob("*"))
        for path, stamp in sentinels.items():
            assert path.read_bytes() == b"keep" and path.stat().st_mtime_ns == stamp
        assert set(project.iterdir()) - {doc} == set(sentinels)

    run("add", "qm9@v2", error="project_missing")
    run("init")
    assert doc.read_bytes() == EMPTY
    run("add", "qm9@v2")
    assert doc.read_bytes() == QM9
    run("init", error="project_exists")
    registry(root, extra=True)
    stamp = doc.stat().st_ino
    run("add", "qm9@v2", "--role", "main", "--role", "exclude")
    assert doc.stat().st_ino == stamp and doc.read_bytes() == QM9
    run("add", "qm9@v2", "--role", "main", "--role", "main", error="duplicate_role")
    run("add", "qm9@v2", "--role", "unknown", error="unknown_role")
    run("add", "qm9@latest", error="invalid_coordinate")
    run("add", "", error="invalid_coordinate")
    run("add", "qm9@v2", "--role", "", error="invalid_project")
    run("add", "qm9@v0", error="unknown_artifact")
    run("add", "model:example/mace@1.0", "--role", "weights")
    assert doc.read_bytes() == QM9 + MODEL
    run("remove", "model:example/mace@1.0")
    assert doc.read_bytes() == QM9
    run("remove", "qm9@v1", error="entry_missing")
    doc.write_bytes(QM9 + MODEL.replace(b"1.0", b"0"))
    run("remove", "qm9@v2", error="unknown_artifact")
    run("remove", "model:example/mace@0")
    assert doc.read_bytes() == QM9
    run("remove", "qm9@v2")
    assert doc.read_bytes() == EMPTY
    doc.write_bytes(b"\xff")
    run("add", "qm9@v2", error="invalid_project")
    doc.write_bytes(EMPTY)
    for defect in (
        "role",
        "size",
        "unsafe-size",
        "roles",
        "pins",
        "targets",
        "digest",
        "filename",
        "version",
        "extra",
        "artifact-key",
        "target-key",
        "target-name",
        "doi",
        "locator",
    ):
        with tempfile.TemporaryDirectory(dir=root, prefix=defect) as directory:
            catalog = Path(directory)
            registry(catalog, defect=defect)
            pin = "qm9@1.0" if defect == "version" else "qm9@v2"
            run("add", pin, catalog=catalog, error="project_io_error")
    # Mutate bytes after serialization so the writer cannot collapse duplicate
    # keys or repair an invalid encoding. Core YAML treats plain dates as text.
    authored = source == "registry"
    with tempfile.TemporaryDirectory(dir=root) as directory:
        catalog = Path(directory)
        path = catalog / source
        pin = "dataset:lab/sample@v1"
        if authored:
            path = path / "dataset/lab/sample/v1.yaml"
            path.parent.mkdir(parents=True)
            path.write_text(MERGED)
        else:
            entry = yaml.safe_load(MERGED)
            entry.update(
                coordinate=pin,
                description=None,
                license=None,
                targets={"graph_level": [], "atom_level": []},
            )
            for artifact in entry["artifacts"]:
                artifact["digest"] = None
            entry["artifacts"].sort(key=lambda item: item["role"])
            path.write_text(json.dumps({"entries": [entry]}))
        run("add", pin, catalog=catalog)
        assert doc.read_bytes() == EMPTY + (
            b'\n[[artifacts]]\ncoordinate = "dataset:lab/sample@v1"\nroles = ["test", "train"]\n'
        )
        if authored:
            invalid = MERGED.replace("role: test", 'role: other\n    "r\\u006fle": test')
        else:
            invalid = path.read_text().replace('"role": "test"', '"role": "other", "role": "test"')
        path.write_text(invalid)
        run("add", pin, catalog=catalog, error="project_io_error")

    doc.write_bytes(EMPTY)
    cases = (
        [
            (b"role: main", b"role: other\n  role: main"),
            (b"version: v2", b"version: !!timestamp 2025-02-29"),
            (b"http://127.0.0.1:1/main", b"'zenodo:// '"),
            (b"role: main", b"role: caf\xe9"),
        ]
        if authored
        else [
            (b'"role": "main"', b'"role": "other", "role": "main"'),
            (b'"role": "main"', b'"r\\u006fle": "other", "role": "main"'),
            (b"http://127.0.0.1:1/main", b"zenodo:// "),
            (b'"role": "main"', b'"role": "caf\xe9"'),
        ]
    )
    for old, new in cases:
        with tempfile.TemporaryDirectory(dir=root) as directory:
            catalog = Path(directory)
            registry(catalog)
            path = catalog / source
            if authored:
                path = path / "dataset/molcrafts/qm9/v2.yaml"
            original = path.read_bytes()
            assert original.count(old) == 1
            path.write_bytes(original.replace(old, new))
            run("add", "qm9@v2", catalog=catalog, error="project_io_error")

    with tempfile.TemporaryDirectory(dir=root) as directory:
        catalog = Path(directory)
        registry(catalog)
        path = catalog / source
        if authored:
            path = path / "dataset/molcrafts/qm9/v2.yaml"
            data = path.read_text().replace("version: v2", 'version: "2025-02-29"')
            data = data.replace("role: main", "role: café")
        else:
            data = path.read_text().replace("v2", "2025-02-29")
            data = data.replace('"role": "main"', '"role": "café"')
            # The new label sorts before "exclude" in the canonical aggregate.
            snapshot = json.loads(data)
            snapshot["entries"][0]["artifacts"].sort(key=lambda item: item["role"])
            data = json.dumps(snapshot)
        path.write_bytes(data.encode())
        run("add", "qm9@2025-02-29", catalog=catalog)
        assert doc.read_bytes() == QM9.replace(b"v2", b"2025-02-29").replace(
            b'"exclude", "main"', '"café", "exclude"'.encode()
        )
    print(command[0], "project workflow passed")


with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(max_workers=2) as pool:
    python = pool.submit(workflow, Path(temp) / "python", ["molhub"], "registry")
    node = pool.submit(
        workflow,
        Path(temp) / "node",
        ["node", str(ROOT / "packages/typescript/dist/cli.js")],
        "snapshot.json",
    )
    python.result()
    node.result()
