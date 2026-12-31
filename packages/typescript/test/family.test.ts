import { expect, it } from "@rstest/core";
import { ArtifactFamily } from "../src/family.js";

it("compares long decimal components and proper prefixes without integer conversion", () => {
  const huge = "9".repeat(5000);
  const group = new ArtifactFamily("model:lab/a", ["v0.0", "0", "00", "V1", huge, `0${huge}`]);
  expect(group.versions.map((v) => v.label)).toEqual(["V1", "0", "00", "v0.0", `0${huge}`, huge]);
  expect(group.versions.map((v) => v.superseded)).toEqual([false, true, true, true, false, false]);
  expect(group.head).toBe(huge);
});

it("cannot invent a head for missing labels", () => {
  expect(() => new ArtifactFamily("model:lab/a", [])).toThrow("not registered");
  expect(() => new ArtifactFamily("model:lab/a", ["2"], "10")).toThrow("not registered");
});
