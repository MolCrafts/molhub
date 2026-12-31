import { spawnSync } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { type MolhubRegistry, Registry } from "@molcrafts/molhub/core";

const webRoot = path.resolve(import.meta.dirname, "..");
const repoRoot = path.resolve(webRoot, "../..");
const destinationDirectory = path.resolve(webRoot, ".generated");
const destination = path.resolve(destinationDirectory, "registry.json");

const python = process.env.MOLHUB_PYTHON ?? "uv";
const pythonArgs =
  python === "uv"
    ? [
        "run",
        "python",
        "-c",
        "from molhub.registry import Registry; import json; print(json.dumps(Registry.builtin().snapshot(), indent=2))",
      ]
    : [
        "-c",
        "from molhub.registry import Registry; import json; print(json.dumps(Registry.builtin().snapshot(), indent=2))",
      ];

const result = spawnSync(python, pythonArgs, {
  cwd: repoRoot,
  encoding: "utf8",
});
if (result.status !== 0) {
  throw new Error(
    [
      "Could not load artifacts from the molhub Python package.",
      "The Web catalog is Registry.builtin().snapshot() — there is no YAML registry to walk.",
      result.stderr?.trim() || result.stdout?.trim() || `exit ${result.status}`,
    ].join("\n"),
  );
}

const snapshot = JSON.parse(result.stdout) as MolhubRegistry;
const registry = new Registry(snapshot);

await mkdir(destinationDirectory, { recursive: true });
await writeFile(destination, `${JSON.stringify(snapshot, null, 2)}\n`, "utf8");

console.log(`Synced ${registry.entries.length} registry entries from molhub.Registry.builtin().`);
