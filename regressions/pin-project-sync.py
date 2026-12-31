"""Check the sync vectors offline from product-10 paths and published evidence alone."""

import hashlib
import json
from pathlib import Path

import yaml

vectors = Path(__file__).resolve().parents[1] / "spec/conformance/vectors"
fixture = yaml.safe_load((vectors / "project-sync.yaml").read_text())
golden = yaml.safe_load((vectors / "project-lock.yaml").read_text())["golden"]
lock = json.loads(golden.replace("md5:" + "a" * 32, fixture["digest"]))
files = {}
for entry in lock["artifacts"]:
    for artifact in entry["manifest"]["artifacts"]:
        if artifact["role"] in entry["selected_roles"]:
            files[entry["coordinate"], artifact["role"]] = artifact
assert fixture["plan"] == [
    dict(coordinate=pin, role=role, path=f"files/{pin.replace(':', '/')}/{role}", state="planned")
    for pin, role in sorted(files)
]
for case in fixture["cases"]:
    states = []
    for key, body in zip(sorted(files), case["bodies"], strict=True):
        file = files[key]
        parent = "files/" + key[0].replace(":", "/")
        if case.get("blocked_parent") == parent:
            assert body is None
            states.append("project_io_error")
        elif body is None:
            states.append("missing")
        elif not body or file["size"] not in (None, len(body.encode())):
            states.append("size_mismatch")
        elif "digest" in file and file["digest"] != "md5:" + hashlib.md5(body.encode()).hexdigest():
            states.append("digest_mismatch")
        else:
            states.append("verified")
    assert states == case["states"]
    print(json.dumps(dict(name=case["name"], states=states)))
