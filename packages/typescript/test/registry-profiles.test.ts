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
    /^duplicate_role: model:molcrafts\/example@v1 Role "main" is declared more than once\.$/,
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

it("rejects parameter getters without reading them", () => {
  let calls = 0;
  const getter = {
    enumerable: true,
    get() {
      calls++;
      throw new Error("unavailable");
    },
  };
  for (const candidate of [
    Object.defineProperty({ ...profile }, "hyperparameters", getter),
    { ...profile, hyperparameters: Object.defineProperty({}, "layers", getter) },
  ]) {
    const entry = { ...model, profile: candidate };
    try {
      new Registry({ entries: [fixture, entry] });
    } catch (error) {
      expect(error).toBeInstanceOf(InvalidManifest);
      expect(error).toMatchObject({ code: "invalid_profile" });
      expect((error as Error).message).toContain(
        "[invalid_profile] /entries/1/profile/hyperparameters",
      );
      continue;
    }
    throw new Error("Expected accessor rejection.");
  }
  expect(calls).toBe(0);
});

it("preserves plain and null-prototype parameters", () => {
  const expected = { layers: 6, bias: false };
  for (const hyperparameters of [expected, Object.assign(Object.create(null), expected)]) {
    const entry = { ...model, profile: { ...profile, hyperparameters } };
    const admitted = new Registry({ entries: [entry] }).resolve(model.coordinate);
    expect(JSON.parse(JSON.stringify(admitted.profile)).hyperparameters).toStrictEqual(expected);
  }
});

it("detaches every nested piece of lock evidence", () => {
  const input = {
    ...structuredClone(model),
    profile: {
      ...profile,
      hyperparameters: { layers: 3 },
      checkpoint_roles: ["main"],
      evaluations: [{ metric: "MAE", value: 0.3, reference: "paper" }],
    },
  };
  const expected = structuredClone(input);
  const registry = new Registry({ entries: [input] });
  const family = registry.family("model:molcrafts/example");
  if (!family) throw new Error("Missing family");
  Object.assign(family.versions[0] ?? {}, { label: "changed" });
  expect(registry.family("model:molcrafts/example")?.versions[0]?.label).toBe("v1");
  for (const entry of [
    input,
    registry.entries[0],
    registry.search()[0],
    registry.resolve(model.coordinate),
    registry.evidence(model.coordinate),
  ]) {
    const view = entry as typeof input;
    view.profile.hyperparameters.layers = 9;
    view.profile.checkpoint_roles.pop();
    view.profile.evaluations.pop();
    view.artifacts[0]?.locators.splice(0);
  }
  expect(registry.evidence(model.coordinate)).toEqual(expected);
  expect(registry.entries).toEqual([expected]);
  expect(registry.search()).toEqual([expected]);
});

it("classifies malformed nested Unicode at aggregate admission", () => {
  const invalid = { ...model, profile: { ...profile, hyperparameters: { "\ud800": false } } };
  expect(() => new Registry({ entries: [invalid] })).toThrow(
    expect.objectContaining({ code: "invalid_profile" }),
  );
  const bad = structuredClone(model);
  bad.targets.atom_level.push("\ud800");
  expect(() => new Registry({ entries: [bad] })).toThrow(
    expect.objectContaining({ code: "invalid_registry" }),
  );
});
