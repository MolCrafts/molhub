"""Offline product-10 oracle. Run with Python 3.12 and Node, without either SDK."""

import json
import subprocess
import tomllib
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import yaml
from jsonschema import Draft202012Validator

SPEC = Path(__file__).resolve().parents[1] / "spec"
DATA = yaml.safe_load((SPEC / "conformance/vectors/project-lock.yaml").read_text())
REGISTRY = yaml.safe_load((SPEC / "registry.schema.yaml").read_text())
LOCK = Draft202012Validator(yaml.safe_load((SPEC / "project-lock.schema.yaml").read_text()))


def canonical(value):
    # Python supplies scalar order, Node supplies only ECMAScript scalar spelling.
    scalars = []

    def collect(item):
        if isinstance(item, dict):
            for key in sorted(item):
                scalars.append(key)
                collect(item[key])
        elif isinstance(item, list):
            for child in item:
                collect(child)
        else:
            scalars.append(item)

    collect(value)
    encoded = iter(
        json.loads(
            subprocess.check_output(
                [
                    "node",
                    "-e",
                    "console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(x=>JSON.stringify(x))))",
                ],
                input=json.dumps(scalars).encode(),
            )
        )
    )

    def render(item):
        if isinstance(item, dict):
            return (
                "{"
                + ",".join(next(encoded) + ":" + render(item[key]) for key in sorted(item))
                + "}"
            )
        if isinstance(item, list):
            return "[" + ",".join(render(child) for child in item) + "]"
        return next(encoded)

    return render(value) + "\n"


def selection():
    registry = json.loads(DATA["registry_json"])
    Draft202012Validator(REGISTRY).validate(registry)
    requested = {
        row["coordinate"]: row.get("roles") for row in tomllib.loads(DATA["intent"])["artifacts"]
    }
    rows = []
    for entry in registry["entries"]:
        pin = entry["coordinate"]
        files = entry["artifacts"]
        roles = sorted(requested.pop(pin) or [file["role"] for file in files])
        for file in files:
            if file["digest"] is None:
                del file["digest"]
        rows.append(dict(coordinate=pin, selected_roles=roles, manifest=entry))
    assert not requested
    doc = dict(
        schema_version=1,
        registry=dict(schema=REGISTRY["$id"], source_revision=None),
        artifacts=rows,
    )
    LOCK.validate(doc)
    return doc


def distinct(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def violation(text):
    try:
        doc = json.loads(text, object_pairs_hook=distinct)
        json.dumps(doc, allow_nan=False, ensure_ascii=False).encode()
    except ValueError:
        return "invalid_lock"
    if not LOCK.is_valid(doc):
        return "invalid_lock"
    for row in doc["artifacts"]:
        entry = row["manifest"]
        if entry["namespace"].lower() == "aux" or entry["version"].endswith("."):
            return "unsafe_lock"
        names = [a["role"] for a in entry["artifacts"]]
        if names != sorted(set(names)):
            return "invalid_lock"
        if len({name.casefold() for name in names}) != len(names):
            return "unsafe_lock"
        roles = row["selected_roles"]
        profile = entry.get("profile", {})
        if roles != sorted(roles) or (set(roles) | set(profile.get("checkpoint_roles", []))) - set(
            names
        ):
            return "invalid_lock"
        if {
            "db_secret",
            "serviceSecret",
            "db_passwd",
            "pre_train_script",
            "pre_train_script_path",
            "post-fit-script-path",
            "preTrainScriptPath",
            "afterFitCommand",
            "pre_train_cmd",
            "auth_key",
            "s3_secret_key",
            "azure_storage_account_key",
            "on_sanity_check_start",
            "on_optimizer_step",
            "on_evaluate",
            "on_log",
            "on_predict_end",
            "onCustomEvent",
            "aws_session_token",
            "hf_hub_token",
            "huggingface_token",
            "wandb_token",
            "init_hook",
            "on_train_start",
            "on_save_checkpoint",
            "training_callback",
            "api_token",
            "post_install",
            "entry_points",
            "aws_secret_access_key",
            "on_load",
        } & profile.get("hyperparameters", {}).keys():
            return "unsafe_lock"
        for value in [
            entry["title"],
            entry["description"],
            *profile.get("hyperparameters", {}).values(),
        ]:
            if isinstance(value, str) and any(
                name in unquote(value)
                for name in (
                    "checkpoint=/home/alice/models/best.pt",
                    "--output=../results",
                    "trainer --output '../results'",
                    'checkpoint="/home/alice/best.pt"',
                    "--output=C:\\models\\best.pt",
                    "redirect to /tmp/checkpoint",
                    '["train", "--token", "demo"]',
                    '["train","--password","demo"]',
                    "['train', '--api-key', 'demo']",
                    "${DB_SECRET-demo}",
                    "${PASSWORD=demo}",
                    "/home/alice/train.xyz",
                    "../train.xyz",
                    "../weights.pt",
                    "CCSD(T)/cc-pV[D,T}Z",
                    "runs/..",
                    "``--password`` demo",
                    "`db_secret` = demo",
                    "Bearer demo",
                    "'Bearer' demo",
                    "file:train.xyz",
                    "/tmp/results",
                    "**--api-key** demo",
                    "「--token」 demo",
                    "--token「demo」",
                    "--token，demo",
                    "Bearer『demo』",
                    "password：demo",
                    "「--token」\u0085demo",
                    "--token\u0085demo",
                    "Bearer\u0085demo",
                    "password\u0085=\u0085demo",
                    "**--api-key**\u2028demo",
                    "--token demo",
                    "--password demo",
                    "train --api-key 'demo'",
                    "${DB_SECRET:=demo}",
                    "${TOKEN:-demo}",
                    "access_key=",
                    "password=",
                    "db_secret=",
                    "DB_SECRET :",
                    "pre_train_script=",
                    "s3_secret_key =",
                    "token=",
                    "X-Amz-Signature=",
                )
            ):
                return "unsafe_lock"
        for file in entry["artifacts"]:
            if file["filename"].lower() == "aux":
                return "unsafe_lock"
            if any(c in unquote(file[k]) for k in ("filename", "role") for c in "/\\:"):
                return "unsafe_lock"
            for url in file["locators"]:
                if url.startswith("zenodo://") and not url.split("/")[2].isdigit():
                    return "invalid_lock"
                if url.startswith("local:///"):
                    return "unsafe_lock"
                parsed = urlsplit(url)
                if parsed.username is not None or url != url.strip():
                    return "unsafe_lock"
                for key, value in parse_qsl(parsed.query):
                    if key in {"access_key", "token", "X-Amz-Signature"} or value.startswith("/"):
                        return "unsafe_lock"
                    nested = urlsplit(value)
                    if ".." in nested.path.split("/") or "X-Amz-Signature" in dict(
                        parse_qsl(nested.query)
                    ):
                        return "unsafe_lock"
    raise AssertionError("missing negative control")


def check(case, doc):
    golden = DATA["golden"]
    revision = case.get("revision")
    text = golden
    if revision:
        text = text.replace('"source_revision":null', '"source_revision":"' + revision + '"')
    if "old" in case:
        assert case["old"] in text
        text = text.replace(case["old"], case["new"], 1)
    match case["action"]:
        case "generate":
            expected = {**doc, "registry": {**doc["registry"], "source_revision": revision}}
            assert canonical(expected) == text
            return text
        case "status":
            paths = [
                {
                    "path": "files/" + r["coordinate"].replace(":", "/") + "/" + role,
                    "state": "missing",
                }
                for r in doc["artifacts"]
                for role in r["selected_roles"]
            ]
            assert DATA["status"] == dict(
                intent_present=True,
                lock_present=True,
                registry_available=True,
                locked_revision=None,
                available_revision="a" * 40,
                revision_changed=True,
                added=[],
                removed=[],
                roles_changed=[],
                missing=[],
                unresolved=[],
                missing_roles=[],
                drift=[],
                cache=paths,
            )
            return DATA["status"]
        case "precedence":
            assert violation(golden.replace(case["old"], case["new"])) == "unsafe_lock"
            entries = {
                entry["coordinate"]: entry for entry in json.loads(DATA["registry_json"])["entries"]
            }
            intent = tomllib.loads(DATA["intent"].replace(case["missing"], "absent"))
            for row in sorted(intent["artifacts"], key=lambda row: row["coordinate"]):
                entry = entries.get(row["coordinate"])
                if not entry:
                    return "unknown_artifact"
                if set(row.get("roles", [])) - {f["role"] for f in entry["artifacts"]}:
                    return "unknown_role"
            raise AssertionError("Expected an unresolved selection")
        case "admission":
            text = golden.replace(case["old"], case["new"])
            if "error" in case:
                if "source_error" in case:
                    profile = json.loads(text)["artifacts"][1]["manifest"]["profile"]
                    try:
                        json.dumps(profile, ensure_ascii=False).encode()
                    except UnicodeError:
                        assert case["source_error"] == "invalid_profile"
                    else:
                        assert case["source_error"] == "invalid_registry"
                return violation(text)
            expected = json.loads(text)
            LOCK.validate(expected)
            assert canonical(expected) == text
            return text
        case "parse":
            return violation(text)
        case "transition":
            changed = json.loads(text)
            LOCK.validate(changed)
            before, after = json.loads(golden)["artifacts"], changed["artifacts"]
            if any(
                json.dumps(a["manifest"]) != json.dumps(b["manifest"])
                for a, b in zip(before, after, strict=True)
            ):
                return "registry_drift"
            if revision and not case["refresh"]:
                return "refresh_required" if before != after else False
            return text != golden
        case "interrupt":
            assert type(case["after"]) is bool
            return "project_io_error"
        case _:
            raise AssertionError(case)


if __name__ == "__main__":
    document = selection()
    for item in DATA["cases"]:
        result = check(item, document)
        if "error" in item:
            assert result == item["error"], item
        if "write" in item:
            assert result is item["write"], item
        print(json.dumps({"name": item["name"], "expect": result}, ensure_ascii=False))
