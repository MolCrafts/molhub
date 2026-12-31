"""Emit the hand-authored registry vectors as JSON, independent of either SDK."""

import json
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1] / "spec/conformance/vectors"
print(
    json.dumps(
        {
            name: yaml.safe_load((root / name).read_text(encoding="utf-8"))
            for name in ("registry.yaml", "registry-snapshots.yaml", "http-locators.yaml")
        },
        sort_keys=True,
        ensure_ascii=False,
    )
)
