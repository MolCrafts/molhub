import { expect, it } from "@rstest/core";
import { parameterIssue, profileIssues } from "../src/profiles.js";
import type { ModelProfile } from "../src/types.js";
import { MODEL_PROFILE as profile } from "./fixtures.js";

it("checks each reference against this artifact's roles", () => {
  expect(profileIssues(profile, new Set(["main"]))).toEqual([]);
  expect(profileIssues(profile, new Set())).toMatchObject([
    { code: "invalid_profile", path: "/profile/checkpoint_roles/0" },
  ]);
});

it("rejects parameter containers with hidden or lossy state", () => {
  for (const parameters of [
    new Map([["layers", 6]]),
    new Set([1]),
    new Date(0),
    new Uint8Array([2]),
    Object.create({ layers: 6 }),
    Object.defineProperty({}, "hidden", { value: 6 }),
    { [Symbol("layers")]: 6 },
    {
      get layers() {
        return 6;
      },
    },
  ]) {
    const hyperparameters = parameters as ModelProfile["hyperparameters"];
    expect(parameterIssue({ profile: { ...profile, hyperparameters } })).toMatchObject({
      code: "invalid_profile",
      path: "/profile/hyperparameters",
    });
  }
});

it("accepts JSON records including null-prototype objects", () => {
  const expected = { "001": 42, seed: 0, bias: false, label: "007", rate: 1e-3 };
  for (const hyperparameters of [expected, Object.assign(Object.create(null), expected)]) {
    expect(parameterIssue({ profile: { ...profile, hyperparameters } })).toBeUndefined();
    expect(JSON.parse(JSON.stringify(hyperparameters))).toStrictEqual(expected);
  }
});
