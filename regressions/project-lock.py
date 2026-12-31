"""Exercise both lock CLIs with local snapshots and a request-counting loopback server."""

import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock

import yaml

from molhub import ProjectLocker, Registry
from molhub.snapshot_http import Resource
from molhub.snapshots import Snapshots
from molhub.sources import BlobStore

ROOT = Path(__file__).resolve().parents[1]
DATA = yaml.safe_load((ROOT / "spec/conformance/vectors/project-lock.yaml").read_text())
REVISION = "a" * 40


class Requests(BaseHTTPRequestHandler):
    calls = 0

    def do_GET(self):
        type(self).calls += 1
        self.send_error(503)

    do_HEAD = do_GET


def workflow(root, command, url):
    root.mkdir()
    home = root / "home"
    snapshot = home / "registry"
    retained = snapshot / "snapshots" / f"{REVISION}.json"
    retained.parent.mkdir(parents=True)
    retained.write_text(DATA["registry_json"])
    generation = snapshot / ("g-" + REVISION + "-" + "b" * 32)
    generation.mkdir()
    (generation / "current.json").hardlink_to(retained)
    (generation / "SOURCE_REVISION").write_text(REVISION + "\n")
    (generation / "metadata.json").write_text(
        json.dumps(
            dict(
                revision=REVISION,
                schema=json.loads(DATA["golden"])["registry"]["schema"],
                url=url,
                fetched_at="2026-01-01T00:00:00Z",
                etag=None,
                alias=None,
                alias_etag=None,
                alias_modified=None,
            )
        )
    )
    (snapshot / "active").symlink_to(generation.name)
    local = root / "local.json"
    local.write_text(DATA["registry_json"])
    env = {k: v for k, v in os.environ.items() if not k.startswith("MOLHUB_REGISTRY")}
    env.update(MOLHUB_HOME=str(home), MOLHUB_REGISTRY_ORIGIN=url)
    intent = root / "molhub.toml"
    lock = root / "molhub.lock"

    def run(*args, error=None, structured=True):
        before = (lock.read_bytes(), lock.stat().st_mtime_ns) if lock.exists() else None
        result = subprocess.run(
            [*command, *args, *(["--json"] if structured else [])],
            cwd=root,
            env=env,
            capture_output=True,
            timeout=20,
        )
        assert b"Traceback" not in result.stderr, result
        if error:
            assert result.returncode != 0, result
            if structured:
                expected = json.dumps({"error": error}, separators=(",", ":")) + "\n"
                assert result.stderr == expected.encode(), result
            else:
                assert result.stderr.startswith(error.encode()), result
            assert before == (
                (lock.read_bytes(), lock.stat().st_mtime_ns) if lock.exists() else None
            )
            return None
        assert result.returncode == 0, result
        if args[0] == "lock":
            assert lock.read_bytes() == result.stdout
        return json.loads(result.stdout)

    assert not run("status")["intent_present"]
    run("lock", error="project_missing")
    intent.write_text(DATA["intent"])
    remote = run("status", "--registry", url)
    assert not remote["registry_available"] and not remote["lock_present"]
    assert remote["unresolved"] == ["dataset:molcrafts/qm9@v2"] and not remote["missing"]
    flags = ["--registry", str(local)]
    # A successful variant starts with no lock. Restore the fixture before
    # checking that every rejected variant preserves both bytes and mtime.
    for case in DATA["cases"]:
        if case["action"] != "admission" or "error" in case:
            continue
        old, new = case["old"], case["new"]
        local.write_text(DATA["registry_json"].replace(old, new))
        run("lock", *flags)
        assert lock.read_bytes() == DATA["golden"].replace(old, new).encode()
        lock.rename(root / "previous.lock")
    local.write_text(DATA["registry_json"])
    run("lock", *flags)
    assert lock.read_bytes() == DATA["golden"].encode()
    run("lock", "--registry", "missing", error="registry_source_missing")
    run("status", "--registry", "missing", error="registry_source_missing")
    for case in DATA["cases"]:
        if case["action"] == "precedence":
            local.write_text(DATA["registry_json"].replace(case["old"], case["new"]))
            intent.write_text(DATA["intent"].replace(case["missing"], "absent"))
            run("lock", "--refresh", *flags, error=case["error"])
            continue
        if case["action"] != "admission" or "error" not in case:
            continue
        old, new = case["old"], case["new"]
        local.write_text(DATA["registry_json"].replace(old, new))
        intent.write_text(DATA["intent"].replace(old, new))
        run("lock", "--refresh", *flags, error=case.get("source_error", case["error"]))
    intent.write_text(DATA["intent"])
    local.write_text(DATA["registry_json"])
    broken = home / "files"
    broken.touch()
    run("status", error="project_io_error")
    broken.unlink()
    stamp = lock.stat().st_mtime_ns
    run("lock", *flags)
    run("lock", "--offline")
    assert lock.stat().st_mtime_ns == stamp
    assert run("status") == DATA["status"]
    unloaded = run("status", "--registry", url)
    assert not unloaded["registry_available"] and unloaded["revision_changed"] is None
    cached = home / DATA["status"]["cache"][0]["path"]
    cached.parent.mkdir(parents=True)
    cached.mkdir()
    run("status", error="project_io_error")
    cached.rmdir()
    cached.write_bytes(b"bad")
    assert run("status")["cache"][0]["state"] == "size_mismatch"
    cached.write_bytes(b"123456")
    assert run("status")["cache"][0]["state"] == "present"
    intent.write_text(DATA["intent"].replace('["weights"]', '["config"]'))
    run("lock", error="refresh_required")
    assert run("status")["roles_changed"] == ["model:acme/mace@1"]
    run("lock", *flags)
    assert (
        lock.read_bytes()
        == DATA["golden"]
        .replace('"selected_roles":["weights"]', '"selected_roles":["config"]')
        .encode()
    )
    intent.write_text(DATA["intent"])
    run("lock", *flags)
    assert lock.read_bytes() == DATA["golden"].encode()
    run("lock", "--refresh")
    refreshed = DATA["golden"].replace('"source_revision":null', f'"source_revision":"{REVISION}"')
    assert lock.read_bytes() == refreshed.encode()
    assert run("status")["revision_changed"] is False
    explicit = run("status", *flags)
    assert explicit["available_revision"] is None and explicit["revision_changed"]
    for defect, code in [
        ("profile", "invalid_profile"),
        ("checkpoint", "invalid_profile"),
        ("duplicate", "duplicate_role"),
        ("missing", "unknown_artifact"),
        ("changed", "registry_drift"),
        ("secret", "unsafe_lock"),
    ]:
        registry = json.loads(DATA["registry_json"])
        model = registry["entries"][1]
        if defect == "profile":
            model["profile"] = None
        elif defect == "checkpoint":
            model["profile"]["checkpoint_roles"] = ["absent"]
        elif defect == "duplicate":
            model["artifacts"].append(model["artifacts"][-1])
        elif defect == "missing":
            registry["entries"].pop()
        elif defect == "secret":
            model["profile"]["hyperparameters"]["api_key"] = "secret"
        else:
            model["profile"]["hyperparameters"]["bias"] = 0
        local.write_text(json.dumps(registry))
        run("lock", "--refresh", *flags, error=code)
        if defect == "profile":
            run("lock", *flags, error=code, structured=False)
        if defect == "missing":
            assert run("status", *flags)["missing"] == [model["coordinate"]]
        if defect == "changed":
            assert run("status", *flags)["drift"] == [model["coordinate"]]
    intent.write_text(DATA["intent"].replace('["weights"]', '["absent"]'))
    run("lock", error="unknown_role")
    assert run("status")["missing_roles"] == ["model:acme/mace@1"]
    intent.write_text("schema_version = 1\n")
    assert len(run("status")["removed"]) == 2
    assert run("lock")["artifacts"] == []
    lock.write_bytes(b"\xff")
    run("lock", "--registry", url, error="invalid_lock")
    print(command[0], "lock and offline status passed")


def first_load(root, operation):
    """Pause the first lock while another caller switches the active registry."""
    root.mkdir()
    (root / "molhub.toml").write_text(DATA["intent"])
    ready, resume = Event(), Event()

    def read_old():
        ready.set()
        assert resume.wait(10)
        return Mock(
            registry=Registry.from_document({"entries": []}), metadata=Mock(revision="b" * 40)
        )

    store, http = Mock(), Mock()
    store.current.side_effect = read_old
    generation = Mock(
        registry=Registry.from_bytes(DATA["registry_json"].encode()),
        metadata=Mock(revision=REVISION),
    )
    store.publish.return_value = store.rollback.return_value = generation
    http.read.side_effect = [Resource(REVISION.encode()), Resource(DATA["registry_json"].encode())]
    snapshots = Snapshots(root, store=store, http=http, origin="https://example.test")
    locker = ProjectLocker(root)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(locker.lock, snapshots)
        try:
            assert ready.wait(10)
            assert getattr(snapshots, operation)(REVISION)["revision"] == REVISION
        finally:
            resume.set()
        expected = DATA["golden"].replace(
            '"source_revision":null', f'"source_revision":"{REVISION}"'
        )
        assert job.result().to_json() == expected
        assert locker.path.read_bytes() == expected.encode()
    report = locker.status(snapshots, BlobStore(root))
    assert report["available_revision"] == report["locked_revision"] == REVISION
    assert not report["drift"] and not report["missing"]
    assert http.read.call_count == (2 if operation == "update" else 0)


# Check the shipped declarations as well as the runtime exports in browser.test.ts.
dist = ROOT / "packages/typescript/dist"
browser = (dist / "browser.d.ts").read_text()
assert "ParsedLock as ProjectLock" in browser and 'from "./project-lock.js"' not in browser
parser = (dist / "parsed-lock.d.ts").read_text()
assert "static parse(" in parser and "get document()" in parser
for symbol in ("ProjectManifest", "replaces(", "static resolve(", "static project("):
    assert symbol not in parser, symbol


subprocess.run(["node", str(Path(__file__).with_suffix(".mjs"))], check=True, timeout=15)

with tempfile.TemporaryDirectory() as directory, HTTPServer(("127.0.0.1", 0), Requests) as server:
    for operation in ("update", "rollback"):
        first_load(Path(directory) / operation, operation)
    Thread(target=server.serve_forever, daemon=True).start()
    endpoint = f"http://127.0.0.1:{server.server_port}"
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [
                pool.submit(workflow, Path(directory) / cmd[0], cmd, endpoint)
                for cmd in (["molhub"], ["node", str(ROOT / "packages/typescript/dist/cli.js")])
            ]
            for job in jobs:
                job.result()
    finally:
        server.shutdown()
    assert Requests.calls == 0
