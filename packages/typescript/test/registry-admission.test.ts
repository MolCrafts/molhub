import { expect, it } from "@rstest/core";
import { InvalidManifest } from "../src/errors.js";
import { Registry } from "../src/registry.js";
import { REGISTRY } from "./fixtures.js";

it("rejects repeated role names even when filenames differ", () => {
  const document = structuredClone(REGISTRY);
  const artifacts = document.entries[0]?.artifacts;
  if (!artifacts?.[0]) throw new Error("Missing fixture artifact");
  artifacts.push({ ...artifacts[0], filename: "other.xyz" });
  expect(() => new Registry(document)).toThrow(/Role "main" is declared more than once/);
});

it("rejects invalid Unicode in role names at ingestion", () => {
  const document = structuredClone(REGISTRY);
  const artifact = document.entries[0]?.artifacts[0];
  if (!artifact) throw new Error("Missing fixture artifact");
  document.entries[0]?.artifacts.splice(0, 1, { ...artifact, role: "\ud800" });
  expect(() => new Registry(document)).toThrow(InvalidManifest);
});

it("validates every locator path while allowing third-party schemes", () => {
  const document = structuredClone(REGISTRY);
  const artifact = document.entries[0]?.artifacts[0];
  if (!artifact) throw new Error("Missing fixture artifact");
  artifact.locators.push("custom+store://revision/file");
  expect(new Registry(document).entries).toHaveLength(1);
  artifact.locators.push("zenodo:// ");
  expect(() => new Registry(document)).toThrow(InvalidManifest);
});
