import { expect, it } from "@rstest/core";
import { ManifestValidator, Registry, toRegistryEntry } from "../src/index.js";
import { profileIssues } from "../src/profiles.js";
import type { ManifestDocument, ModelProfile } from "../src/types.js";

const profile: ModelProfile = {
  kind: "model",
  framework: "torch",
  format: "pt",
  task: "energy",
  elements: [],
  inputs: [{ name: "xyz", type: "tensor" }],
  outputs: [{ name: "energy", type: "scalar" }],
  training_datasets: [],
  checkpoint_roles: ["main"],
  evaluations: [],
  hyperparameters: {},
};
const model: ManifestDocument = {
  kind: "model",
  namespace: "lab",
  name: "test",
  version: "1",
  title: "Test",
  doi: "10.0000/test",
  artifacts: [{ role: "main", filename: "test.pt", locators: ["zenodo://1/test.pt"], size: 3 }],
  profile,
};

it("checks each reference against this artifact's roles", () => {
  expect(profileIssues(profile, new Set(["main"]))).toEqual([]);
  expect(profileIssues(profile, new Set())).toMatchObject([
    { code: "invalid_profile", path: "/profile/checkpoint_roles/0" },
  ]);
});

it("rejects nonfinite or unsafe parameters on both paths", () => {
  const validator = new ManifestValidator();
  for (const x of [Number.NaN, Number.POSITIVE_INFINITY, -9007199254740992]) {
    const document = { ...model, profile: { ...profile, hyperparameters: { x } } };
    const result = validator.validate(document);
    expect(result.ok).toBe(false);
    expect(result.issues.some((issue) => issue.path === "/profile/hyperparameters/x")).toBe(true);
    expect(result.issues.some((issue) => issue.message.includes("digest"))).toBe(false);
    expect(() => new Registry({ entries: [toRegistryEntry(document)] })).toThrow(/profile/);
  }
});

it("reports only the bad pin in the selected profile branch", () => {
  const document = { ...model, profile: { ...profile, training_datasets: ["dataset:lab/train"] } };
  const result = new ManifestValidator().validate(document);
  expect(result.issues).toMatchObject([
    { code: "invalid_profile", path: "/profile/training_datasets/0" },
  ]);
  expect(() => new Registry({ entries: [toRegistryEntry(document)] })).toThrow(
    "/entries/0/profile/training_datasets/0",
  );
});
