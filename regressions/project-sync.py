"""Exercise both installed CLIs against a counting loopback source and a shared cache."""

import json
import os
import subprocess
import tempfile
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread

import yaml

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "spec/conformance/vectors"
DATA = yaml.safe_load((VECTORS / "project-lock.yaml").read_text())
SYNC = yaml.safe_load((VECTORS / "project-sync.yaml").read_text())
COMMANDS = (["molhub"], ["node", str(ROOT / "packages/typescript/dist/cli.js")])
BODIES = {
    "accepted": b"abc",
    "digest": b"bad",
    "size": b"abc",
    "truncated": b"abc",
    "valid": b"abc",
    "weights": b"model",
}
WIRE_TARGET = "%E6%95%B0%E6%8D%AE%20(1).xyz?name=%E6%B0%B4&n=1+2%2B3"
FAILURES = {"accepted", "digest", "size", "truncated"}


class Source(BaseHTTPRequestHandler):
    calls = Counter()
    active = peak = 0
    gate = Event()
    guard = Lock()
    repair = False

    def do_GET(self):
        role = self.path[1:]
        with Source.guard:
            Source.calls[role] += 1
            Source.active += 1
            Source.peak = max(Source.peak, Source.active)
            if Source.active == 4:
                Source.gate.set()
        try:
            Source.gate.wait(3)
            if role == "broken":
                self.connection.sendall(b"broken response\r\n")
                return
            body = b"abc" if role == WIRE_TARGET else BODIES.get(role, b"")
            if Source.repair and role in FAILURES:
                body = b"abcd" if role == "size" else b"abc"
            self.send_response(202 if role == "accepted" and not Source.repair else 200)
            truncated = role == "truncated" and not Source.repair
            self.send_header("Content-Length", str(len(body) + int(truncated)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            with Source.guard:
                Source.active -= 1

    do_HEAD = do_GET


def workflow(root, command, peer, url):
    root.mkdir()
    home = root / "home"
    lock = root / "molhub.lock"
    env = {
        **os.environ,
        "MOLHUB_HOME": str(home),
        "MOLHUB_REGISTRY_URL": url + "/registry",
        "MOLHUB_OFFLINE": "0",
    }

    def run(cli, *args, error=None, states=None):
        result = subprocess.run(
            [*cli, *args, "--json"], capture_output=True, cwd=root, env=env, timeout=20
        )
        failed = error is not None or bool(states and set(states.values()) - {"verified"})
        assert result.returncode == int(failed), result
        if error:
            assert not result.stdout, result
            assert json.loads(result.stderr) == {"error": error}, result
            return
        expected = [{**row, "state": states.get(row["role"], "verified")} for row in plan]
        assert (
            result.stdout
            == (json.dumps(expected, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        ), result
        assert not result.stderr, result

    Source.calls.clear()
    Source.gate.clear()
    Source.peak = 0
    Source.repair = False
    run(command, "verify", error="lock_missing")
    document = json.loads(DATA["golden"])
    dataset, model = document["artifacts"]
    dataset["selected_roles"] = sorted(set(BODIES) - {"weights"})
    main = dataset["manifest"]["artifacts"][0]
    files = []
    for role in dataset["selected_roles"]:
        item = {
            **main,
            "role": role,
            "locators": [url + "/" + role],
            "size": 4 if role == "size" else 3,
        }
        if role != "size":
            item["digest"] = SYNC["digest"]
        files.append(item)
    dataset["manifest"]["artifacts"] = files
    model["manifest"]["artifacts"][1]["locators"] = [url + "/weights"]
    text = json.dumps(document)
    plan = [
        dict(
            coordinate=row["coordinate"],
            role=role,
            path="files/" + row["coordinate"].replace(":", "/") + "/" + role,
        )
        for row in document["artifacts"]
        for role in row["selected_roles"]
    ]
    lock.write_text(text.replace("config.json", "../config.json"))
    run(command, "sync", error="unsafe_lock")
    lock.write_text(text.replace('"accepted"', '"DIGEST"'))
    run(command, "sync", error="unsafe_lock")
    lock.write_text(text)
    outside = root / "outside"
    outside.mkdir()
    (root / "cache").symlink_to(outside)
    run(command, "sync", "--home", "new/../cache", error="unsafe_destination")
    assert not (root / "new").exists()
    assert not list(outside.iterdir()) and not Source.calls
    out = root / "out"
    out.mkdir()
    (out / "model").symlink_to(outside)
    run(command, "sync", "--into", "out", error="unsafe_destination")
    run(command, "sync", "--into", "../elsewhere", error="unsafe_destination")
    assert not home.exists() and not Source.calls and not list(outside.iterdir())
    run(command, "sync", "--into", str(home / "files"), error="unsafe_destination")
    conflict = "tree/dataset/molcrafts/qm9@v2/accepted"
    run(command, "sync", "--home", conflict, "--into", "tree", error="unsafe_destination")
    assert not (root / "tree").exists()
    home.mkdir()
    (home / "tmp").symlink_to(outside)
    run(command, "sync", error="unsafe_destination")
    (home / "tmp").unlink()
    (home / "files").symlink_to(outside)
    run(command, "sync", error="unsafe_destination")
    (home / "files").unlink()
    assert not Source.calls and not list(outside.iterdir())
    cached = {row["role"]: home / row["path"] for row in plan}
    cached["digest"].parent.mkdir(parents=True)
    cached["digest"].write_bytes(b"old")
    run(command, "sync", states=dict.fromkeys(FAILURES, "all_locators_failed"))
    assert Source.peak == 4 and Source.calls == Counter(BODIES.keys()), Source.calls
    assert cached["digest"].read_bytes() == b"old"
    assert all(not cached[r].exists() for r in FAILURES - {"digest"})
    assert not list((home / "tmp").iterdir())
    for role in ("valid", "weights"):
        assert cached[role].read_bytes() == BODIES[role]
    before = Source.calls.copy()
    failures = {**dict.fromkeys(FAILURES, "missing"), "digest": "digest_mismatch"}
    # Inability to stage is local to roles needing a transfer. The size-only
    # and digest-checked cache hits must still be copied without any requests.
    staging = home / "tmp"
    staging.rmdir()
    staging.write_bytes(b"stale")
    run(command, "sync", "--into", "warm", states=dict.fromkeys(FAILURES, "project_io_error"))
    run(command, "verify", states=failures)
    run(command, "sync", "--offline", states=failures)
    assert Source.calls == before and staging.read_bytes() == b"stale"
    assert cached["digest"].read_bytes() == b"old"
    assert {
        p.relative_to(root / "warm").as_posix(): p.read_bytes()
        for p in (root / "warm").rglob("*")
        if p.is_file()
    } == {
        "dataset/molcrafts/qm9@v2/valid": b"abc",
        "model/acme/mace@1/weights": b"model",
    }
    staging.unlink()
    cached["accepted"].mkdir()
    run(peer, "verify", states={**failures, "accepted": "project_io_error"})
    cached["accepted"].rmdir()
    run(peer, "verify", states=failures)
    run(command, "sync", "--offline", states=failures)
    assert Source.calls == before
    run(command, "sync", "--offline", "--into", "", error="unsafe_destination")
    assert not (root / "dataset").exists() and not (root / "model").exists()

    # A broken parent affects only its own selection. Keep earlier copies
    # where verification failed and still publish the independent good role.
    model_dir = cached["weights"].parent
    cached["weights"].unlink()
    model_dir.rmdir()
    model_dir.write_bytes(b"stale")
    partial = root / "partial/dataset/molcrafts/qm9@v2"
    partial.mkdir(parents=True)
    (partial / "digest").write_bytes(b"prior")
    mixed = {**failures, "weights": "project_io_error"}
    run(command, "verify", states=mixed)
    run(command, "sync", "--offline", "--into", "partial", states=mixed)
    assert (partial / "digest").read_bytes() == b"prior"
    assert (partial / "valid").read_bytes() == b"abc"
    assert model_dir.read_bytes() == b"stale" and Source.calls == before
    model_dir.unlink()
    model_dir.mkdir()
    cached["weights"].write_bytes(BODIES["weights"])

    Source.repair = True
    run(command, "sync", states={})
    assert Source.calls == before + Counter(FAILURES)
    before = Source.calls.copy()
    run(peer, "sync", states={})
    run(peer, "verify", states={})
    run(peer, "sync", "--offline", "--into", "reproduced", states={})
    assert Source.calls == before and lock.read_text() == text
    for row in plan:
        role = row["role"]
        copy = root / "reproduced" / row["path"].removeprefix("files/")
        assert (
            copy.read_bytes()
            == cached[role].read_bytes()
            == {"weights": b"model", "size": b"abcd"}.get(role, b"abc")
        )
        assert not copy.samefile(cached[role])
    assert len([p for p in (root / "reproduced").rglob("*") if p.is_file()]) == len(plan)

    # Use native and pre-escaped targets in the same request. Failures on
    # malformed wire responses should advance to the next published mirror.
    unicode_url = url + "/数据%20(1).xyz?name=水&n=1+2%2B3"
    for mirrors, expected_calls, states in [
        ([unicode_url, url + "/valid"], [WIRE_TARGET], {}),
        ([url + "/broken", unicode_url], ["broken", WIRE_TARGET], {}),
        (
            [url + "/broken", url + "/absent"],
            ["broken", "absent"],
            {"accepted": "all_locators_failed"},
        ),
    ]:
        assert files[0]["role"] == "accepted"
        files[0]["locators"] = mirrors
        lock.write_text(json.dumps(document))
        cached["accepted"].write_bytes(b"old")
        before = Source.calls.copy()
        run(command, "sync", states=states)
        assert Source.calls == before + Counter(expected_calls), Source.calls
        assert cached["accepted"].read_bytes() == (b"old" if states else b"abc")
        assert not list((home / "tmp").iterdir())
        assert json.loads(lock.read_bytes()) == document

    # Both CLIs read the same four files and lock. Run this symmetric check once.
    if command == COMMANDS[0]:
        Source.calls.clear()
        plan = SYNC["plan"]
        warm = root / "shared"
        env["MOLHUB_HOME"] = str(warm)
        expected = {}
        for row, body in zip(plan, SYNC["cases"][0]["bodies"], strict=True):
            cached_file = warm / row["path"]
            cached_file.parent.mkdir(parents=True, exist_ok=True)
            cached_file.write_bytes(body.encode())
            expected[row["path"].removeprefix("files/")] = body.encode()
        golden = DATA["golden"].replace("md5:" + "a" * 32, SYNC["digest"])
        golden = golden.replace('"zenodo://2/qm9.xyz","https://example.org/qm9"', f'"{url}/qm9"')
        proxies = [case for case in DATA["cases"] if case["name"].startswith("proxy ")]
        assert len(proxies) == 8
        for index, case in enumerate(proxies):
            locator = case["new"].replace("https://lab.example.org", url)
            text = golden.replace(case["old"], locator)
            lock.write_text(text)
            for cli in COMMANDS:
                target = root / f"proxy-{index}-{cli[0]}"
                error = case.get("error")
                run(cli, "verify", error=error, states={})
                run(cli, "sync", "--offline", "--into", str(target), error=error, states={})
                if error:
                    assert error == "unsafe_lock" and not target.exists()
                else:
                    assert {
                        path.relative_to(target).as_posix(): path.read_bytes()
                        for path in target.rglob("*")
                        if path.is_file()
                    } == expected
                assert lock.read_text() == text and not Source.calls
        assert {
            path.relative_to(warm / "files").as_posix(): path.read_bytes()
            for path in warm.rglob("*")
            if path.is_file()
        } == expected


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        for i, cli in enumerate(COMMANDS):
            workflow(
                Path(tmp) / str(i), cli, COMMANDS[1 - i], f"http://127.0.0.1:{server.server_port}"
            )
    finally:
        server.shutdown()
