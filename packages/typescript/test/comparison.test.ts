import { expect, it, rs } from "@rstest/core";
import { VersionComparison } from "../src/comparison.js";
import { REGISTRY } from "./fixtures.js";

rs.mock("../src/manifest.js", () => ({
  artifactsByRole: (entry: { artifacts: unknown[] }) => {
    if (entry.artifacts.length > 1) throw new Error("role index rejected main");
    return new Map();
  },
  compareCodePoints: rs.fn(),
}));

it("preserves whitespace and ordered target arrays", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const a = {
    ...entry,
    license: "",
    description: "",
    targets: { graph_level: ["a", "b"], atom_level: [] },
  };
  const b = {
    ...a,
    coordinate: "dataset:molcrafts/example@v2",
    version: "v2",
    license: " ",
    description: null,
    targets: { graph_level: ["b", "a"], atom_level: [] },
  };
  expect(new VersionComparison(a, b).changes).toEqual([
    { path: ["license"], operation: "added", before: null, after: " " },
    {
      path: ["targets", "graph_level"],
      operation: "changed",
      before: ["a", "b"],
      after: ["b", "a"],
    },
  ]);
});

it("propagates role index failures on either side", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const duplicate = { ...entry, artifacts: [...entry.artifacts, ...entry.artifacts] };
  expect(() => new VersionComparison(duplicate, entry)).toThrow("main");
  expect(() => new VersionComparison(entry, duplicate)).toThrow("main");
});
