import { describe, expect, it } from "@rstest/core";

import {
  artifactsByRole,
  ManifestValidator,
  serializeManifest,
  toRegistryEntry,
} from "../src/manifest.js";
import { MODEL_PROFILE as profile, REGISTRY } from "./fixtures.js";

const DOCUMENT = {
  kind: "dataset",
  namespace: "lab",
  name: "sample",
  version: "v1",
  title: "Sample",
  doi: "10.0000/sample",
  artifacts: [
    {
      role: "main",
      filename: "sample.xyz",
      format: "extxyz",
      media_type: "chemical/x-xyz",
      size: 4,
      locators: ["https://example.test/sample.xyz"],
    },
  ],
} as const;

describe("ManifestValidator", () => {
  it("checks resolved merge sources before sequence indexes become keys", () => {
    const text = "elements: &elements [O, H]\nhyperparameters: {<<: [*elements]}";
    expect(() => ManifestValidator.parseYaml(text)).toThrow("expected a mapping for merging");
  });

  it("accepts an alias to an ordered sequence of mappings", () => {
    const text =
      "defaults: &defaults [{seed: 1}, {seed: 2}]\nparameters: {<<: *defaults, bias: false}";
    expect(ManifestValidator.parseYaml(text)).toMatchObject({
      parameters: { seed: 1, bias: false },
    });
  });

  it("validates and projects the canonical contract", () => {
    const result = new ManifestValidator().validate(DOCUMENT);
    expect(result.ok).toBe(true);
    if (!result.ok) throw new Error("Expected a valid manifest.");
    expect(toRegistryEntry(result.value).coordinate).toBe("dataset:lab/sample@v1");
    expect(toRegistryEntry(result.value).artifacts[0]).toMatchObject({
      format: "extxyz",
      media_type: "chemical/x-xyz",
    });
    expect(serializeManifest(result.value)).toContain("kind: dataset");
  });

  it("rejects display labels where a stable format identifier is required", () => {
    const result = new ManifestValidator().validate({
      ...DOCUMENT,
      artifacts: [{ ...DOCUMENT.artifacts[0], format: "Extended XYZ" }],
    });
    expect(result.ok).toBe(false);
  });

  it("accepts a GitHub release asset and rejects a branch in that slot", () => {
    const release = new ManifestValidator().validate({
      ...DOCUMENT,
      artifacts: [
        {
          ...DOCUMENT.artifacts[0],
          locators: [
            "https://github.com/choderalab/espaloma/releases/download/0.2.1/small_phalkethoh_mm.zip",
          ],
        },
      ],
    });
    expect(release.ok).toBe(true);
    const branch = new ManifestValidator().validate({
      ...DOCUMENT,
      artifacts: [
        {
          ...DOCUMENT.artifacts[0],
          locators: ["https://github.com/choderalab/espaloma/releases/download/main/sample.zip"],
        },
      ],
    });
    expect(branch.ok).toBe(false);
  });

  it("rejects a moving Hugging Face revision", () => {
    const result = new ManifestValidator().validate({
      ...DOCUMENT,
      artifacts: [
        {
          ...DOCUMENT.artifacts[0],
          locators: ["hf://lab/data@main/sample.xyz"],
        },
      ],
    });
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("Expected an invalid manifest.");
    expect(result.issues.some((issue) => issue.code === "unpinned_locator")).toBe(true);
  });

  it("rejects a digest with the right algorithm but wrong length", () => {
    const result = new ManifestValidator().validate({
      ...DOCUMENT,
      artifacts: [{ ...DOCUMENT.artifacts[0], digest: "md5:0" }],
    });
    expect(result.ok).toBe(false);
  });
});

describe("model profiles", () => {
  const model = { ...DOCUMENT, kind: "model", profile };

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
      expect(new ManifestValidator().validate(entry)).toMatchObject({
        ok: false,
        issues: [{ code: "invalid_profile", path: "/profile/hyperparameters" }],
      });
    }
    expect(calls).toBe(0);
  });

  it("preserves plain and null-prototype parameters", () => {
    const expected = { layers: 6, bias: false };
    for (const hyperparameters of [expected, Object.assign(Object.create(null), expected)]) {
      const entry = { ...model, profile: { ...profile, hyperparameters } };
      const result = new ManifestValidator().validate(entry);
      if (!result.ok) throw new Error(JSON.stringify(result.issues));
      const admitted = result.value;
      expect(JSON.parse(JSON.stringify(admitted.profile)).hyperparameters).toStrictEqual(expected);
    }
  });

  it("rejects nonfinite and unsafe values with a parameter diagnostic", () => {
    const validator = new ManifestValidator();
    for (const x of [Number.NaN, Number.POSITIVE_INFINITY, -9007199254740992]) {
      const document = { ...model, profile: { ...profile, hyperparameters: { x } } };
      const result = validator.validate(document);
      expect(result.ok).toBe(false);
      expect(result.issues.some((issue) => issue.path === "/profile/hyperparameters/x")).toBe(true);
      expect(result.issues.some((issue) => issue.message.includes("digest"))).toBe(false);
    }
  });

  it("reports only the bad pin in the selected profile branch", () => {
    const document = {
      ...model,
      profile: { ...profile, training_datasets: ["dataset:lab/train"] },
    };
    const result = new ManifestValidator().validate(document);
    expect(result.issues).toMatchObject([
      { code: "invalid_profile", path: "/profile/training_datasets/0" },
    ]);
  });

  it("refuses a parameter Map before projection", () => {
    const document = {
      ...model,
      profile: { ...profile, hyperparameters: new Map([["layers", 6]]) },
    };
    const result = new ManifestValidator().validate(document);
    expect(result.ok).toBe(false);
    expect(result.issues).toMatchObject([
      { code: "invalid_profile", path: "/profile/hyperparameters" },
    ]);
  });
});

it("orders roles by scalar value across the BMP boundary", () => {
  const artifacts = ["😀", "\uE000"].map((role) => ({
    ...DOCUMENT.artifacts[0],
    role,
    locators: ["zenodo://1/a"],
  }));
  expect(toRegistryEntry({ ...DOCUMENT, artifacts }).artifacts.map((a) => a.role)).toEqual([
    "\uE000",
    "😀",
  ]);
});

it("rejects duplicate roles even when their file metadata differs", () => {
  const entry = REGISTRY.entries[0];
  if (!entry || !entry.artifacts[0]) throw new Error("Missing fixture");
  const first = entry.artifacts[0];
  expect(() =>
    artifactsByRole({ ...entry, artifacts: [first, { ...first, filename: "alternate.bin" }] }),
  ).toThrow("main");
});

it("parses tagged and plain core scalars before validation", () => {
  expect(ManifestValidator.parseYaml("{version: 2026-01-01, size: !!int 012}")).toEqual({
    version: "2026-01-01",
    size: 12,
  });
});

it("requires decimal Zenodo record IDs without constraining custom drivers", () => {
  for (const name of ["latest/x", "1a/data", "abc", "١/data", "1/../latest"]) {
    expect(ManifestValidator.locatorIssues("zenodo://".concat(name), "")).not.toHaveLength(0);
  }
  for (const url of ["zenodo://123", "zenodo://123/data", "custom://label/data"]) {
    expect(ManifestValidator.locatorIssues(url, "", true)).toEqual([]);
  }
});
