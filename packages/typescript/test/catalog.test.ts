import { expect, it } from "@rstest/core";
import { Molhub as Browser } from "../src/browser.js";
import { InvalidCoordinate, Molhub as Node, Registry } from "../src/node.js";
import { REGISTRY } from "./fixtures.js";

it("keeps navigation separate from byte access and pin resolution", async () => {
  let calls = 0;
  const options = {
    registry: REGISTRY,
    fetch: async () => {
      calls++;
      throw new Error("Unexpected network");
    },
  };
  const node = new Node(options);
  const id = "dataset:molcrafts/example";
  for (const hub of [new Browser(options), node]) {
    expect(await hub.versions(id)).toEqual(["v1"]);
    expect(await hub.family(id, "v1")).toMatchObject({
      basis: "override",
      head: "v1",
    });
    expect((await hub.families()).map((f) => f.family)).toEqual([id]);
    expect((await hub.compare("example@v1", `${id}@v1`)).changes).toEqual([]);
    await expect(hub.resolve(id)).rejects.toThrow(InvalidCoordinate);
  }
  await expect(node.fetch(id)).rejects.toThrow(InvalidCoordinate);
  expect(calls).toBe(0);
});

it("suggests the same ordered labels on lookup failure", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const entries = ["10", "2", "beta"].map((version) => ({
    ...entry,
    version,
    coordinate: `dataset:molcrafts/example@${version}`,
  }));
  const registry = new Registry({ entries });
  expect(() => registry.resolve("example@other")).toThrow("beta, 2, 10");
  expect(registry.resolve("example@2").version).toBe("2");
  expect(new Registry({ entries: [] }).families()).toEqual([]);
});
