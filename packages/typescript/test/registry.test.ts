import { expect, it } from "@rstest/core";
import { InvalidManifest } from "../src/errors.js";
import { Registry } from "../src/registry.js";
import type { ModelProfile, RegistryEntry } from "../src/types.js";
import { REGISTRY, MODEL_PROFILE as profile } from "./fixtures.js";

const fixture = REGISTRY.entries[0];
if (!fixture) throw new Error("Missing fixture");
const model: RegistryEntry = {
  ...fixture,
  coordinate: "model:molcrafts/example@v1",
  kind: "model",
  profile,
};

it("rejects duplicate roles when admitting an aggregate", () => {
  const entry = REGISTRY.entries[0];
  if (!entry) throw new Error("Missing fixture");
  const duplicate = { ...entry, artifacts: [...entry.artifacts, ...entry.artifacts] };
  expect(() => new Registry({ entries: [duplicate] })).toThrow(InvalidManifest);
});

it("cannot select between two checkpoints with the same role", () => {
  const artifacts = [
    ...model.artifacts,
    ...model.artifacts.map((a) => ({ ...a, filename: "best.bin" })),
  ];
  expect(() => new Registry({ entries: [{ ...model, artifacts }] })).toThrow(
    'declares role "main" twice',
  );
});

it("reports unpinned training dataset paths", () => {
  const entry = { ...model, profile: { ...profile, training_datasets: ["dataset:lab/train"] } };
  expect(() => new Registry({ entries: [entry] })).toThrow(
    "/entries/0/profile/training_datasets/0",
  );
});

it("rejects unsafe values and non-record parameter collections", () => {
  for (const parameters of [
    { x: Number.NaN },
    { x: Number.POSITIVE_INFINITY },
    { x: -9007199254740992 },
    new Map([["layers", 6]]),
    new Set([1]),
    new Date(0),
  ]) {
    const hyperparameters = parameters as ModelProfile["hyperparameters"];
    const entry = { ...model, profile: { ...profile, hyperparameters } };
    expect(() => new Registry({ entries: [entry] })).toThrow(
      /invalid_profile.*profile\/hyperparameters/,
    );
  }
});
