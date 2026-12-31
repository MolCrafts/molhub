"""Lock admission is independent of files, network and driver imports."""

import pytest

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

    @pytest.mark.parametrize("text", [b"\xff", b"\xef\xbb\xbf{}", b'{"a":1,"\\u0061":2}'])
    def test_invalid_bytes(self, text):
        with pytest.raises(ProjectError, match="invalid_lock"):
            ProjectLock.parse(text)


class TestLockJson:
    def test_binary64_thresholds(self):
        assert (
            LockJson.render([1e-7, 1e-6, -0.0, 1e20, 1e21, 5e-324])
            == "[1e-7,0.000001,0,100000000000000000000,1e+21,5e-324]"
        )
