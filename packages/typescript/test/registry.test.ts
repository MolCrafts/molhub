import { expect, it, rs } from "@rstest/core";
import * as manifest from "../src/manifest.js";
import { Registry } from "../src/registry.js";
import { REGISTRY } from "./fixtures.js";

rs.mock("../src/manifest.js", () => ({
  artifactsByRole: rs.fn(() => {
    throw new Error("duplicate evidence");
  }),
  compareCodePoints: rs.fn(),
}));

it("propagates a role indexing failure at aggregate admission", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const duplicate = {
    ...entry,
    artifacts: [...entry.artifacts, ...entry.artifacts],
  };
  expect(() => new Registry({ entries: [duplicate] })).toThrow("duplicate evidence");
  expect(manifest.artifactsByRole).toHaveBeenCalledWith(duplicate);
});

it("requires a target for a scoped search", () => {
  expect(() => new Registry({ entries: [] }).search({ scope: "atom" })).toThrow("target");
});

it("has no families for an empty registry", () => {
  expect(new Registry({ entries: [] }).families()).toEqual([]);
});
