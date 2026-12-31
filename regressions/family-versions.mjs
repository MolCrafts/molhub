// Public clients, called by family-versions.py with its local aggregate.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Molhub as Browser } from "@molcrafts/molhub";
import {
  Coordinate,
  InvalidManifest,
  Molhub as Node,
  Registry,
  VersionComparison,
} from "@molcrafts/molhub/node";

const document = JSON.parse(readFileSync(process.argv[2], "utf8"));
const expected = JSON.parse(process.argv[3]);
let calls = 0;
const options = {
  registry: document,
  fetch: async () => {
    calls++;
    throw new Error("Unexpected network access");
  },
};
const node = new Node(options);
const id = "dataset:molcrafts/a";
for (const client of [new Browser(options), node]) {
  assert.deepEqual(await client.versions(id), [
    "beta",
    "01",
    "1.2",
    "1.10",
    "2",
    "v2",
    "10",
    "v10",
  ]);
  assert.equal((await client.family(id, "2")).basis, "override");
  assert.equal((await client.families())[0].head_coordinate, `${id}@v10`);
  assert.equal((await client.resolve("a@2")).coordinate, `${id}@2`);
  await assert.rejects(client.family("model:lab/absent", "2"), {
    code: "unknown_artifact",
  });
  await assert.rejects(client.resolve(id), { code: "invalid_coordinate" });
  await assert.rejects(client.resolve("a@missing"), /beta, 01, 1\.2, 1\.10, 2, v2, 10, v10/);

  const entries = structuredClone(document.entries);
  const diff = await client.compare("a@2", "a@10");
  for (const change of diff.changes) {
    for (const value of [change.before, change.after]) {
      if (Array.isArray(value)) value.push("mutation");
      else if (value?.locators) {
        value.filename = "mutated";
        value.locators.reverse();
      }
    }
  }
  assert.deepEqual({ ...(await client.compare("a@2", "a@10")) }, expected);
  assert.deepEqual(document.entries, entries);
  const file = (await client.resolve("a@2")).artifacts[0];
  assert.deepEqual(file.locators, ["zenodo://1/a.bin", "zenodo://2/a.bin"]);
}
await assert.rejects(node.fetch(id), { code: "invalid_coordinate" });
const discovery = {
  ...options,
  registry: JSON.parse(readFileSync(process.argv[4], "utf8")),
};
for (const client of [new Browser(discovery), new Node(discovery)]) {
  for (const test of JSON.parse(process.argv[5])) {
    if (test.action === "search") {
      const pins = await client.search(test.filters);
      assert.deepEqual(
        pins.map((entry) => entry.coordinate),
        test.expect,
        test.name,
      );
    } else {
      const comparison = await client.compare(test.left, test.right);
      assert.deepEqual({ ...comparison }, test.expect, test.name);
    }
  }
}
assert.equal(calls, 0);
const registry = new Registry(document);
assert.deepEqual(registry.compare(Coordinate.parse("a@2"), "a@2").changes, []);

const [first] = document.entries;
const duplicate = {
  ...first,
  artifacts: [{ ...first.artifacts[0], filename: "alternate.bin" }, ...first.artifacts],
};
assert.throws(() => new Registry({ entries: [duplicate] }), InvalidManifest);

assert.throws(() => new VersionComparison(duplicate, first), InvalidManifest);
assert.throws(() => new VersionComparison(first, duplicate), InvalidManifest);
