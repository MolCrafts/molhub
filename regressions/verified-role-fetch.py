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
from molhub.sources import BlobStore, Drivers, Fetcher
from molhub.sources.drivers import FigshareSource, HttpsSource, ZenodoSource


class Mirror(BaseHTTPRequestHandler):
    """Serve complete HTTP responses with a short or correct artifact body."""

    calls: list[str] = []

    def do_GET(self) -> None:
        self.calls.append(self.path)
        if self.path in ("/records/12", "/articles/12/versions/1"):
            files = []
            for name, size in (("empty", 0), ("good", 4.0)):
                url = f"http://127.0.0.1:{self.server.server_address[1]}/{name}"
                files.append(
                    {
                        "key": name,
                        "name": name,
                        "size": size,
                        "links": {"self": url},
                        "download_url": url,
                    }
                )
            body = json.dumps({"files": files}).encode()
        else:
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
            # Requesting the invalid entry must fall back before its body is read.
            sources = Drivers.of(ZenodoSource(api_base=base), FigshareSource(api_base=base))
            fetcher = Fetcher(drivers=sources, blobs=BlobStore(root / "python"))
            for prefix, endpoint in (
                ("zenodo://12", "/records/12"),
                ("figshare://12/v1", "/articles/12/versions/1"),
            ):
                locators = [f"{prefix}/empty", f"{prefix}/good"]
                key = prefix.split(":")[0]
                Mirror.calls.clear()
                result = fetcher.fetch(locators, key, size=4.0)
                assert result.read_bytes() == b"good"
                assert Mirror.calls == [endpoint, endpoint, "/good"], Mirror.calls
                Mirror.calls.clear()
                subprocess.run(
                    [
                        "node",
                        "--input-type=module",
                        "-e",
                        """
import { Fetcher, Sources, ZenodoSource, FigshareSource } from "./packages/typescript/dist/node.js";
const [base, key, ...locators] = process.argv.slice(1);
const sources = new Sources([new ZenodoSource(base), new FigshareSource(base)]);
await new Fetcher({ sources }).fetch(locators, key, null, 4.0);
""",
                        base,
                        key,
                        *locators,
                    ],
                    env={**os.environ, "MOLHUB_HOME": str(root / "node")},
                    check=True,
                    timeout=20,
                )
                assert (root / "node" / "files" / key).read_bytes() == b"good"
                assert Mirror.calls == [endpoint, endpoint, "/good"], Mirror.calls
        finally:
            server.shutdown()
            thread.join()
