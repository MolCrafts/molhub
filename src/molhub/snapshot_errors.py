"""Machine-readable registry and offline failures."""


class SnapshotError(Exception):
    """Lifecycle failure with a stable conformance code."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)
