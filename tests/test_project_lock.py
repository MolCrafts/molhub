"""Lock admission is independent of files, network and driver imports."""

from pathlib import Path

import pytest
import yaml

from molhub.project import ProjectManifest
from molhub.project_lock import LockJson, ProjectError, ProjectLock


class TestProjectLock:
    def test_inert_plugin_and_detached_views(self):
        pin = "plugin:acme/demo@1"
        profile = dict(
            kind="plugin",
            host="molhub",
            host_version=">=1",
            entry_points=["missingmodule:run"],
            capabilities=[],
            package="demo",
            permissions=[],
        )
        manifest = dict(
            coordinate=pin,
            kind="plugin",
            namespace="acme",
            name="demo",
            version="1",
            title="Demo",
            description=None,
            license=None,
            doi=None,
            targets=dict(graph_level=[], atom_level=[]),
            profile=profile,
            artifacts=[
                dict(
                    role="main",
                    filename="demo.py",
                    format=None,
                    media_type=None,
                    locators=["zenodo://1/demo.py"],
                    size=1,
                )
            ],
        )
        doc = dict(
            schema_version=1,
            registry=dict(
                schema="https://molcrafts.org/schema/molhub/registry/1", source_revision=None
            ),
            artifacts=[dict(coordinate=pin, manifest=manifest, selected_roles=["main"])],
        )
        lock = ProjectLock(doc)
        profile["entry_points"].clear()
        lock.document["artifacts"][0]["manifest"]["profile"]["entry_points"].clear()
        assert lock.document["artifacts"][0]["manifest"]["profile"]["entry_points"] == [
            "missingmodule:run"
        ]
        profile["entry_points"] = ["tool:run"]
        profile["post_install"] = "run"
        with pytest.raises(ProjectError, match="unsafe_lock"):
            ProjectLock(doc)

    def test_invalid_bytes(self):
        path = Path(__file__).parents[1] / "spec/conformance/vectors/project-lock.yaml"
        raw = yaml.safe_load(path.read_text())["golden"].encode()
        assert ProjectLock.parse(raw).to_json().encode() == raw
        bad = raw.replace(b"Molecular potential", b"Molecular \xffpotential")
        duplicate = raw.replace(b'"title":"QM9"', b'"ti\\u0074le":"bad","title":"QM9"')
        assert ProjectLock.parse(bad.decode(errors="replace")).document
        for data in (b"\xef\xbb\xbf" + raw, bad, duplicate):
            assert data != raw
            with pytest.raises(ProjectError, match="invalid_lock"):
                ProjectLock.parse(data)

    @pytest.mark.parametrize(
        "entry", [{}, False, {"artifacts": None}, {"artifacts": [{}]}, {"artifacts": []}]
    )
    def test_bad_lookup(self, entry):
        intent = ProjectManifest().add("qm9@v2")
        with pytest.raises(ProjectError, match="invalid_lock"):
            ProjectLock.resolve(intent, lambda pin: entry, None)

    def test_lookup_exception_and_absence(self):
        intent = ProjectManifest().add("qm9@v2")

        def fail(pin):
            raise KeyError(pin)

        with pytest.raises(KeyError, match="qm9"):
            ProjectLock.resolve(intent, fail, None)
        with pytest.raises(ProjectError, match="unknown_artifact"):
            ProjectLock.resolve(intent, lambda pin: None, None)


class TestLockJson:
    @pytest.mark.parametrize(
        "value",
        [
            {"db_secret": "demo"},
            {"pre_train_script": "run.py"},
            {"afterFitCommand": "run"},
            {"on_the_fly": "tool:run"},
            'config: {"DB_SECRET": "demo"}',
            {"pre_train_script_path": "train.py"},
            "checkpoint=/home/alice/models/best.pt",
            "--output=../results",
            "--password demo",
            '["train", "--token", "demo"]',
            '["--password","demo"]',
            "${DB_SECRET-demo}",
            "file:///home/me/run",
            "Training file: ../train.xyz",
            "Training file: `/home/alice/train.xyz`",
            "checkpoint=`../weights.pt`",
            "run `--token demo`",
            "`..`",
            "`db_secret` = demo",
            "`Bearer demo`",
            "'Bearer demo'",
            "run ``--password`` demo",
            "--token demo",
            "${DB_SECRET:=demo}",
            "local:///mnt/data/qm9",
            "label=db_secret=/demo",
            "Forces (kcal/mol)/Å **/tmp/results**",
            "CCSD(T)/cc-pV{T,Q]Z",
            "https://example.org/training%20set(v2)/%2e%2e/secret",
            "https://example.org/training%20set(v2)/--token%20demo",
            "https://lab.org/?url=https://data.org/set(v2)/a&dest=/home/alice/train.xyz",
            "https://lab.org/?url=https://data.org;dest=/home/alice/train.xyz",
            "https://lab.org/?url=https://data.org/set_/a **/tmp/results**",
            "https://lab.org/?url=https://data.org/set_/%2E%2E/a",
            "https://lab.org/?url=https://data.org/set_/a?%73ig=demo",
            "Method (T)/home/alice/train.xyz",
            "CCSD(T)/6-31G(d) **/tmp/results**",
            "CCSD(T)/aug-cc-pV(T+d)Z ../weights.pt",
            "CCSD(T)/CBS. 配置：password：demo",
            "CCSD(T)/CBS. 「--token」 demo",
            "CCSD(T)/CBS benchmark **/tmp/results**",
            "XYZ (Å)/kcal ../weights.pt",
            "CCSD(T)/CBS **--token demo**",
            "https://example.org/?db_%70asswd=demo",
        ],
    )
    def test_reserved_metadata(self, value):
        with pytest.raises(ProjectError) as error:
            LockJson.check(value)
        assert error.value.code == "unsafe_lock"

    @pytest.mark.parametrize("separator", "\r\n\v\f\x1c\x1d\x1e\x1f\x85\xa0\u2028\u2029\ufeff")
    def test_credential_separators(self, separator):
        for text in ("--token demo", "Bearer demo", "password = demo"):
            with pytest.raises(ProjectError, match="unsafe_lock"):
                LockJson.check(text.replace(" ", separator))

    def test_scientific_metadata(self):
        LockJson.check(
            {
                "additional_special_token": "<atom>",
                "mask_token": "[MASK]",
                "on_the_fly": False,
                "transcript": "50%Fe",
                "description": "Training file: train.xyz",
                "args": '["--mask-token","[MASK]"]',
                "example": "Input `train.xyz` with `--mask-token [MASK]`",
                "units": "Energy per atom (eV /atom)",
                "force": "Forces (kcal/mol)/Å",
                "methods": "[CCSD(T)/CBS]、CCSD(T)/cc-pV{T,Q}Z",
                "locator": "https://example.org/training%20set(v2)/weights.pt",
                "proxy": "https://lab.org/?url=https://a.org/set_/a&alt=https://b.org/a%20b(v2)/b",
                "title": "CCSD(T)/CBS benchmark and XYZ (Å)/kcal",
                "basis": "Training **file:** CCSD(T)/6-31++G(2df,p), CCSD(T)/aug-cc-pV(T+d)Z.",
            }
        )

    def test_binary64_thresholds(self):
        assert (
            LockJson.render([1e-7, 1e-6, -0.0, 1e20, 1e21, 5e-324])
            == "[1e-7,0.000001,0,100000000000000000000,1e+21,5e-324]"
        )
