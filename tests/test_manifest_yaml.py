"""Raw scalar interpretation at the manifest boundary."""

import yaml

from molhub.manifest_yaml import ManifestLoader


class TestManifestLoader:
    def test_core_spellings(self):
        values = yaml.load(
            '[on, yes, NO, true, false, 012, 0o12, 1e-3, 2026-01-01, "1", 1:20, 1_000]',
            Loader=ManifestLoader,
        )
        assert values == [
            "on",
            "yes",
            "NO",
            True,
            False,
            12,
            10,
            0.001,
            "2026-01-01",
            "1",
            "1:20",
            "1_000",
        ]
