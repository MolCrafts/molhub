import { expect, it } from "@rstest/core";
import { InvalidManifest } from "../src/errors.js";
import { Registry } from "../src/registry.js";
import { REGISTRY } from "./fixtures.js";

it("rejects duplicate roles when admitting an aggregate", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const duplicate = { ...entry, artifacts: [...entry.artifacts, ...entry.artifacts] };
  expect(() => new Registry({ entries: [duplicate] })).toThrow(InvalidManifest);
});

it("has no families for an empty registry", () => {
  expect(new Registry({ entries: [] }).families()).toEqual([]);
});
