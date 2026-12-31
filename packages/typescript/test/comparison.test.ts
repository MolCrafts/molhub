import { expect, it, rs } from "@rstest/core";
import { VersionComparison } from "../src/comparison.js";
import { MODEL_PROFILE, REGISTRY } from "./fixtures.js";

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

it("detaches nested profile evidence on both sides", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const a = { ...entry, kind: "model" as const, profile: MODEL_PROFILE };
  const b = {
    ...a,
    profile: { ...MODEL_PROFILE, inputs: [{ name: "new", type: "tensor" }] },
  };
  const [change] = new VersionComparison(a, b).changes;
  expect(change?.path).toEqual(["profile", "inputs"]);
  for (const evidence of [change?.before, change?.after]) {
    if (!Array.isArray(evidence)) throw new Error("Missing array evidence");
    evidence[0].name = "mutation";
  }
  expect(a.profile.inputs[0]?.name).toBe("xyz");
  expect(b.profile.inputs[0]?.name).toBe("new");
});

it("propagates role index failures on either side", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const duplicate = {
    ...entry,
    artifacts: [...entry.artifacts, ...entry.artifacts],
  };
  expect(() => new VersionComparison(duplicate, entry)).toThrow("main");
  expect(() => new VersionComparison(entry, duplicate)).toThrow("main");
});
