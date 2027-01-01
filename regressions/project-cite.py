"""Compare both installed CLI surfaces with independent offline citation goldens."""

import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CASES = yaml.safe_load((ROOT / "spec/conformance/vectors/project-cite.yaml").read_text())["cases"]


def check(root, command):
    root.mkdir()
    lock = root / "molhub.lock"
    env = dict(
        os.environ,
        MOLHUB_HOME=str(root / "home"),
        MOLHUB_REGISTRY="http://127.0.0.1:1/",
        PYTHONPATH=str(root.parent) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        NODE_OPTIONS=f"--require={root.parent / 'deny.cjs'}",
    )
    for case in [*CASES, dict(name="directory", expect={"error": "project_io_error"})]:
        if case["name"] == "directory":
            lock.unlink(missing_ok=True)
            lock.mkdir()
        elif case["input"] is None:
            lock.unlink(missing_ok=True)
        else:
            lock.write_bytes(case["input"].encode())
        expected = case["expect"]
        formats = (
            [case.get("format")]
            if "error" in expected and "forbidden" not in case
            else [None, "plain", "bibtex", "csl-json"]
        )
        for fmt in formats:
            args = [*command, "cite"]
            if fmt is not None:
                args.extend(["--format", fmt])
            run = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=30)
            assert b"guard active" in run.stderr and b"network attempt" not in run.stderr, run
            if "error" in expected:
                assert run.returncode and not run.stdout, run
                if "forbidden" in case:
                    assert case["forbidden"].encode() not in run.stderr, run
                assert run.stderr.splitlines()[1].split(b":")[0] == expected["error"].encode(), run
            else:
                assert run.returncode == 0 and run.stdout == expected[fmt or "plain"].encode(), run
        assert not (root / "home").exists()


with tempfile.TemporaryDirectory() as folder:
    base = Path(folder)
    (base / "sitecustomize.py").write_text("""
import sys
def deny(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        print("network attempt", file=sys.stderr)
        raise RuntimeError(event)
sys.addaudithook(deny)
print("guard active", file=sys.stderr)
""")
    (base / "deny.cjs").write_text("""
global.fetch = require("node:net").Socket.prototype.connect = () => {
  console.error("network attempt");
  throw Error("offline");
};
console.error("guard active");
""")
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(check, base / "python", ["molhub"]),
            pool.submit(
                check, base / "node", ["node", str(ROOT / "packages/typescript/dist/cli.js")]
            ),
        ]
        for future in futures:
            future.result()
print("Citation CLI bytes and error codes match. No network attempts.")
