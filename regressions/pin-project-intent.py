"""Check and emit the product-10 intent goldens offline, without either SDK."""

import json
import tomllib
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
spec = ROOT / ".claude/specs/molhub-product-10-reproducible-projects.md"
example = spec.read_text().split("```toml\n", 1)[1].split("```", 1)[0]
vectors = yaml.safe_load((ROOT / "spec/conformance/vectors/project_intent.yaml").read_text())
validator = Draft202012Validator(
    yaml.safe_load((ROOT / "spec/project-intent.schema.yaml").read_text())
)
assert vectors["cases"][0]["input"] == example
entries = tomllib.loads(example)["artifacts"]
for entry in entries:
    entry["roles"].sort()
assert vectors["cases"][0]["expect"]["entries"] == sorted(entries, key=lambda e: e["coordinate"])
for case in vectors["cases"]:
    expected = case["expect"]
    if "error" not in expected:
        text = expected["toml"]
        doc = tomllib.loads(text)
        validator.validate(doc)
        assert doc.get("artifacts", []) == expected["entries"]
        pins = [entry["coordinate"] for entry in expected["entries"]]
        assert pins == sorted(set(pins))
        assert text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text
        for entry in expected["entries"]:
            assert entry["roles"] == sorted(set(entry["roles"]))
            assert set(entry["roles"]) <= set(vectors["roles"][entry["coordinate"]])
    print(json.dumps({"name": case["name"], "expect": expected}, ensure_ascii=False))
