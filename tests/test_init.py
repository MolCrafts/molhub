"""Package-level search delegates to the selected Molhub client."""

from unittest.mock import patch, sentinel

import molhub


class TestSearch:
    def test_forwards_registry_and_all_filters(self):
        filters = dict(
            kind="dataset",
            query="positions",
            namespace="lab",
            license="",
            source="https",
            format="xyz",
            inspectable="direct",
            target="energy",
            scope="graph",
            versions="head",
        )
        with patch.object(molhub, "Molhub") as client:
            result = molhub.search(registry=sentinel.registry, **filters)
            client.assert_called_once_with(sentinel.registry)
            client.return_value.search.assert_called_once_with(**filters)
            assert result is client.return_value.search.return_value

    def test_default_search_is_exhaustive(self):
        with patch.object(molhub, "Molhub") as client:
            molhub.search()
            client.assert_called_once_with(None)
            client.return_value.search.assert_called_once_with(
                kind=None,
                query=None,
                namespace=None,
                license=None,
                source=None,
                format=None,
                inspectable=None,
                target=None,
                scope=None,
                versions="all",
            )
