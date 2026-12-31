"""Offline CLI transport regression. Run after building the Node SDK."""

from __future__ import annotations

import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from typer.testing import CliRunner

from molhub.cli import app
from molhub.manifest import Manifest
from molhub.sources.drivers import HttpsSource


class Mirror(BaseHTTPRequestHandler):
    """Serve complete HTTP responses with a short or correct artifact body."""

    calls: list[str] = []

    def do_GET(self) -> None:
        self.calls.append(self.path)
        body = b"abc" if self.path == "/short" else b"good"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    with TemporaryDirectory() as directory, HTTPServer(("127.0.0.1", 0), Mirror) as server:
        root = Path(directory)
        registry = root / "registry"
        manifest = registry / "dataset/molcrafts/example/v1.yaml"
        manifest.parent.mkdir(parents=True)
        base = f"http://127.0.0.1:{server.server_port}"
        manifest.write_text(
            f"""kind: dataset
namespace: molcrafts
name: example
version: v1
title: Example
artifacts:
  - role: main
    filename: example.xyz
    size: 4
    locators: [{base}/short, {base}/good]
""",
            encoding="utf-8",
        )
        snapshot = root / "registry.json"
        snapshot.write_text(json.dumps({"entries": [Manifest.from_path(manifest).to_entry()]}))
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            for client in ("python", "node"):
                home = root / client
                target = home / "files/dataset/molcrafts/example@v1/main"
                Mirror.calls.clear()
                args = ["fetch", "example@v1", "--registry"]
                for _ in range(2):
                    if client == "python":
                        # Register the built-in transfer driver for plain loopback HTTP.
                        with patch.object(HttpsSource, "scheme", "http"):
                            result = CliRunner().invoke(
                                app, [*args, str(registry), "--home", str(home)]
                            )
                        assert result.exit_code == 0, result.output
                        output = result.stdout
                    else:
                        output = subprocess.check_output(
                            ["node", "packages/typescript/dist/cli.js", *args, str(snapshot)],
                            env={**os.environ, "MOLHUB_HOME": str(home)},
                            text=True,
                            timeout=20,
                        )
                    assert output == f"main\t{target}\n", output
                    assert target.read_bytes() == b"good"
                    assert Mirror.calls == ["/short", "/good"], Mirror.calls
                    assert [file for file in home.rglob("*") if file.is_file()] == [target]
        finally:
            server.shutdown()
            thread.join()
