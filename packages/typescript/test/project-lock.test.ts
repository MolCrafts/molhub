import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, it } from "@rstest/core";
import yaml from "js-yaml";
import { ProjectLock as BrowserLock } from "../src/browser.js";
import { ProjectLock, ProjectManifest } from "../src/node.js";
import { canonicalJson, checkLockValue } from "../src/parsed-lock.js";
import { REGISTRY } from "./fixtures.js";

it("retains inert plugin declarations and detaches views", () => {
  const coordinate = "plugin:molcrafts/example@v1";
  const profile = {
    kind: "plugin",
    host: "molhub",
    host_version: ">=1",
    entry_points: ["missingmodule:run"],
    permissions: [],
    capabilities: [],
    package: "demo",
  };
  const manifest = {
    ...REGISTRY.entries[0],
    coordinate,
    kind: "plugin",
    profile,
    artifacts: [
      {
        role: "main",
        filename: "demo.py",
        format: null,
        media_type: null,
        locators: ["zenodo://1/demo.py"],
        size: 1,
      },
    ],
  };
  const doc = {
    schema_version: 1,
    registry: { schema: "https://molcrafts.org/schema/molhub/registry/1", source_revision: null },
    artifacts: [{ coordinate, selected_roles: ["main"], manifest }],
  };
  const lock = new ProjectLock(doc);
  profile.entry_points.pop();
  lock.document.artifacts.pop();
  expect(lock.document.artifacts[0]?.manifest.profile).toMatchObject({
    entry_points: ["missingmodule:run"],
  });
  profile.entry_points.push("tool:run");
  Object.assign(profile, { post_install: "run" });
  expect(() => new ProjectLock(doc)).toThrow("unsafe_lock");
});

it("rejects BOM, invalid UTF-8 in valid prose, and escaped duplicates", () => {
  const fixture = yaml.load(
    readFileSync(
      path.resolve(import.meta.dirname, "../../../spec/conformance/vectors/project-lock.yaml"),
      "utf8",
    ),
  ) as { golden: string };
  const raw = Buffer.from(fixture.golden);
  const bad = Buffer.from(raw);
  const at = bad.indexOf("Molecular potential");
  expect(at).toBeGreaterThan(0);
  bad[at] = 255;
  const duplicate = Buffer.from(
    fixture.golden.replace('"title":"QM9"', '"ti\\u0074le":"bad","title":"QM9"'),
  );
  expect(BrowserLock.parse(raw).toJson()).toBe(fixture.golden);
  expect(BrowserLock.parse(bad.toString()).toJson()).toContain("�olecular potential");
  for (const data of [Buffer.concat([Buffer.from("\ufeff"), raw]), bad, duplicate]) {
    expect(() => BrowserLock.parse(data)).toThrow("invalid_lock");
    expect(() => ProjectLock.parse(data)).toThrow("invalid_lock");
  }
});

it("distinguishes malformed results, missing pins and lookup exceptions", async () => {
  const intent = ProjectManifest.empty().add("qm9@v2");
  for (const entry of [
    null,
    false,
    {},
    { artifacts: null },
    { artifacts: [] },
    { artifacts: [{}] },
  ]) {
    await expect(ProjectLock.resolve(intent, () => entry as never, null)).rejects.toMatchObject({
      code: "invalid_lock",
    });
  }
  const failure = new TypeError("lookup failed");
  await expect(
    ProjectLock.resolve(
      intent,
      () => {
        throw failure;
      },
      null,
    ),
  ).rejects.toBe(failure);
  await expect(ProjectLock.resolve(intent, () => undefined, null)).rejects.toMatchObject({
    code: "unknown_artifact",
  });
});

it("spells finite binary64 at fixed-point thresholds", () => {
  expect(canonicalJson([1e-7, 1e-6, -0, 1e20, 1e21, 5e-324])).toBe(
    "[1e-7,0.000001,0,100000000000000000000,1e+21,5e-324]",
  );
});

it("distinguishes executable metadata and credentials from scientific settings", () => {
  for (const value of [
    { db_secret: "demo" },
    { pre_train_script: "run.py" },
    { afterFitCommand: "run" },
    { on_the_fly: "tool:run" },
    'config: {"DB_SECRET": "demo"}',
    { pre_train_script_path: "train.py" },
    "checkpoint=/home/alice/models/best.pt",
    "--output=../results",
    "--password demo",
    '["train", "--token", "demo"]',
    '["--password","demo"]',
    "${DB_SECRET-demo}",
    "file:///home/me/run",
    "Training file: ../train.xyz",
    "Training file: `/home/alice/train.xyz`",
    "checkpoint=`../weights.pt`",
    "run `--token demo`",
    "`..`",
    "`db_secret` = demo",
    "`Bearer demo`",
    "'Bearer demo'",
    "run ``--password`` demo",
    "--token demo",
    "${DB_SECRET:=demo}",
    "local:///mnt/data/qm9",
    "label=db_secret=/demo",
    "Forces (kcal/mol)/Å **/tmp/results**",
    "CCSD(T)/cc-pV{T,Q]Z",
    "https://example.org/training%20set(v2)/%2e%2e/secret",
    "https://example.org/training%20set(v2)/--token%20demo",
    "https://lab.org/?url=https://data.org/set(v2)/a&dest=/home/alice/train.xyz",
    "https://lab.org/?url=https://data.org;dest=/home/alice/train.xyz",
    "https://lab.org/?url=https://data.org/set_/a **/tmp/results**",
    "https://lab.org/?url=https://data.org/set_/%2E%2E/a",
    "https://lab.org/?url=https://data.org/set_/a?%73ig=demo",
    "Method (T)/home/alice/train.xyz",
    "CCSD(T)/6-31G(d) **/tmp/results**",
    "CCSD(T)/aug-cc-pV(T+d)Z ../weights.pt",
    "CCSD(T)/CBS. 配置：password：demo",
    "CCSD(T)/CBS. 「--token」 demo",
    "CCSD(T)/CBS benchmark **/tmp/results**",
    "XYZ (Å)/kcal ../weights.pt",
    "CCSD(T)/CBS **--token demo**",
    "https://example.org/?db_%70asswd=demo",
  ]) {
    expect(() => checkLockValue(value)).toThrow(expect.objectContaining({ code: "unsafe_lock" }));
  }
  expect(() =>
    checkLockValue({
      additional_special_token: "<atom>",
      mask_token: "[MASK]",
      on_the_fly: false,
      transcript: "50%Fe",
      description: "Training file: train.xyz",
      args: '["--mask-token","[MASK]"]',
      example: "Input `train.xyz` with `--mask-token [MASK]`",
      units: "Energy per atom (eV /atom)",
      force: "Forces (kcal/mol)/Å",
      methods: "[CCSD(T)/CBS]、CCSD(T)/cc-pV{T,Q}Z",
      locator: "https://example.org/training%20set(v2)/weights.pt",
      proxy: "https://lab.org/?url=https://a.org/set_/a&alt=https://b.org/a%20b(v2)/b",
      title: "CCSD(T)/CBS benchmark and XYZ (Å)/kcal",
      basis: "Training **file:** CCSD(T)/6-31++G(2df,p), CCSD(T)/aug-cc-pV(T+d)Z.",
    }),
  ).not.toThrow();
});

it("recognizes the same credential separators as Python", () => {
  for (const separator of "\r\n\v\f\u001c\u001d\u001e\u001f\u0085\u00a0\u2028\u2029\ufeff") {
    for (const text of ["--token demo", "Bearer demo", "password = demo"]) {
      expect(() => checkLockValue(text.replaceAll(" ", separator))).toThrow("unsafe_lock");
    }
  }
});
