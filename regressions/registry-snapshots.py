"""Run after building the SDK. Only the loopback origin changes during this scenario."""

import gzip
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml

from molhub import Molhub, SnapshotError, snapshot

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "spec/conformance/vectors"
PIN = yaml.safe_load((VECTORS / "registry-snapshots.yaml").read_text())
HTTP_CASES = {
    case["name"]: case
    for case in yaml.safe_load((VECTORS / "http-locators.yaml").read_text())["cases"]
}
BASE = yaml.safe_load((VECTORS / "registry.yaml").read_text())["registry"]
A, B = PIN["first"], PIN["second"]
NEW = PIN["added"]["coordinate"]
SECOND = {"entries": [*BASE["entries"], PIN["added"]]}
NODE = ["node", str(ROOT / "packages/typescript/dist/cli.js")]
PY = ["molhub"]
ERROR = PIN["failures"]


class Origin(BaseHTTPRequestHandler):
    revision = A
    fault = ""
    locators = None
    requests = []
    alias_etag = None
    modified = None
    validators = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        fault = self.fault
        validator = self.headers.get("If-None-Match")
        self.requests.append((self.path, validator))
        etag = '"json"'
        if self.path == "/v1/SOURCE_REVISION":
            etag = PIN["conditional"]["If-None-Match"] if self.revision == A else '"second"'
            etag = self.alias_etag or etag
            since = self.headers.get("If-Modified-Since")
            self.validators.append((validator, since))
            if self.modified:
                etag = None
            if (etag and validator == etag) or (self.modified and since == self.modified):
                self.send_response(PIN["conditional"]["status"])
                if self.fault == "rotate304":
                    self.send_header("ETag", '"renewed"')
                self.end_headers()
                return
            data = (self.revision + "\n").encode()
        elif self.path == "/new.bin":
            data = PIN["offline_hit"].encode()
            if fault == "short_artifact":
                data = b"xx"
            if fault == "empty_artifact":
                data = b""
        elif self.path == f"/snapshots/{self.revision}/SOURCE_REVISION":
            data = (A if fault == "mismatch" else self.revision).encode()
            if fault == "streamed":
                data = b"x" * 129
        elif self.path == f"/snapshots/{self.revision}/registry.json":
            if fault == "status":
                self.send_error(503)
                return
            data = json.dumps(BASE if self.revision == A else SECOND).encode()
            if self.locators is not None:
                document = json.loads(data)
                document["entries"][-1]["artifacts"][0]["locators"] = self.locators
                data = json.dumps(document).encode()
            if fault in {"doi", "unpinned"}:
                document = json.loads(data)
                if fault == "doi":
                    document["entries"][0]["doi"] += "\n"
                else:
                    document["entries"][0]["artifacts"][0]["locators"] = [
                        "hf://team/qm9@main/qm9.xyz"
                    ]
                data = json.dumps(document).encode()
            if fault == "empty":
                data = b'{"entries":[]}'
            if fault == "duplicate":
                data = json.dumps({"entries": BASE["entries"] * 2}).encode()
            if fault == "duplicate_key":
                data = data.replace(b'"entries":', b'"entr\\u0069es": [], "entries":', 1)
            if fault == "malformed":
                data = b'{"entries":[{}]}'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        if etag:
            self.send_header("ETag", etag)
        else:
            self.send_header("Last-Modified", self.modified)
        if fault == "gzip" and self.path.endswith(".json"):
            data = gzip.compress(data)[:-8]
            self.send_header("Content-Encoding", "gzip")
        if fault != "streamed":
            length = len(data)
            if self.path.endswith(".json"):
                if fault == "short":
                    length += 10
                if fault == "declared":
                    length = 33554433
            self.send_header("Content-Length", str(length))
        self.end_headers()
        self.wfile.write(data)


def run(command, *args, error=None, cwd=ROOT, missing=None, **env):
    if missing:
        before = (cwd / "molhub.toml").read_bytes()
        requests = len(Origin.requests)
        error = "unknown"
    result = subprocess.run(
        [*command, *args],
        cwd=cwd,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if error:
        assert result.returncode and ERROR[error] in result.stderr, (args, result)
    else:
        assert result.returncode == 0, (args, result)
    if missing:
        assert result.returncode == 1 and not result.stdout, result
        assert (cwd / "molhub.toml").read_bytes() == before
        assert len(Origin.requests) == requests
        if "--json" in args:
            assert json.loads(result.stderr) == {"error": ERROR["unknown"]}
        else:
            for token in (ERROR["unknown"], missing, "source=cached", f"revision={A}"):
                assert result.stderr.count(token) == 1, result
    return result.stdout


def denied(state):
    expected = PIN["states"][state]
    roles = list(PIN["roles"].items())[: expected.get("entry_count", 0)]
    for command, script in (
        (
            [sys.executable, "-c"],
            """
import sys,json
def deny(event,args):
    if event.startswith("socket."): raise AssertionError(event)
sys.addaudithook(deny)
from molhub import Molhub
hub=Molhub()
items=hub.search()
print(json.dumps([hub.snapshots.status(),
[[m.coordinate.canonical,list(hub.resolve(m.coordinate).artifacts)] for m in items]]))
""",
        ),
        (
            ["node", "--input-type=module", "-e"],
            """
import {Socket} from 'node:net'
globalThis.fetch=Socket.prototype.connect=()=>{throw new Error("network forbidden")}
const {Molhub}=await import('@molcrafts/molhub/node')
const hub=new Molhub()
const roles=[]
for(const m of await hub.search())
  roles.push([m.coordinate,(await hub.resolve(m.coordinate)).artifacts.map(a=>a.role)])
console.log(JSON.stringify([await hub.snapshots.status(),roles]))
""",
        ),
    ):
        status, entries = json.loads(run(command, script))
        assert expected.items() <= status.items(), status
        if roles:
            assert entries == [[key, value] for key, value in roles], entries
        else:
            assert entries and any(key == "dataset:molcrafts/qm9@v2" for key, _ in entries)
        if command[0] == sys.executable:
            python_result = (status, entries)
        else:
            assert python_result == (status, entries)


def scenario(home, origin):
    from molhub.config import config

    config.home_dir = home
    os.environ.update(
        MOLHUB_HOME=str(home), MOLHUB_SOURCE_BASE=origin, MOLHUB_REGISTRY_ORIGIN=origin
    )
    document = snapshot()
    assert Molhub(document).registry.snapshot() == document
    exported = home / "export.json"
    exported.write_text(json.dumps(document))
    run(
        ["node", "--input-type=module", "-e"],
        """
import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
import {Molhub} from '@molcrafts/molhub/node'
import {Molhub as Browser} from '@molcrafts/molhub'
const registry=JSON.parse(readFileSync(process.argv[1],"utf8"))
for(const hub of [new Molhub({registry}),new Browser({registry}),new Molhub()]){
  assert.deepEqual(await hub.search(),registry.entries)
}
""",
        str(exported),
    )
    denied("fallback")
    assert "registry rollback" in run(NODE, "--help")
    old = Molhub()
    assert old.snapshots.status()["source"] == "bundled"
    assert not Origin.requests
    first = json.loads(run(PY, "registry", "update"))
    assert PIN["states"]["first"].items() <= first.items()
    assert Origin.requests == [(path, None) for path in PIN["requests"]]
    denied("first")
    project = home / "project"
    project.mkdir()
    run(PY, "init", cwd=project)
    for client in (PY, NODE):
        run(client, "add", NEW, "--offline", cwd=project, missing=NEW)
        for flags in ([], ["--json"]):
            run(
                client,
                "compare",
                "polymer-tg@v1",
                "polymer-tg@v7",
                *flags,
                cwd=project,
                missing="dataset:molcrafts/polymer-tg@v1",
                MOLHUB_OFFLINE="1",
            )
    assert json.loads(run(NODE, "registry", "update")) == first
    assert Origin.requests[3:] == [(PIN["requests"][0], PIN["conditional"]["If-None-Match"])]
    Origin.revision = B
    checked = json.loads(run(PY, "registry", "status", "--check"))
    assert (
        checked["current_revision"] == B
        and checked["revision"] == A
        and checked["update_available"]
    )
    for client in (PY, NODE):
        run(client, "registry", "update", "--revision", "../bad", error="traversal")
        run(client, "registry", "rollback", B, error="absent")
        run(client, "registry", "update", error="missing_origin", MOLHUB_REGISTRY_ORIGIN="")
        run(
            client,
            "registry",
            "status",
            "--registry",
            str(home / "missing.json"),
            error="missing_file",
        )
        run(client, "info", NEW, "--files", error="unknown")
        run(client, "fetch", "qm9@v2", "--offline", error="miss")
        run(client, "--offline", "search", "--registry", origin + "/registry.json", error="remote")
        run(client, "registry", "status", "--check", error="remote", MOLHUB_OFFLINE="1")
        assert (
            PIN["states"]["remote"].items()
            <= json.loads(
                run(client, "registry", "status", "--registry", origin + "/registry.json")
            ).items()
        )
    assert len(Origin.requests) == 5
    for fault in (
        "status",
        "short",
        "gzip",
        "doi",
        "unpinned",
        "declared",
        "streamed",
        "mismatch",
        "duplicate",
        "duplicate_key",
        "malformed",
        "empty",
    ):
        Origin.fault = fault
        try:
            Molhub().snapshots.update(B)
        except SnapshotError as exc:
            assert exc.code == ERROR[fault], (fault, exc)
        else:
            raise AssertionError(fault)
        assert Molhub().snapshots.status() == first
        run(NODE, "registry", "update", "--revision", B, error=fault)
        assert json.loads(run(NODE, "registry", "status")) == first
        assert Molhub().snapshots.status() == first
    Origin.fault = ""
    assert all(header is None for path, header in Origin.requests if path.startswith("/snapshots/"))
    # Neither writer may make a malformed revision current or eligible for rollback.
    for name in ("placeholder_port", "branch_after_parent", "hf_dataset", "raw_fqdn"):
        Origin.locators = [HTTP_CASES[name]["url"]]
        for writer in (PY, NODE):
            run(writer, "registry", "update", "--revision", B, error="malformed")
            denied("first")
            run(writer, "registry", "rollback", B, "--offline", error="absent")
    Origin.locators = [case["url"] for case in HTTP_CASES.values() if "error" not in case]
    for writer, reader in ((PY, NODE), (NODE, PY)):
        isolated = {"MOLHUB_HOME": str(home / f"accepted-{writer[0]}")}
        status = json.loads(run(writer, "registry", "update", "--revision", B, **isolated))
        assert PIN["states"]["second"].items() <= status.items()
        report = run(reader, "info", NEW, "--files", "--offline", **isolated)
        assert all(url in report for url in Origin.locators), report
    Origin.locators = None
    # A broken history entry must fail before either client reports B.
    history = home / "registry" / f"committed-{B}"
    history.write_text("damaged")
    live = Molhub()
    assert live.snapshots.status() == first
    try:
        live.snapshots.update(B)
    except SnapshotError as exc:
        assert exc.code == ERROR["interrupted"]
    else:
        raise AssertionError("history conflict accepted")
    assert live.snapshots.status() == Molhub().snapshots.status() == first
    run(NODE, "registry", "update", "--revision", B, error="interrupted")
    assert json.loads(run(NODE, "registry", "status")) == first
    history.unlink()
    second = json.loads(run(NODE, "registry", "update"))
    assert PIN["states"]["second"].items() <= second.items()
    assert old.snapshots.update() == second
    assert old.resolve(NEW).title == PIN["added"]["title"]
    assert second["etag"] == '"json"' and second["fetched_at"]
    assert second["schema"] == "https://molcrafts.org/schema/molhub/registry/1"
    for query in ("forces", "10.0000/mace", " Apache-2.0 "):
        assert [m.coordinate.canonical for m in old.search(query=query)] == ["model:acme/mace@1"]
        assert run(NODE, "search", query).split()[0] == "model:acme/mace@1"
    denied("second")
    for client in (PY, NODE):
        assert "[weights] new.bin" in run(client, "info", NEW, "--files", "--offline")
    expected_path = home / "files/model/acme/new@2/weights"
    for fault in ("short_artifact", "empty_artifact"):
        Origin.fault = fault
        for client in (PY, NODE):
            run(client, "fetch", NEW, error="bad_transfer")
            assert not expected_path.exists()
            run(client, "fetch", NEW, "--offline", error="miss")
    Origin.fault = ""
    before = Origin.requests.count(("/new.bin", None))
    payload = old.fetch(NEW)["weights"]
    assert payload == expected_path and payload.read_bytes() == PIN["offline_hit"].encode()
    assert run(NODE, "fetch", NEW, "--offline").strip() == f"weights\t{payload}"
    assert Origin.requests.count(("/new.bin", None)) == before + 1
    payload.unlink()
    assert run(NODE, "fetch", NEW).strip() == f"weights\t{expected_path}"
    assert expected_path.read_bytes() == PIN["offline_hit"].encode()
    assert Origin.requests.count(("/new.bin", None)) == before + 2
    assert Molhub(offline=True).fetch(NEW) == {"weights": expected_path}
    assert Origin.requests.count(("/new.bin", None)) == before + 2
    local = home / "local.json"
    local.write_text(json.dumps(BASE))
    for client in (PY, NODE):
        assert (
            PIN["states"]["explicit"].items()
            <= json.loads(
                run(
                    client,
                    "registry",
                    "status",
                    "--registry",
                    str(local),
                    MOLHUB_REGISTRY_URL=origin,
                )
            ).items()
        )
        bad = json.loads(json.dumps(SECOND))
        bad["entries"][-1]["artifacts"][0]["filename"] = "../escape"
        unsafe = home / "unsafe.json"
        unsafe.write_text(json.dumps(bad))
        run(
            client,
            "fetch",
            NEW,
            "--offline",
            "--registry",
            str(unsafe),
            "--into",
            str(home / "out"),
            error="malformed",
        )
        assert not (home / "escape").exists()
    for client in (PY, NODE):
        selected = json.loads(run(client, "registry", "update", "--registry", str(local)))
        assert PIN["states"]["explicit"].items() <= selected.items()
        assert Molhub().snapshots.status() == second
    count = len(Origin.requests)
    run(PY, "add", NEW, "--offline", cwd=project)
    run(NODE, "add", "qm9@v2", "--offline", cwd=project)
    assert json.loads(run(PY, "registry", "rollback", A, "--offline")) == first
    for client in (PY, NODE):
        run(client, "remove", "qm9@v2", cwd=project, missing=NEW, MOLHUB_OFFLINE="1")
    assert json.loads(run(NODE, "registry", "status")) == first
    assert json.loads(run(NODE, "registry", "rollback", B, MOLHUB_OFFLINE="1")) == second
    assert Molhub().snapshots.status() == second
    assert len(Origin.requests) == count
    for client in (PY, NODE):
        assert (
            PIN["states"]["second"].items()
            <= json.loads(run(client, "registry", "update", "--revision", B)).items()
        )
        assert Origin.requests[-2:] == [
            (f"/snapshots/{B}/SOURCE_REVISION", None),
            (f"/snapshots/{B}/registry.json", None),
        ]
    # Pin into a fresh cache, acquire and rotate alias validators without
    # refetching JSON. The other SDK must see each change on disk.
    for writer, reader in ((PY, NODE), (NODE, PY)):
        isolated = {"MOLHUB_HOME": str(home / f"pin-{writer[0]}")}
        pinned = json.loads(run(writer, "registry", "update", "--revision", B, **isolated))
        for tag, modified in (
            ('"fresh"', None),
            ('"rotated"', None),
            (None, "Wed, 21 Oct 2015 07:28:00 GMT"),
        ):
            Origin.alias_etag = tag
            Origin.modified = modified
            count = len(Origin.requests)
            assert json.loads(run(writer, "registry", "update", **isolated)) == pinned
            checked = json.loads(run(reader, "registry", "status", "--check", **isolated))
            assert checked["current_revision"] == B and checked["update_available"] is False
            assert Origin.validators[-1] == (tag, modified)
            assert len(Origin.requests) == count + 2
        Origin.fault = "rotate304"
        assert json.loads(run(writer, "registry", "update", **isolated)) == pinned
        Origin.fault = ""
        run(reader, "registry", "status", "--check", **isolated)
        assert Origin.validators[-1] == ('"renewed"', None)
        other = origin.replace("127.0.0.1", "localhost")
        run(reader, "registry", "status", "--check", MOLHUB_REGISTRY_ORIGIN=other, **isolated)
        assert Origin.validators[-1] == (None, None)
        Origin.alias_etag = Origin.modified = None
    # A retained document replaced independently of the generation is not trustworthy.
    retained = home / "registry" / "snapshots" / f"{A}.json"
    replacement = home / "other.json"
    replacement.write_text(json.dumps(SECOND))
    replacement.replace(retained)
    for client in (PY, NODE):
        run(client, "registry", "rollback", A, error="interrupted")
        assert Molhub().snapshots.status()["revision"] == B
    print("Both clients passed the loopback lifecycle and denied-network checks.")


if __name__ == "__main__":
    for key in (*PIN["precedence"][1:4], "MOLHUB_OFFLINE"):
        os.environ.pop(key, None)
    with tempfile.TemporaryDirectory() as temp, HTTPServer(("127.0.0.1", 0), Origin) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            scenario(Path(temp), f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
