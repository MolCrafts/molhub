import { expect, it } from "@rstest/core";
import { Catalog } from "../src/catalog.js";
import { REGISTRY } from "./fixtures.js";

it("passes navigation and comparison arguments to the loaded catalog", async () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const id = "dataset:molcrafts/example";
  const family = {
    family: id,
    head: "v1",
    head_coordinate: entry.coordinate,
    basis: "override" as const,
    versions: [{ label: "v1", coordinate: entry.coordinate, superseded: false }],
  };
  const registry = {
    resolve: () => entry,
    search: () => [entry],
    families: () => [family],
    family: (key: string, head?: string) => (key === id && head === "v1" ? family : null),
    versions: (key: string) => (key === id ? ["v1"] : []),
    compare: (left: string | object, right: string | object) => {
      expect([left, right]).toEqual(["example@v1", entry.coordinate]);
      throw new Error("comparison refused");
    },
  };
  const catalog = new Catalog(Promise.resolve(registry));
  expect(await catalog.versions(id)).toEqual(["v1"]);
  expect(await catalog.families()).toEqual([family]);
  expect(await catalog.family(id, "v1")).toBe(family);
  await expect(catalog.compare("example@v1", entry.coordinate)).rejects.toThrow(
    "comparison refused",
  );
});
